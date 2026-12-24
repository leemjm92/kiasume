// The Applications tab (/applications): everything you applied to, grouped by where it stands (no reply is
// derived on the server), with one-tap next steps and the timeline per application. Built for the phone,
// where most updates happen straight from an email: full-width rows, large buttons, dialogs that fit.
// On desktop it mirrors the Jobs screen: the list on the left, the chosen application on the right.
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { BellIcon, ChevronDownIcon, ExternalLinkIcon, FileTextIcon, PencilIcon, PlusIcon, SendHorizontalIcon, TriangleAlertIcon } from 'lucide-react'
import { useState } from 'react'
import { Analytics } from '@/components/Analytics'
import { EmptyHint, Pane } from '@/components/kit'
import { PageFrame } from '@/components/PageFrame'
import { Button } from '@/components/ui/button'
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Skeleton } from '@/components/ui/skeleton'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { Textarea } from '@/components/ui/textarea'
import { useIsDesktop } from '@/hooks/use-media-query'
import { api } from '@/lib/api'
import type { Me } from '@/lib/auth'
import { applyPath, navigate } from '@/lib/nav'
import { toast } from '@/lib/toast'
import { eventText, GROUPS, nextSteps, refreshApplications, shortDate, STAGE_TEXT, STAGE_TONE, stageText, today } from '@/lib/tracker'
import { cn } from '@/lib/utils'
import { SOURCE_SHORT, type AppEvent, type Application, type Stage } from '@/lib/types'

const FINISHED = new Set(['accepted', 'declined', 'rejected', 'withdrawn'])
const STAGES = Object.keys(STAGE_TEXT).filter(s => s !== 'no_reply') as Stage[]
const TAB_KEY = 'jf-applications-tab'

export function ApplicationsPage({ me }: { me: Me }) {
  const [tab, setTab] = useState(() => localStorage.getItem(TAB_KEY) ?? 'pipeline')
  return (
    <PageFrame me={me} title="Applications">
      <Tabs value={tab} onValueChange={v => { localStorage.setItem(TAB_KEY, v); setTab(v) }} className="gap-4">
        <TabsList className="w-full sm:w-fit">
          <TabsTrigger value="pipeline" className="flex-1 sm:flex-none">Pipeline</TabsTrigger>
          <TabsTrigger value="analytics" className="flex-1 sm:flex-none">Analytics</TabsTrigger>
        </TabsList>
        <TabsContent value="pipeline"><Pipeline /></TabsContent>
        <TabsContent value="analytics"><Analytics /></TabsContent>
      </Tabs>
    </PageFrame>
  )
}

function Pipeline() {
  const q = useQuery({ queryKey: ['applications'], queryFn: () => api<Application[]>('/api/applications') })
  const isDesktop = useIsDesktop()
  const [open, setOpen] = useState<string | null>(null)
  if (q.error && !q.data) return <EmptyHint icon={TriangleAlertIcon} title="Couldn’t load your applications" description={String(q.error)} />
  if (!q.data) return <div className="flex flex-col gap-2">{[0, 1, 2].map(i => <Skeleton key={i} className="h-16" />)}</div>
  if (!q.data.length) {
    return <EmptyHint icon={SendHorizontalIcon} title="No applications yet" className="py-12"
      description="Mark a posting Applied (or press q on it) and it shows up here, with what you sent." />
  }
  const due = q.data.filter(a => a.follow_up).length
  // Desktop: something is always shown on the right, the first application until you pick one.
  const chosen = q.data.find(a => a.id === open) ?? (isDesktop ? q.data[0] : undefined)
  const list = (
    <div className="flex flex-col gap-4">
      {due > 0 && (
        <p className="flex items-center gap-2 text-sm text-unsure-foreground dark:text-unsure">
          <BellIcon className="size-4" />{due} application{due === 1 ? '' : 's'} quiet for a while: worth a follow-up?
        </p>
      )}
      {GROUPS.map(g => {
        const apps = q.data.filter(a => a.status === g)
        return apps.length > 0 && (
          <Group key={g} title={STAGE_TEXT[g]} count={apps.length} defaultOpen={!FINISHED.has(g)}>
            {apps.map(a => (
              <Row key={a.id} a={a} open={a.id === chosen?.id} inline={!isDesktop}
                onToggle={() => setOpen(isDesktop || open !== a.id ? a.id : null)} />
            ))}
          </Group>
        )
      })}
    </div>
  )
  if (!isDesktop) return list
  return (
    <div className="grid grid-cols-[minmax(0,380px)_minmax(0,1fr)] items-start gap-4 2xl:grid-cols-[minmax(0,460px)_minmax(0,1fr)]">
      <div className="sticky top-4 max-h-[calc(100vh-2rem)] overflow-auto">{list}</div>
      {chosen && (
        <Pane title={<span className="flex flex-col gap-0.5 whitespace-normal wrap-anywhere">
          <span className="text-base leading-snug">{chosen.title}</span>
          <span className="text-xs font-normal text-muted-foreground">{chosen.company ?? '?'} · {SOURCE_SHORT[chosen.source] ?? chosen.source}</span>
        </span>}
          actions={<span className={cn('rounded-md px-1.5 py-0.5 text-[0.7rem]', STAGE_TONE[chosen.status] ?? 'bg-muted text-foreground')}>{stageText(chosen)}</span>}
          className="sticky top-4">
          <Body key={chosen.id} a={chosen} />
        </Pane>
      )}
    </div>
  )
}

