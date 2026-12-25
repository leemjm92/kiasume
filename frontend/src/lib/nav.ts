// A few screens, no router library: the triage list at /, the tracker at /applications, a posting's
// application at /apply/<id>, and /settings.
import { useSyncExternalStore } from 'react'

const listeners = new Set<() => void>()
window.addEventListener('popstate', () => listeners.forEach(l => l()))

export function navigate(path: string) {
  if (path === location.pathname) return
  history.pushState(null, '', path)
  window.scrollTo(0, 0)
  listeners.forEach(l => l())
}

export function usePath(): string {
  return useSyncExternalStore(l => { listeners.add(l); return () => listeners.delete(l) }, () => location.pathname)
}

export const applyPath = (id: string) => `/apply/${encodeURIComponent(id)}`

export function applyId(path: string): string | null {
  const m = path.match(/^\/apply\/(.+)$/)
  if (!m) return null
  try { return decodeURIComponent(m[1]) } catch { return m[1] }  // a mangled link: "no posting …", not a blank page
}
