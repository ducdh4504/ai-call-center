export type Page<T> = { items: T[]; page: number; page_size: number; total: number; total_pages: number; first: number; last: number }
export type Filters = { q: string; type: string; status: string; caller: string; callee: string; model: string; from: string; to: string }
export const humanExtensions = Array.from({ length: 8 }, (_, i) => String(1001 + i))
export const emptyFilters = (): Filters => ({ q: '', type: '', status: '', caller: '', callee: '', model: '', from: '', to: '' })
export function query(page: number, size: number, values: object = {}) {
  const q = new URLSearchParams({ page: String(page), page_size: String(size) })
  for (const [key, value] of Object.entries(values)) if (value) q.set(key, String(value))
  return q
}
export async function api<T>(url: string, options?: RequestInit, timeout = 8000): Promise<T> {
  const response = await fetch(url, { ...options, signal: AbortSignal.timeout(timeout) })
  if (!response.ok) {
    const body = await response.json().catch(() => ({}))
    throw new Error(body.error || 'Request failed (HTTP ' + response.status + ')')
  }
  return response.json()
}
export function detail(error: unknown): string {
  return error instanceof Error ? error.message : String(error)
}
export function json(method: string, value: object, headers: Record<string,string> = {}): RequestInit {
  return { method, headers: { 'Content-Type': 'application/json', ...headers }, body: JSON.stringify(value) }
}
export function localTime(ms: number | undefined) {
  return ms ? new Date(ms).toLocaleString() : '—'
}
export function timing(ms: number | undefined) {
  return ms === undefined ? 'Unavailable' : ms.toFixed(1) + ' ms'
}
export type Turn = { turn: number; customer?: string; assistant?: string; customer_at_ms?: number; assistant_at_ms?: number; stt_model?: string; llm_model?: string; tts_model?: string }