function Group({ title, count, defaultOpen, children }: { title: string; count: number; defaultOpen: boolean; children: React.ReactNode }) {
  return (
    <Collapsible defaultOpen={defaultOpen} className="flex flex-col gap-2">
      <CollapsibleTrigger className="group flex min-h-9 items-center gap-1 text-left text-sm font-medium">
        <ChevronDownIcon className="size-4 transition-transform group-data-[state=open]:rotate-180" />
        {title}<span className="tabular font-normal text-muted-foreground"> · {count}</span>
      </CollapsibleTrigger>
      <CollapsibleContent>
        <ul className="flex flex-col divide-y overflow-hidden rounded-xl border bg-card">{children}</ul>
      </CollapsibleContent>
    </Collapsible>
  )
}

type Editing = { mode: 'add'; stage: Stage } | { mode: 'edit'; event: AppEvent }

// inline (phones): the row opens in place. Otherwise the open row is highlighted and shown on the right.
function Row({ a, open, inline, onToggle }: { a: Application; open: boolean; inline: boolean; onToggle: () => void }) {
  const since = a.days_since === 0 ? 'today' : a.days_since < 0 ? shortDate(a.last_date) : `${a.days_since} d ago`
  return (
    <li className={cn('flex flex-col', a.follow_up && 'border-l-4 border-l-unsure')}>
      <button type="button" onClick={onToggle} aria-expanded={inline ? open : undefined} aria-current={!inline && open ? 'true' : undefined}
        className={cn('flex min-h-16 w-full items-start gap-3 px-4 py-3 text-left', !inline && open ? 'bg-accent' : 'hover:bg-accent/50')}>
        <span className="min-w-0 flex-1">
          <span className="block text-sm font-medium leading-snug wrap-anywhere">{a.title}</span>
          <span className="block truncate text-xs text-muted-foreground">
            {a.company ?? '?'} · {SOURCE_SHORT[a.source] ?? a.source}
          </span>
          {a.follow_up && (
            <span className="mt-1 flex items-center gap-1 text-xs text-unsure-foreground dark:text-unsure">
              <BellIcon className="size-3.5" />Follow up? Nothing since {shortDate(a.last_date)}
            </span>
          )}
        </span>
        <span className="flex shrink-0 flex-col items-end gap-1">
          <span className={cn('rounded-md px-1.5 py-0.5 text-[0.7rem]', STAGE_TONE[a.status] ?? 'bg-muted text-foreground')}>
            {stageText(a)}
          </span>
          <span className="tabular text-xs text-muted-foreground">{since}</span>
        </span>
      </button>

      {inline && open && <div className="border-t bg-muted/30 px-4 py-3"><Body a={a} /></div>}
    </li>
  )
}

// Next steps, the timeline (each event editable) and links: inside the row on phones, the right pane on desktop.
function Body({ a }: { a: Application }) {
  const [editing, setEditing] = useState<Editing | null>(null)
  const steps = nextSteps(a)
  return (
    <div className="flex flex-col gap-3">
      {steps.length > 0 && (
        <div className="flex flex-col gap-1.5">
          <span className="text-xs text-muted-foreground">Log what happened</span>
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
            {steps.map(s => (
              <Button key={s} variant="outline" className="h-11 justify-start bg-background sm:h-9"
                onClick={() => setEditing({ mode: 'add', stage: s })}>
                <PlusIcon />{s === 'interview' && a.events.some(e => e.stage === 'interview') ? 'Next interview' : STAGE_TEXT[s]}
              </Button>
            ))}
          </div>
        </div>
      )}
      <ol className="flex flex-col">
        {[...a.events].reverse().map(e => (
          <li key={e.id} className="flex items-start gap-3 border-l-2 py-1.5 pl-3">
            <span className="tabular w-14 shrink-0 text-xs text-muted-foreground">{shortDate(e.on_date)}</span>
            <span className="min-w-0 flex-1 text-sm wrap-anywhere">
              {eventText(e)}
              {e.note && <span className="block text-xs text-muted-foreground">{e.note}</span>}
            </span>
            <Button size="icon" variant="ghost" aria-label={`Edit ${eventText(e)}`} className="-my-1 size-9"
              onClick={() => setEditing({ mode: 'edit', event: e })}><PencilIcon /></Button>
          </li>
        ))}
      </ol>
      <div className="flex flex-wrap gap-x-4 gap-y-1 text-sm">
        <a href={applyPath(a.id)} onClick={ev => { ev.preventDefault(); navigate(applyPath(a.id)) }}
          className="inline-flex min-h-9 items-center gap-1 text-sure hover:underline"><FileTextIcon className="size-4" />Application page</a>
        {a.url && <a href={a.url} target="_blank" rel="noreferrer"
          className="inline-flex min-h-9 items-center gap-1 text-sure hover:underline"><ExternalLinkIcon className="size-4" />Posting</a>}
        {a.closes && <span className="inline-flex min-h-9 items-center text-xs text-muted-foreground">Closes {shortDate(a.closes)}</span>}
      </div>
      {editing && <EventDialog a={a} editing={editing} onClose={() => setEditing(null)} />}
    </div>
  )
}

