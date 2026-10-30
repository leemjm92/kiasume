import { SquareIcon, WifiOffIcon } from 'lucide-react'
import type { ReactNode } from 'react'
import { Button } from '@/components/ui/button'
import { Progress } from '@/components/ui/progress'
import type { JobState } from '@/lib/jobs'

/** Progress of a server-side job: label, "3 of 24", bar, Stop. Renders nothing when the job isn't running. */
export function JobProgress({ job, label, onStop }: { job: JobState; label: ReactNode; onStop?: () => void }) {
  if (job.status !== 'running') return null
  const pctDone = job.total ? (Math.min(job.done, job.total) / job.total) * 100 : 0
  return (
    <div className="flex min-w-0 items-center gap-3 text-xs text-muted-foreground" role="status" aria-live="polite">
      <span className="truncate">{label}{job.total ? <span className="tabular"> · {job.done} of {job.total}</span> : null}</span>
      <Progress value={pctDone} className="h-1 w-24 sm:w-32" />
      {job.reconnecting && <span className="inline-flex items-center gap-1 text-unsure-foreground dark:text-unsure"><WifiOffIcon className="size-3.5" />Reconnecting</span>}
      {onStop && <Button size="sm" variant="ghost" onClick={onStop} className="h-7 px-2"><SquareIcon className="size-3 fill-current" />Stop</Button>}
    </div>
  )
}
