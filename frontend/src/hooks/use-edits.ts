// Forms over data the server also changes: typed edits outlive a refetch and a save in flight.
import { useRef, useState } from 'react'
import { ApiError } from '@/lib/api'
import { useUnsaved } from '@/lib/nav'

const sameJson = (a: unknown, b: unknown) => a === b || JSON.stringify(a) === JSON.stringify(b)

/** The value being edited. A new server copy replaces it only while there is nothing unsaved; otherwise
 *  the edits stay and `conflict` is true until they are saved or `reload` takes the server's copy.
 *  Call `saved(sent)` once the server has what was sent. `version` changes when the server's copy came in. */
export function useEdits<T>(server: T, same: (a: T, b: T) => boolean = sameJson) {
  const [value, setValue] = useState(server)
  const [base, setBase] = useState(server)
  const [seen, setSeen] = useState(server)
  const [version, setVersion] = useState(0)
  const [conflict, setConflict] = useState(false)
  const dirty = !same(value, base)
  useUnsaved(dirty)

  if (!same(seen, server)) {
    setSeen(server)
    setBase(server)
    if (!dirty) {
      if (!same(value, server)) { setValue(server); setVersion(version + 1) }
    } else if (!same(base, server) && !same(value, server)) setConflict(true)
  }

  return {
    value, setValue, dirty, version, conflict: conflict && dirty,
    saved(sent: T) { setBase(sent); setConflict(false) },
    reload() { setValue(base); setConflict(false); setVersion(version + 1) },
  }
}

/** One run at a time for a button: `busy` while it runs, repeat clicks ignored. api() has already
 *  shown a failed request as a toast, so it ends here. */
export function useAction() {
  const [busy, setBusy] = useState(false)
  const running = useRef(false)
  async function run(fn: () => Promise<unknown>) {
    if (running.current) return
    running.current = true
    setBusy(true)
    try { await fn() } catch (e) { if (!(e instanceof ApiError)) throw e } finally { running.current = false; setBusy(false) }
  }
  return [busy, run] as const
}
