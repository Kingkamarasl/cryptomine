import { QueryClient } from '@tanstack/react-query'

/**
 * Single QueryClient instance shared by the React tree and the auth store.
 *
 * The auth store needs to wipe cached server data on logout/login so one
 * account's balances, miners or KYC state can never be served to the next
 * account on a shared browser. Keeping the instance here (rather than in a
 * component) lets `stores/auth.ts` clear it without a circular import.
 */
export const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      refetchOnWindowFocus: false,
      retry: 1,
      staleTime: 30_000,
    },
  },
})

export function clearQueryCache(): void {
  void queryClient.cancelQueries()
  queryClient.removeQueries()
  queryClient.clear()
}
