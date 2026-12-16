/**
 * API client.
 *
 * Thin wrapper over `fetch` rather than axios: the only things needed are a
 * base URL, credentialed cookie requests, a CSRF header, a correlation id, and
 * unwrapping the backend's error envelope. Every response error becomes an
 * `ApiError` carrying the
 * backend's machine-readable `code` and the `request_id`, which is what a user
 * quotes in a support ticket.
 */
import type { ApiErrorBody } from './types'

const BASE_URL = (import.meta.env.VITE_API_BASE_URL as string | undefined) ?? '/api/v1'

export class ApiError extends Error {
  readonly code: string
  readonly status: number
  readonly requestId: string
  readonly details: Record<string, unknown>

  constructor(status: number, code: string, message: string, requestId: string, details: Record<string, unknown> = {}) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
    this.requestId = requestId
    this.details = details
  }

  /** Field-level validation errors, keyed by field name. */
  fieldError(field: string): string | null {
    const value = this.details[field]
    if (Array.isArray(value) && value.length > 0) return String(value[0])
    if (typeof value === 'string') return value
    return null
  }
}

function getCsrfToken(): string | null {
  const prefix = 'csrftoken='
  for (const part of document.cookie.split(';')) {
    const cookie = part.trim()
    if (cookie.startsWith(prefix)) {
      return decodeURIComponent(cookie.slice(prefix.length))
    }
  }
  return null
}

function isSafeMethod(method: string): boolean {
  return ['GET', 'HEAD', 'OPTIONS', 'TRACE'].includes(method.toUpperCase())
}

export function newRequestId(): string {
  const bytes = new Uint8Array(16)
  crypto.getRandomValues(bytes)
  return Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('')
}

interface RequestOptions {
  method?: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE'
  body?: unknown
  query?: Record<string, string | number | boolean | undefined | null>
  signal?: AbortSignal
  /** Sent as Idempotency-Key. Required for anything that moves money. */
  idempotencyKey?: string
}

function buildUrl(path: string, query?: RequestOptions['query']): string {
  const url = new URL(`${BASE_URL}${path.startsWith('/') ? path : `/${path}`}`, window.location.origin)
  if (query) {
    for (const [key, value] of Object.entries(query)) {
      if (value !== undefined && value !== null && value !== '') {
        url.searchParams.set(key, String(value))
      }
    }
  }
  return url.toString()
}

async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const method = options.method ?? 'GET'
  const headers: Record<string, string> = {
    Accept: 'application/json',
    'X-Request-ID': newRequestId(),
  }

  if (!isSafeMethod(method)) {
    const csrfToken = getCsrfToken()
    if (csrfToken) headers['X-CSRFToken'] = csrfToken
  }

  let body: string | undefined
  if (options.body !== undefined) {
    headers['Content-Type'] = 'application/json'
    body = JSON.stringify(options.body)
  }
  if (options.idempotencyKey) headers['Idempotency-Key'] = options.idempotencyKey

  let response: Response
  try {
    response = await fetch(buildUrl(path, options.query), {
      method,
      headers,
      body,
      signal: options.signal,
      credentials: 'include',
    })
  } catch (cause) {
    if (cause instanceof DOMException && cause.name === 'AbortError') throw cause
    throw new ApiError(0, 'network_error', 'Cannot reach the server. Check your connection.', headers['X-Request-ID'])
  }

  const requestId = response.headers.get('X-Request-ID') ?? headers['X-Request-ID']

  if (response.status === 204) return undefined as T

  const payload: unknown = await response.json().catch(() => null)

  if (!response.ok) {
    const envelope = payload as ApiErrorBody | null
    throw new ApiError(
      response.status,
      envelope?.error?.code ?? 'unknown_error',
      envelope?.error?.message ?? `Request failed with status ${response.status}`,
      envelope?.request_id ?? requestId,
      envelope?.error?.details ?? {},
    )
  }

  return payload as T
}

export const api = {
  get: <T>(path: string, options?: Omit<RequestOptions, 'method' | 'body'>) => request<T>(path, options),
  post: <T>(path: string, body?: unknown, options?: Omit<RequestOptions, 'method' | 'body'>) =>
    request<T>(path, { ...options, method: 'POST', body }),
  patch: <T>(path: string, body?: unknown, options?: Omit<RequestOptions, 'method' | 'body'>) =>
    request<T>(path, { ...options, method: 'PATCH', body }),
  put: <T>(path: string, body?: unknown, options?: Omit<RequestOptions, 'method' | 'body'>) =>
    request<T>(path, { ...options, method: 'PUT', body }),
  delete: <T>(path: string, options?: Omit<RequestOptions, 'method' | 'body'>) =>
    request<T>(path, { ...options, method: 'DELETE' }),
}

/**
 * Multipart upload helper for KYC documents.
 *
 * Multipart rather than base64 JSON: identity documents are multi-megabyte and
 * base64 inflates them by a third before the request is even sent.
 *
 * `fields` carries the scalar values that accompany the file (document type,
 * issuing country, and so on). Empty values are dropped so an optional field is
 * omitted rather than sent as an empty string, which DRF would then reject.
 */
export async function uploadFile<T = unknown>(
  path: string,
  file: File,
  fields: Record<string, string | number | undefined | null> = {},
  fieldName = 'file',
): Promise<T> {
  const form = new FormData()
  form.append(fieldName, file)
  for (const [key, value] of Object.entries(fields)) {
    if (value !== '' && value !== undefined && value !== null) form.append(key, String(value))
  }

  const headers: Record<string, string> = { 'X-Request-ID': newRequestId() }
  const csrfToken = getCsrfToken()
  if (csrfToken) headers['X-CSRFToken'] = csrfToken

  const response = await fetch(buildUrl(path), { method: 'POST', headers, body: form, credentials: 'include' })
  const payload: unknown = await response.json().catch(() => null)
  if (!response.ok) {
    const envelope = payload as ApiErrorBody | null
    throw new ApiError(
      response.status,
      envelope?.error?.code ?? 'upload_failed',
      envelope?.error?.message ?? 'Upload failed',
      envelope?.request_id ?? headers['X-Request-ID'],
    )
  }
  return payload as T
}

export { BASE_URL }
