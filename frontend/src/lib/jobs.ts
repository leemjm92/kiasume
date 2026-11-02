// Follow a server-side job (jobs_filter/web/jobs.py) over SSE. Adapted from the lfm3 demos.
//
//   const job = useJob<Item>('rank', item => ...)
//   await job.start('/api/rank', {})   // POSTs, then streams progress items into onItem
//   job.running, job.done, job.total, job.status, job.error
//
// The job id is kept in sessionStorage under `key`, so reloading the page (or the phone killing the tab)
// replays the finished items and keeps following the job. EventSource reconnects on its own after a blip and
// sends Last-Event-ID, so no item is missed or duplicated.
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { api } from './api'
import { toast } from './toast'

export type JobStatus = 'idle' | 'running' | 'done' | 'error' | 'cancelled' | 'lost'
export type JobSnapshot = { id: string; kind: string; status: Exclude<JobStatus, 'idle' | 'lost'>; done: number;
  total: number; error: string | null; meta: Record<string, unknown> }

export type JobState = { id: string | null; status: JobStatus; done: number; total: number; error: string | null;
  meta: Record<string, unknown>; reconnecting: boolean }

const IDLE: JobState = { id: null, status: 'idle', done: 0, total: 0, error: null, meta: {}, reconnecting: false }

export function useJob<T>(key: string, onItem: (item: T, meta: Record<string, unknown>) => void,
                          onEnd?: (snap: JobSnapshot) => void) {
  const [state, setState] = useState<JobState>(IDLE)
  const es = useRef<EventSource | null>(null)
  const cb = useRef({ onItem, onEnd })
  useLayoutEffect(() => { cb.current = { onItem, onEnd } })
  const followRef = useRef<(id: string) => void>(() => {})
  const storeKey = `jfjob:${key}`

  const follow = useCallback((id: string) => {
    es.current?.close()
    const src = new EventSource(`/api/jobs/${id}/events?start=0`)
    es.current = src
    let meta: Record<string, unknown> = {}
    src.addEventListener('start', e => {
      const s = JSON.parse((e as MessageEvent).data) as JobSnapshot
      meta = s.meta
      setState(st => ({ ...st, id, status: 'running', total: s.total, meta, error: null, reconnecting: false,
                        done: s.done }))
    })
    src.addEventListener('item', e => {
      // Progress comes from the server (`_done` / `_total`), not from counting events.
      const item = JSON.parse((e as MessageEvent).data) as T & { _done?: number; _total?: number }
      cb.current.onItem(item, meta)
      setState(st => ({ ...st, done: item._done ?? st.done, total: item._total || st.total, reconnecting: false }))
    })
    src.addEventListener('end', e => {
      const s = JSON.parse((e as MessageEvent).data) as JobSnapshot
      src.close()
      sessionStorage.removeItem(storeKey)
      setState(st => ({ ...st, status: s.status, done: s.done, total: s.total, error: s.error, reconnecting: false }))
      if (s.status === 'error') toast(`Job failed: ${s.error}`)
      cb.current.onEnd?.(s)
    })
    src.onerror = async () => {
      if (src.readyState === EventSource.CLOSED) {
        // The stream was refused (job gone, e.g. the server restarted). Check before giving up.
        try {
          await api(`/api/jobs/${id}`, undefined, { quiet: true, retries: 1 })
          followRef.current(id)
        } catch {
          sessionStorage.removeItem(storeKey)
          setState(st => ({ ...st, status: 'lost', reconnecting: false,
                            error: 'Lost track of the job (the server restarted?). Run it again.' }))
          toast('Lost track of the running job (the server may have restarted). Please run it again.')
        }
      } else {
        setState(st => ({ ...st, reconnecting: true }))  // EventSource retries by itself
      }
    }
    sessionStorage.setItem(storeKey, id)
  }, [storeKey])
  useLayoutEffect(() => { followRef.current = follow }, [follow])

  // Resume a job that was running when the page was last open.
  useEffect(() => {
    const id = sessionStorage.getItem(storeKey)
    if (id) follow(id)
    return () => es.current?.close()
  }, [follow, storeKey])

  const start = useCallback(async (path: string, body: unknown) => {
    setState({ ...IDLE, status: 'running' })
    try {
      const snap = await api<JobSnapshot>(path, body)
      setState(st => ({ ...st, id: snap.id, total: snap.total, meta: snap.meta }))
      follow(snap.id)
      return snap
    } catch (e) {
      setState({ ...IDLE, status: 'error', error: e instanceof Error ? e.message : String(e) })
      throw e
    }
  }, [follow])

  const cancel = useCallback(async () => {
    if (state.id) await api(`/api/jobs/${state.id}/cancel`, {})
  }, [state.id])

  // Follow a job started elsewhere (e.g. a draft started by marking the posting interested).
  const attach = useCallback((id: string) => {
    setState(st => ({ ...st, id, status: 'running' }))
    follow(id)
  }, [follow])

  return { ...state, running: state.status === 'running', start, cancel, attach }
}
