// A few screens, no router library: the triage list at /, the tracker at /applications, a posting's
// application at /apply/<id>, and /settings.
import { useEffect, useSyncExternalStore } from 'react'

const listeners = new Set<() => void>()

// Editors with unsaved edits. Leaving asks first: a link, Back / Forward, a reload or closing the tab.
const unsaved = new Set<object>()

export function useUnsaved(dirty: boolean) {
  useEffect(() => {
    if (!dirty) return
    const editor = {}
    unsaved.add(editor)
    return () => { unsaved.delete(editor) }
  }, [dirty])
}

export const mayLeave = () => !unsaved.size || confirm('Leave without saving? Your unsaved edits will be lost.')

window.addEventListener('beforeunload', e => { if (unsaved.size) e.preventDefault() })

// The screen shown and its place in the history. On Back the URL has already moved when we hear of it, so
// staying means going back to `at`; until then the screen follows `shown`, not the URL.
let shown = location.pathname
let at: number = history.state?.at ?? 0
history.replaceState({ ...history.state, at }, '')

function show() {
  shown = location.pathname
  listeners.forEach(l => l())
}

window.addEventListener('popstate', e => {
  const to: number = e.state?.at ?? 0
  if (to === at) return  // back where we stayed
  if (location.pathname !== shown && !mayLeave()) { history.go(at - to); return }
  at = to
  show()
})

export function navigate(path: string) {
  if (path === shown || !mayLeave()) return
  history.pushState({ at: ++at }, '', path)
  window.scrollTo(0, 0)
  show()
}

export function usePath(): string {
  return useSyncExternalStore(l => { listeners.add(l); return () => listeners.delete(l) }, () => shown)
}

export const applyPath = (id: string) => `/apply/${encodeURIComponent(id)}`

export function applyId(path: string): string | null {
  const m = path.match(/^\/apply\/(.+)$/)
  if (!m) return null
  try { return decodeURIComponent(m[1]) } catch { return m[1] }  // a mangled link: "no posting …", not a blank page
}
