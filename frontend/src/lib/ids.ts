/**
 * Route-parameter validation.
 *
 * Detail routes carry opaque UUIDs (`/marketplace/<uuid>`,
 * `/miners/<uuid>`). Validating the format before any fetch means a crafted
 * link (path traversal, slug guessing, random strings) produces a clean
 * not-found with zero API calls, instead of being interpolated into a
 * request URL. The UUID is an identifier, never a credential: the API
 * enforces ownership server-side.
 */
const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i

export function isUuid(value: string | null | undefined): boolean {
  return typeof value === 'string' && UUID_RE.test(value)
}
