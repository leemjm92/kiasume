// One posting: Haiku's verdict first, then the facts, then the posting text. When the pane is wide
// (a desktop monitor) the posting text opens in a second column beside the analysis.
import { useQuery } from '@tanstack/react-query'
import { ChevronDownIcon, ExternalLinkIcon, TriangleAlertIcon } from 'lucide-react'
import { EmptyHint } from '@/components/kit'
import { Badge } from '@/components/ui/badge'
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible'
import { Skeleton } from '@/components/ui/skeleton'
import { api } from '@/lib/api'
import { useMediaQuery } from '@/hooks/use-media-query'
import { usePersistedOpen } from '@/hooks/use-persisted-open'
import { cn } from '@/lib/utils'
import { FIT_LABEL, FIT_TONE, ROLE_TEXT, SOURCE_SHORT, type PostingDetail } from '@/lib/types'
import { ApplicationPanel } from './ApplicationPanel'
import { MarkBar } from './MarkBar'

const REMOTE_TEXT: Record<string, string> = {
  eligible: 'Remote, open to Singapore', unclear: 'Remote, eligibility unclear', not_eligible: 'Remote, not open to Singapore',
}

export function Detail({ id, onMarked, sticky }: { id: string; onMarked: (next: boolean) => void; sticky: boolean }) {
  const [analysisOpen, setAnalysisOpen] = usePersistedOpen('jf-analysis-open', true)
  const wide = useMediaQuery('(min-width: 1536px)')  // matches 2xl, where the pane gets two columns
  const q = useQuery({ queryKey: ['posting', id], queryFn: () => api<PostingDetail>(`/api/posting?id=${encodeURIComponent(id)}`),
    refetchInterval: q => (q.state.data?.draft_job ? 5000 : false) })  // a background draft: show when it lands
  if (q.error) return <EmptyHint icon={TriangleAlertIcon} title="Couldn’t load this posting" description={String(q.error)} />
  if (!q.data) return <div className="flex flex-col gap-3"><Skeleton className="h-8 w-3/4" /><Skeleton className="h-24" /><Skeleton className="h-64" /></div>
  const d = q.data, v = d.payload
  const remote = v?.remote_eligibility && REMOTE_TEXT[v.remote_eligibility]
  const facts = [d.company, d.location, d.salary, d.posted_at && `posted ${d.posted_at.slice(0, 10)}`].filter(Boolean)

  return (
    <div className="@container flex flex-col gap-5">
      <header className="flex flex-col gap-2">
        <span className="text-xs text-muted-foreground">{SOURCE_SHORT[d.source] ?? d.source}</span>
        <h2 className="text-lg font-medium leading-snug">{d.title}</h2>
        <p className="text-sm text-muted-foreground">{facts.join(' · ')}</p>
        <div className="flex flex-wrap items-center gap-1.5">
          {d.fit && <span className={cn('tabular rounded-md px-2 py-0.5 text-sm font-medium', FIT_TONE[d.fit])}>{FIT_LABEL[d.fit]} · {d.score}</span>}
          {v && <Badge variant="outline" className="font-normal">{ROLE_TEXT[v.role_type] ?? v.role_type}</Badge>}
          {remote && <Badge variant="outline" className="font-normal">{remote}</Badge>}
          {d.url && <a href={d.url} target="_blank" rel="noreferrer" className="ml-auto inline-flex items-center gap-1 text-sm text-sure hover:underline">
            Open posting<ExternalLinkIcon className="size-3.5" /></a>}
        </div>
      </header>

      {!sticky && <MarkBar key={d.id} d={d} onMarked={onMarked} sticky={false} />}

      <div className="grid grid-cols-[minmax(0,1fr)] items-start gap-5 @5xl:grid-cols-2 @5xl:gap-8">
        <div className="flex min-w-0 flex-col gap-5">
          {v && (
            <Collapsible open={analysisOpen} onOpenChange={setAnalysisOpen}>
              <CollapsibleTrigger className="group flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground">
                <ChevronDownIcon className="size-4 transition-transform group-data-[state=open]:rotate-180" />Haiku's analysis
              </CollapsibleTrigger>
              <CollapsibleContent className="flex flex-col gap-3 pt-2">
                <p className="text-sm leading-relaxed">{v.summary}</p>
                <Points title="Why it fits" items={v.reasons} />
                <Points title="Gaps" items={v.gaps} />
                <Points title="Red flags" items={v.red_flags} tone="text-fail" />
                <p className="text-xs text-muted-foreground">
                  Seniority: {v.seniority_match.replace('_', ' ')} · Software depth asked: {v.swe_depth_required}
                  {v.interest_signals.length > 0 && <> · Interests: {v.interest_signals.join(', ')}</>}
                </p>
              </CollapsibleContent>
            </Collapsible>
          )}

          {d.also_posted_at.length > 0 && (
            <section className="flex flex-col gap-1 text-sm">
              <h3 className="text-xs text-muted-foreground">Also posted at</h3>
              {d.also_posted_at.map(u => <a key={u} href={u} target="_blank" rel="noreferrer" className="truncate text-sure hover:underline">{u}</a>)}
            </section>
          )}

          <ApplicationPanel d={d} />
        </div>

        <Collapsible key={String(wide)} defaultOpen={wide}>
          <CollapsibleTrigger className="group flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground">
            <ChevronDownIcon className="size-4 transition-transform group-data-[state=open]:rotate-180" />Posting text
          </CollapsibleTrigger>
          <CollapsibleContent className="pt-2">
            <p className="whitespace-pre-wrap rounded-lg bg-muted/60 p-3 text-sm leading-relaxed">{d.description || 'No description stored.'}</p>
          </CollapsibleContent>
        </Collapsible>
      </div>

      {/* Phones: last in the sheet so it stays pinned to the bottom while you read. */}
      {sticky && <MarkBar key={d.id} d={d} onMarked={onMarked} sticky />}
    </div>
  )
}

function Points({ title, items, tone }: { title: string; items: string[]; tone?: string }) {
  if (!items.length) return null
  return (
    <div className="flex flex-col gap-1">
      <h3 className="text-xs text-muted-foreground">{title}</h3>
      <ul className="flex list-disc flex-col gap-1 pl-5 text-sm leading-relaxed">
        {items.map((x, i) => <li key={i} className={tone}>{x}</li>)}
      </ul>
    </div>
  )
}
