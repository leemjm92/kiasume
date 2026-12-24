// How your applications are going: the funnel, applications per week, then response and interview rates
// by the classifier's score band, source and role type, and time to a first reply for government vs.
// private employers. Plain bars and tables (one hue, every number written out), readable on a phone.
// Flow swaps all that for one Sankey of where the applications went.
import { useQuery } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { BarChart3Icon, TriangleAlertIcon } from 'lucide-react'
import { Flow } from '@/components/Flow'
import { EmptyHint, Stat, StatRow } from '@/components/kit'
import { Skeleton } from '@/components/ui/skeleton'
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { api } from '@/lib/api'
import { shortDate } from '@/lib/tracker'
import { ROLE_TEXT, SOURCE_SHORT, type Rates, type Stats } from '@/lib/types'

const FUNNEL_TEXT: Record<string, string> = {
  applied: 'Applied', responded: 'Any response', assessment_or_interview: 'Assessment or interview', offer: 'Offer',
  accepted: 'Accepted',
}
const pct = (x: number | null) => (x == null ? '–' : `${Math.round(x * 100)}%`)
const VIEW_KEY = 'jf-analytics-view'

export function Analytics() {
  const q = useQuery({ queryKey: ['stats'], queryFn: () => api<Stats>('/api/applications/stats') })
  const [view, setView] = useState(() => localStorage.getItem(VIEW_KEY) === 'flow' ? 'flow' : 'overview')
  useEffect(() => { localStorage.setItem(VIEW_KEY, view) }, [view])
  if (q.error && !q.data) return <EmptyHint icon={TriangleAlertIcon} title="Couldn’t load the numbers" description={String(q.error)} />
  if (!q.data) return <Skeleton className="h-96" />
  const s = q.data
  if (!s.total) return <EmptyHint icon={BarChart3Icon} title="Nothing to count yet" className="py-12"
    description="Numbers appear once you have applied to something." />
  const by = Object.fromEntries(s.funnel.map(f => [f.key, f.count]))
  return (
    <div className="flex flex-col gap-6">
      <StatRow>
        <Stat label="Applications" value={s.total} />
        <Stat label="Response rate" value={pct(by.responded / s.total)} hint="Any reply from the employer, rejections included." />
        <Stat label="Interview rate" value={pct(by.assessment_or_interview / s.total)} hint="Reached an assessment or an interview." />
      </StatRow>

      <ToggleGroup type="single" variant="outline" size="sm" spacing={0} value={view} aria-label="View"
        onValueChange={v => { if (v) setView(v) }} className="self-end">
        <ToggleGroupItem value="overview" className="h-9 px-3">Overview</ToggleGroupItem>
        <ToggleGroupItem value="flow" className="h-9 px-3">Flow</ToggleGroupItem>
      </ToggleGroup>

      {view === 'flow' ? (
        <Section title="Where your applications went"
          hint="Left to right: each step reached, and where applications ended at that step.">
          <Flow flow={s.flow} total={s.total} />
        </Section>
      ) : <div className="grid grid-cols-[minmax(0,1fr)] gap-6 xl:grid-cols-2">
        <Section title="Funnel">
          <ul className="flex flex-col gap-2">
            {s.funnel.map(f => (
              <li key={f.key} className="flex flex-col gap-1">
                <div className="flex items-baseline justify-between gap-2 text-sm">
                  <span>{FUNNEL_TEXT[f.key] ?? f.key}</span>
                  <span className="tabular text-muted-foreground">{f.count} · {pct(f.count / s.total)}</span>
                </div>
                <Bar value={f.count / s.total} label={`${FUNNEL_TEXT[f.key]}: ${f.count} of ${s.total}`} />
              </li>
            ))}
          </ul>
        </Section>

        <Section title="Applications per week" hint="Weeks start on Monday.">
          <Weeks weeks={s.per_week.slice(-16)} />
        </Section>

        <Section title="Classifier score vs. outcome" hint="Does a higher Haiku score mean more replies?">
          <RatesTable rows={s.by_band} first="Score" name={k => k === 'unranked' ? 'Not ranked' : k} />
        </Section>

        <Section title="By source">
          <RatesTable rows={s.by_source} first="Source" name={k => SOURCE_SHORT[k] ?? k} />
        </Section>

        <Section title="By role type">
          <RatesTable rows={s.by_role} first="Role" name={k => ROLE_TEXT[k] ?? (k === 'unranked' ? 'Not ranked' : k)} />
        </Section>

        <Section title="Time to first response"
          hint="Government: Careers@Gov, the public service Workday site, or an employer seen there.">
          <Table>
            <TableHeader>
              <TableRow><TableHead>Employer</TableHead><TableHead className="text-right">Replies</TableHead>
                <TableHead className="text-right">Median</TableHead></TableRow>
            </TableHeader>
            <TableBody>
              {s.response_time.map(r => (
                <TableRow key={r.key}>
                  <TableCell>{r.key === 'government' ? 'Government' : 'Private'}</TableCell>
                  <TableCell className="tabular text-right">{r.responses} of {r.applications}</TableCell>
                  <TableCell className="tabular text-right">{r.median_days == null ? '–' : `${r.median_days} d`}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </Section>
      </div>}
    </div>
  )
}

function Section({ title, hint, children }: { title: string; hint?: string; children: React.ReactNode }) {
  return (
    <section className="flex flex-col gap-3 rounded-xl border bg-card p-4">
      <div className="flex flex-col gap-0.5">
        <h2 className="text-sm font-medium">{title}</h2>
        {hint && <p className="text-xs text-muted-foreground">{hint}</p>}
      </div>
      {children}
    </section>
  )
}

function Bar({ value, label }: { value: number; label: string }) {
  return (
    <div className="h-2.5 w-full rounded-full bg-muted" title={label}>
      <div className="h-full rounded-full bg-sure" style={{ width: `${Math.max(value > 0 ? 2 : 0, value * 100)}%` }} />
    </div>
  )
}

function Weeks({ weeks }: { weeks: Stats['per_week'] }) {
  const max = Math.max(1, ...weeks.map(w => w.count))
  return (
    <div className="flex flex-col gap-1">
      <div className="flex h-32 items-end gap-0.5" role="img"
        aria-label={weeks.map(w => `week of ${shortDate(w.week)}: ${w.count}`).join(', ')}>
        {weeks.map(w => (
          <div key={w.week} className="flex h-full min-w-0 flex-1 flex-col items-center justify-end gap-1"
            title={`Week of ${shortDate(w.week)}: ${w.count}`}>
            {w.count > 0 && <span className="tabular text-[0.65rem] text-muted-foreground">{w.count}</span>}
            <div className="w-full max-w-8 rounded-t bg-sure" style={{ height: `${(w.count / max) * 100}%` }} />
          </div>
        ))}
      </div>
      <div className="flex justify-between border-t pt-1 text-[0.7rem] text-muted-foreground">
        <span>{shortDate(weeks[0].week)}</span>
        {weeks.length > 1 && <span>{shortDate(weeks[weeks.length - 1].week)}</span>}
      </div>
    </div>
  )
}

function RatesTable({ rows, first, name }: { rows: Rates[]; first: string; name: (key: string) => string }) {
  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>{first}</TableHead><TableHead className="text-right">Sent</TableHead>
          <TableHead className="text-right">Replies</TableHead><TableHead className="text-right">Interviews</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {rows.map(r => (
          <TableRow key={r.key}>
            <TableCell className="max-w-32 truncate sm:max-w-none">{name(r.key)}</TableCell>
            <TableCell className="tabular text-right">{r.applications}</TableCell>
            <TableCell className="tabular text-right">{pct(r.response_rate)}</TableCell>
            <TableCell className="tabular text-right">{pct(r.interview_rate)}</TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  )
}
