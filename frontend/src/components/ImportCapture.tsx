// Import the browser extension's export: a zip of the LinkedIn jobs captured as you browsed. The server
// stores each one (no Claude parse: the fields are already there) unless it is already stored, then ranks
// the new ones for you. Shown inside Add posting.
import { useQueryClient } from '@tanstack/react-query'
import { FileArchiveIcon } from 'lucide-react'
import { useState } from 'react'
import { JobProgress } from '@/components/kit'
import { useJob } from '@/lib/jobs'
import { toast } from '@/lib/toast'
import { cn } from '@/lib/utils'

const MAX_BYTES = 25 * 1024 * 1024

type Summary = { postings: number; added: number; existing: number; failed: number; ranked: number; rank_failed: number }
type Item = Partial<Summary> & { type: string; title?: string; name?: string; error?: string }

export function ImportCapture() {
  const qc = useQueryClient()
  const [name, setName] = useState('')
  const [step, setStep] = useState('')
  const [summary, setSummary] = useState<Summary | null>(null)
  const [failures, setFailures] = useState<string[]>([])
  const job = useJob<Item>('import', item => {
    if (item.type === 'added') setStep(item.existing ? 'Already there' : 'Saved')
    if (item.type === 'ranking') setStep('Ranking the new ones for you')
    if (item.type === 'failed') setFailures(f => [...f, `${item.name}: ${item.error}`])
    if (item.type === 'summary') setSummary(item as Summary)
  }, snap => {
    if (snap.status !== 'done') return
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

  return (
    <div className="flex flex-col gap-2 border-t pt-3">
      <span className="text-xs text-muted-foreground">Or import the browser extension’s export</span>
      <label className={cn('flex h-11 cursor-pointer items-center justify-center gap-2 rounded-md border border-dashed text-sm sm:h-9',
        'hover:bg-accent', job.running && 'pointer-events-none opacity-60')}>
        <FileArchiveIcon className="size-4" />{name || 'Import extension export (.zip)'}
        <input type="file" accept=".zip,application/zip" className="sr-only"
          onChange={e => { void pick(e.target.files?.[0]); e.target.value = '' }} />
      </label>
      <JobProgress job={job} label={step || 'Importing'} />
      {job.status === 'error' && job.error && <p className="text-sm text-fail" role="alert">{job.error}</p>}
      {summary && (
        <p className="text-sm" role="status">
          {summary.added} added, {summary.existing} already there
          {summary.failed > 0 && <>, {summary.failed} failed</>}
          {' · '}{summary.ranked} ranked
          {summary.rank_failed > 0 && <> ({summary.rank_failed} couldn’t be ranked now; Rank picks them up later)</>}
        </p>
      )}
      {failures.length > 0 && (
        <details className="text-xs text-muted-foreground">
          <summary className="cursor-pointer">What failed</summary>
          <ul className="mt-1 list-disc pl-4">{failures.slice(0, 50).map((f, i) => <li key={i} className="break-all">{f}</li>)}</ul>
        </details>
      )}
    </div>
  )
}
