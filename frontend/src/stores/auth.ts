/**
 * Auth and session state.
 *
 * Two session modes, which is what makes "skip the deposit and explore first"
 * possible:
 *
 * - `guest`  - no account, no identity data collected. The dashboard runs on a
 *              sandbox balance labelled as simulated everywhere it appears.
 *              This is tier 0 in the backend's model.
 * - `user`   - authenticated against the API. JWTs live only in httpOnly cookies
 *              set by the backend; JavaScript cannot read or persist them.
 *
 * A guest session never holds real funds and cannot be upgraded in place: the
 * user registers separately and the sandbox stays separate from the real ledger.
 * That separation is enforced server-side too (sandbox ledger accounts live in
 * their own namespace), so the UI cannot accidentally imply otherwise.
 *
 * Only non-sensitive UI hints (mode, sandbox flag) are persisted. The
 * authoritative session check is always `GET /auth/me/` using the
 * credentialed cookie request. Cached server data is wiped on every auth
 * transition so one account's figures never bleed into the next login.
 */
import { create } from 'zustand'
import { createJSONStorage, persist } from 'zustand/middleware'

import { api, ApiError } from '../lib/api'
import { authApi, type AuthenticatedUser, type RegisterPayload } from '../lib/endpoints'
import { clearQueryCache } from '../lib/queryClient'

type SessionMode = 'guest' | 'user'

interface AuthState {
  mode: SessionMode
  user: AuthenticatedUser | null
  /** Set when the sandbox is active so every money figure can be badged. */
  sandboxActive: boolean
  error: string | null
  pending: boolean
  hydrated: boolean
  /** True once a session restore/login/logout attempt has completed this load. Route guards wait on this. */
  restored: boolean

  login: (email: string, password: string, mfaCode?: string) => Promise<AuthenticatedUser | null>
  register: (payload: RegisterPayload) => Promise<AuthenticatedUser>
  startExploring: () => void
  logout: () => Promise<void>
  refreshUser: () => Promise<void>
  restoreSession: () => Promise<void>
  setUser: (user: AuthenticatedUser) => void
  clearError: () => void
}

export const useAuthStore = create<AuthState>()(
  persist(
    (set, get) => ({
      mode: 'guest',
      user: null,
      sandboxActive: false,
      error: null,
      pending: false,
      hydrated: false,
      restored: false,

      setUser(user) {
        set({ user })
      },

      async login(email, password, mfaCode?: string) {
        set({ pending: true, error: null })
        try {
          const response = await authApi.login(email, password, mfaCode)
          if (response.mfa_required) {
            set({ pending: false })
            return null
          }
          if (!response.user) {
            throw new Error('Login response did not include a session profile.')
          }
          // Never serve the previous account's cached data to this one.
          clearQueryCache()
          set({
            mode: 'user',
            user: response.user,
            sandboxActive: false,
            pending: false,
            restored: true,
          })
          return response.user
        } catch (error) {
          set({ pending: false, error: messageFor(error, 'Sign in failed.') })
          throw error
        }
      },

      async register(payload) {
        set({ pending: true, error: null })
        try {
          const user = await authApi.register(payload)
          // Registration returns the profile but not session cookies, so sign
          // in immediately: making the user retype a password they just chose
          // is a needless drop-off point in onboarding.
          const signedInUser = await authApi.login(payload.email, payload.password)
          if (!signedInUser.user) {
            throw new Error('Registration succeeded, but sign-in did not return a session.')
          }
          clearQueryCache()
          set({
            mode: 'user',
            user: signedInUser.user,
            sandboxActive: false,
            pending: false,
            restored: true,
          })
          return signedInUser.user ?? user
        } catch (error) {
          set({ pending: false, error: messageFor(error, 'Registration failed.') })
          throw error
        }
      },

      /**
       * Enter explore mode. No network call and no personal data - that is the
       * point. Tier 0 collects nothing, so there is nothing to send.
       */
      startExploring() {
        const wasSignedIn = get().mode === 'user'
        clearQueryCache()
        set({ mode: 'guest', sandboxActive: true, user: null, error: null, restored: true })
        // Explore mode must not leave a live real session cookie behind.
        if (wasSignedIn) {
          void authApi.logout().catch(() => undefined)
        }
      },

      async logout() {
        try {
          await authApi.logout()
        } catch {
          // A failed logout request must not trap the user in a signed-in UI state.
        }
        clearQueryCache()
        set({
          mode: 'guest',
          user: null,
          sandboxActive: false,
          error: null,
          pending: false,
          restored: true,
        })
      },

      async refreshUser() {
        if (get().sandboxActive) {
          set({ restored: true })
          return
        }
        try {
          const user = await authApi.me()
          set({ user, mode: 'user', sandboxActive: false, restored: true })
        } catch (error) {
          if (error instanceof ApiError && error.status === 401) {
            const refreshed = await tryRefreshToken()
            if (refreshed) {
              try {
                const user = await authApi.me()
                set({ user, mode: 'user', sandboxActive: false, restored: true })
                return
              } catch {
                // Fall through and clear the stale UI session.
              }
            }
            set({ mode: 'guest', user: null, sandboxActive: false, restored: true })
            return
          }
          set({ restored: true, error: messageFor(error, 'Could not load your profile.') })
        }
      },

      /**
       * Rehydrate a session on app start using the httpOnly cookies.
       *
       * A stale access cookie is exchanged through the refresh cookie; if that
       * also fails the UI drops back to guest rather than showing a stale user.
       */
      async restoreSession() {
        if (get().hydrated) return
        set({ hydrated: true })
        if (get().sandboxActive) {
          set({ restored: true })
          return
        }
        try {
          const user = await authApi.me()
          set({ user, mode: 'user', sandboxActive: false, restored: true })
        } catch (error) {
          if (error instanceof ApiError && error.status === 401) {
            const refreshed = await tryRefreshToken()
            if (refreshed) {
              try {
                const user = await authApi.me()
                set({ user, mode: 'user', sandboxActive: false, restored: true })
                return
              } catch {
                // Fall through to guest.
              }
            }
          }
          set({ mode: 'guest', user: null, sandboxActive: false, restored: true })
        }
      },

      clearError() {
        set({ error: null })
      },
    }),
    {
      name: 'cryptomine-auth',
      storage: createJSONStorage(() => localStorage),
      // Persist only non-sensitive UI hints. The full profile (email, tier,
      // staff flags) is re-fetched from /auth/me/ on every load via the
      // httpOnly cookie session, never trusted from storage.
      partialize: (state) => ({
        mode: state.mode,
        sandboxActive: state.sandboxActive,
      }),
    },
  ),
)

async function tryRefreshToken(): Promise<boolean> {
  try {
    await api.post<{ detail: string }>('/auth/token/refresh/', {})
    return true
  } catch {
    return false
  }
}

function messageFor(error: unknown, fallback: string): string {
  if (error instanceof ApiError) {
    // The backend already returns a user-safe message; for auth failures it is
    // deliberately identical whether or not the account exists.
    return error.message || fallback
  }
  return fallback
}

/** Convenience selectors. */
export const selectIsAuthenticated = (state: AuthState) => state.mode === 'user' && Boolean(state.user)
export const selectKycTier = (state: AuthState): number => state.user?.kyc_tier ?? 0
export const selectCanWithdraw = (state: AuthState) => Boolean(state.user?.can_withdraw)
export const selectCanRent = (state: AuthState) => Boolean(state.user?.can_rent)
export const selectSandbox = (state: AuthState) => state.sandboxActive

export type { RegisterPayload }
