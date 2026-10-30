// Fetch wrapper for the FastAPI backend. Every failure surfaces as a toast and a thrown ApiError, so a page
// never sits on a spinner after a dropped connection; network errors (phone asleep, tailnet blip) retry first.
import { toast } from './toast'

export class ApiError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

export const LOGGED_OUT = 'jf-logged-out'

export type ApiOptions = { retries?: number; quiet?: boolean; signal?: AbortSignal }

const sleep = (ms: number) => new Promise(r => setTimeout(r, ms))

export async function api<T = unknown>(path: string, body?: unknown, opts: ApiOptions = {}): Promise<T> {
  const { retries = 2, quiet = false, signal } = opts
  const init: RequestInit = body === undefined ? { signal } : {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), signal }
  for (let attempt = 0; ; attempt++) {
    let r: Response
    try {
      r = await fetch(path, init)
    } catch (e) {
      if (signal?.aborted) throw e
      if (attempt < retries) { await sleep(800 * (attempt + 1)); continue }
      const err = new ApiError(0, `Connection to the server lost (${path}). Check Wi-Fi / Tailscale and try again.`)
      if (!quiet) toast(err.message)
      throw err
    }
    if (!r.ok) {
      // Logged out (or the password changed elsewhere): back to the profile picker, no toast.
      if (r.status === 401 && !path.startsWith('/api/auth/')) {
        window.dispatchEvent(new Event(LOGGED_OUT))
        throw new ApiError(401, 'log in first')
      }
      const text = await r.text()
      let msg = text
      try { const j = JSON.parse(text); msg = typeof j.detail === 'string' ? j.detail : JSON.stringify(j.detail ?? j) } catch { /* not JSON */ }
      const err = new ApiError(r.status, msg)
      if (!quiet) toast(`${path}: ${r.status} ${msg.slice(0, 300)}`)
      throw err
    }
    return r.json() as Promise<T>
  }
}

// Generic decision call: decide({model, state, questions, images: [dataURL], audio: [dataURL]})
export const decide = <T = unknown>(req: Record<string, unknown>) => api<T>('/api/decide', req)

export const errorMessage = (e: unknown) => (e instanceof Error ? e.message : String(e))
