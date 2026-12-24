// The import of the browser extension's zip (components/ImportCapture.tsx), as a hook so that Add posting
// can hold it: the dialog's content is gone while it is closed, the job isn't.
import { useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useJob } from './jobs'
import { toast } from './toast'

const MAX_BYTES = 25 * 1024 * 1024

type Summary = { postings: number; added: number; existing: number; failed: number; ranked: number; rank_failed: number }
type Item = Partial<Summary> & { type: string; title?: string; name?: string; error?: string }

/** The running (or last) import. `open`: whether the dialog is showing, else the outcome is a toast. */
export function useImport(open: boolean) {
  const qc = useQueryClient()
  const [name, setName] = useState('')
  const [step, setStep] = useState('')
  const [summary, setSummary] = useState<Summary | null>(null)
  const [failures, setFailures] = useState<string[]>([])
  const job = useJob<Item>('import', item => {
    if (item.type === 'start') { setSummary(null); setFailures([]) }  // following again replays every item
    if (item.type === 'added') setStep(item.existing ? 'Already there' : 'Saved')
    if (item.type === 'ranking') setStep('Ranking the new ones for you')
    if (item.type === 'failed') setFailures(f => [...f, `${item.name}: ${item.error}`])
    if (item.type === 'summary') {
      const s = item as Summary
      setSummary(s)
      if (!open) toast(`Import finished: ${s.added} added, ${s.existing} already there${s.failed ? `, ${s.failed} failed` : ''}`, 'success')
    }
  }, () => {
    // Also after Stop or an error: what was saved before that is there.
    for (const k of ['postings', 'facets', 'status']) void qc.invalidateQueries({ queryKey: [k] })
  })

  async function pick(file: File | undefined) {
    if (!file) return
    if (file.size > MAX_BYTES) { toast('That zip is over 25 MB'); return }
    setName(file.name)
    setSummary(null)
    setFailures([])
    setStep('Reading the zip')
    const bytes = new Uint8Array(await file.arrayBuffer())
    let bin = ''
    for (let i = 0; i < bytes.length; i += 0x8000) bin += String.fromCharCode(...bytes.subarray(i, i + 0x8000))
    job.start('/api/postings/import', { zip_base64: btoa(bin) }).catch(() => {})
  }

  return { job, name, step, summary, failures, pick }
}