function EventDialog({ a, editing, onClose }: { a: Application; editing: Editing; onClose: () => void }) {
  const qc = useQueryClient()
  const ev = editing.mode === 'edit' ? editing.event : null
  const [stage, setStage] = useState<Stage>(ev ? ev.stage : (editing as { stage: Stage }).stage)
  const [date, setDate] = useState(ev?.on_date ?? today())
  const [note, setNote] = useState(ev?.note ?? '')
  const [saving, setSaving] = useState(false)

  async function run(path: string, body: unknown, done: string) {
    if (!date) { toast('Enter the full date'); return }  // empty while half typed
    setSaving(true)
    try {
      await api(path, body)
      refreshApplications(qc, a.id)
      toast(done, 'success')
      onClose()
    } catch { /* api() already toasted */ } finally { setSaving(false) }
  }
  const save = () => ev
    ? run('/api/applications/event/edit', { event_id: ev.id, stage: ev.stage === 'applied' ? null : stage, on_date: date, note }, 'Saved')
    : run('/api/applications/event', { id: a.id, stage, on_date: date, note }, `Logged: ${STAGE_TEXT[stage].toLowerCase()}`)
  const remove = () => {
    if (ev && confirm(`Delete “${eventText(ev)}” from this timeline?`)) void run('/api/applications/event/delete', { event_id: ev.id }, 'Deleted')
  }

  return (
    <Dialog open onOpenChange={o => { if (!o) onClose() }}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>{ev ? 'Edit event' : STAGE_TEXT[stage]}</DialogTitle>
          <DialogDescription className="line-clamp-2 wrap-anywhere">{a.title}{a.company ? ` · ${a.company}` : ''}</DialogDescription>
        </DialogHeader>
        <div className="flex flex-col gap-4">
          {(!ev || ev.stage !== 'applied') && (
            <div className="flex flex-col gap-1.5">
              <label className="text-xs text-muted-foreground" htmlFor="event-stage">What happened</label>
              <Select value={stage} onValueChange={v => setStage(v as Stage)}>
                <SelectTrigger id="event-stage" className="h-11 w-full sm:h-9"><SelectValue /></SelectTrigger>
                <SelectContent position="popper">
                  {STAGES.filter(s => s !== 'applied').map(s => <SelectItem key={s} value={s}>{STAGE_TEXT[s]}</SelectItem>)}
                </SelectContent>
              </Select>
            </div>
          )}
          <div className="flex flex-col gap-1.5">
            <label className="text-xs text-muted-foreground" htmlFor="event-date">On</label>
            <Input id="event-date" type="date" value={date} max={today()} onChange={e => setDate(e.target.value)} className="h-11 sm:h-9" />
          </div>
          <div className="flex flex-col gap-1.5">
            <label className="text-xs text-muted-foreground" htmlFor="event-note">Note (optional)</label>
            <Textarea id="event-note" value={note} onChange={e => setNote(e.target.value)} rows={2} className="text-sm"
              placeholder={stage === 'interview' ? 'Who, what format' : stage === 'rejected' ? 'Any reason given' : ''} />
          </div>
        </div>
        <DialogFooter className="gap-2">
          {ev && <Button variant="ghost" disabled={saving} onClick={remove} className="h-11 text-fail sm:mr-auto sm:h-9">Delete</Button>}
          <Button variant="outline" onClick={onClose} className="h-11 sm:h-9">Cancel</Button>
          <Button disabled={saving} onClick={() => void save()} className="h-11 sm:h-9">{ev ? 'Save' : 'Log it'}</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
