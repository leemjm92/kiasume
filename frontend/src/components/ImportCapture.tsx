// Import the browser extension's export: a zip of the LinkedIn jobs captured as you browsed. The server
// stores each one (no Claude parse: the fields are already there) unless it is already stored, then ranks
// the new ones for you. Shown inside Add posting, which keeps the job (lib/capture.ts), so closing the
// dialog doesn't stop following it.
import { FileArchiveIcon } from 'lucide-react'
import { JobProgress } from '@/components/kit'
import type { useImport } from '@/lib/capture'
import { cn } from '@/lib/utils'

export function ImportCapture({ imp }: { imp: ReturnType<typeof useImport> }) {
  const { job, name, step, summary, failures, pick } = imp
  return (
    <div className="flex flex-col gap-2 border-t pt-3">
      <span className="text-xs text-muted-foreground">Or import the browser extension’s export</span>
      <label className={cn('flex h-11 cursor-pointer items-center justify-center gap-2 rounded-md border border-dashed text-sm sm:h-9',
        'hover:bg-accent', job.running && 'pointer-events-none opacity-60')}>
        <FileArchiveIcon className="size-4" />{name || 'Import extension export (.zip)'}
        <input type="file" accept=".zip,application/zip" className="sr-only"
          onChange={e => { void pick(e.target.files?.[0]); e.target.value = '' }} />
      </label>
      <JobProgress job={job} label={step || 'Importing'} onStop={() => { job.cancel().catch(() => {}) }} />
      {job.status === 'error' && job.error && <p className="text-sm text-fail" role="alert">{job.error}</p>}
      {summary && (
        <p className="text-sm" role="status">
          {summary.added} added, {summary.existing} already there
          {summary.failed > 0 && <>, {summary.failed} failed</>}
          {' · '}{summary.ranked} ranked
          {summary.rank_failed > 0 && <> ({summary.rank_failed} couldn’t be ranked now; Rank picks them up later)</>}
          {job.status === 'cancelled' && <>. Stopped: Rank picks up the rest later</>}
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
