// The only file that touches Firebase. Components take a Backend, so tests pass a fake.
export type Doc = { id: string; [k: string]: any }
export type Session = { email: string; labId: string; role: string }
export interface Backend {
  /** Live list of one collection, always filtered by labId (the Firestore rules require it). */
  subscribe(col: string, labId: string, cb: (docs: Doc[]) => void, onError: () => void): () => void
  subscribeDoc(path: string[], cb: (d: Doc | null) => void): () => void
  /** Authenticated call to the Portal API. */
  request(path: string, init?: { method?: string; body?: BodyInit; json?: unknown }): Promise<Response>
}

const MESSAGES: Record<number, string> = {
  401: 'Your session has expired. Sign in again.',
  403: 'You are not allowed to do that.',
  404: 'Not found.',
  409: 'That is not possible in the current state. Refresh and check.',
  413: 'The file is too large (10 MB maximum).',
  415: 'Only PDF files can be uploaded.',
}
/** Short message for any failed API call; the response body is never shown. */
export async function call(b: Backend, path: string, init?: Parameters<Backend['request']>[1]): Promise<Response> {
  let r: Response
  try { r = await b.request(path, init) } catch { throw new Error('Could not reach the server. Try again.') }
  if (!r.ok) throw new Error(MESSAGES[r.status] ?? 'Something went wrong. Try again.')
  return r
}

export const when = (v: any): Date | null => {
  const d = v?.toDate ? v.toDate() : v ? new Date(v) : null
  return d && !isNaN(+d) ? d : null
}
export const fmt = (v: any) => when(v)?.toLocaleString() ?? ''
