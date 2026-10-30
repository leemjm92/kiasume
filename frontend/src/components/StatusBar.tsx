// What is running: the LinkedIn session (launchd), fetch and rank (CLI or this UI), and counts.
import { ActivityIcon, CircleDotIcon, PauseCircleIcon, ShieldAlertIcon } from 'lucide-react'
import { InfoTip } from '@/components/kit'
import { cn } from '@/lib/utils'
import { ago, clock, type Status } from '@/lib/types'

export function StatusBar({ s, className }: { s: Status | undefined; className?: string }) {
  if (!s) return null
  const li = s.linkedin, st = li.state
  const lastFetch = Object.entries(s.last_runs).filter(([k]) => k !== 'linkedin').map(([, v]) => v).sort().at(-1)
  const openQueries = st.queries ? Object.values(st.queries).filter(q => !q.done).length : null

  let linkedin: React.ReactNode
  if (!li.enabled) linkedin = <span>LinkedIn off</span>
  else if (li.cooldown) linkedin = <span className="inline-flex items-center gap-1 text-fail"><ShieldAlertIcon className="size-3.5" />LinkedIn cooling down until {clock(li.cooldown.until)}</span>
  else if (li.running_pid || st.active) linkedin = (
    <span className="inline-flex items-center gap-1">
      <CircleDotIcon className={cn('size-3.5', li.running_pid ? 'animate-pulse text-sure' : 'text-muted-foreground')} />
      LinkedIn round {st.rounds ?? 0}{openQueries != null && ` · ${openQueries} queries open`} · queue {li.queue}
    </span>)
  else linkedin = <span className="inline-flex items-center gap-1"><PauseCircleIcon className="size-3.5" />LinkedIn next {clock(st.next_allowed)}</span>

  const busy = (b: Status['fetch'], what: string) => b.running &&
    <span className="inline-flex items-center gap-1 text-sure"><ActivityIcon className="size-3.5" />{what}{b.where === 'cli' ? ' (command line)' : ''}</span>

  return (
    <div className={cn('flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted-foreground', className)} role="status">
      {linkedin}
      {li.log_tail.length > 0 && (
        <InfoTip label="LinkedIn log"><span className="whitespace-pre-wrap font-mono text-[0.7rem]">{li.log_tail.join('\n')}</span></InfoTip>
      )}
      {busy(s.fetch, 'Fetching')}
      {busy(s.classify, 'Ranking')}
      <span className="tabular">{s.counts.classified ?? 0} ranked · {s.pending} to rank</span>
      <span>Last fetch {ago(lastFetch)}</span>
    </div>
  )
}
