// Triage screen: queue on the left, posting on the right (full screen on phones), status and
// Fetch / Rank on top. Keyboard on desktop: k down / j up, q/w/e/r/t mark, n note, o open the posting.
import { keepPreviousData, useQuery, useQueryClient } from '@tanstack/react-query'
import { DownloadCloudIcon, FileUserIcon, InboxIcon, LogOutIcon, MoonIcon, SettingsIcon, SparklesIcon, SunIcon, TriangleAlertIcon, UserRoundIcon, XIcon } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { AddPosting } from '@/components/AddPosting'
import { AppliedDialog } from '@/components/AppliedDialog'
import { Detail } from '@/components/Detail'
import { FilterBar } from '@/components/FilterBar'
import { EmptyHint, JobProgress, Pane } from '@/components/kit'
import { Queue } from '@/components/Queue'
import { ResumeEditor } from '@/components/ResumeEditor'
import { StatusBar } from '@/components/StatusBar'
import { TopNav } from '@/components/TopNav'
import { Button } from '@/components/ui/button'
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel, DropdownMenuSeparator, DropdownMenuTrigger } from '@/components/ui/dropdown-menu'
import { Sheet, SheetClose, SheetContent, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { Skeleton } from '@/components/ui/skeleton'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import { useIsDesktop } from '@/hooks/use-media-query'
import { useTheme } from '@/hooks/use-theme'
import { api } from '@/lib/api'
import { logout, type Me } from '@/lib/auth'
import { navigate } from '@/lib/nav'
import { useJob } from '@/lib/jobs'
import { mark, NOTE_ID } from '@/lib/mark'
import { toast } from '@/lib/toast'
import { cn } from '@/lib/utils'
import { LABELS, postingsQuery, SOURCE_SHORT, type Facets, type Filters, type Posting, type Status } from '@/lib/types'

const FILTER_KEY = 'jf-filters'
const DEFAULT_FILTERS: Filters = { fit: ['strong', 'maybe'], roles: [], employer: 'all', source: 'all', remote: 'all', view: 'unmarked', q: '', sort: 'score', days: 'any' }
const loadFilters = (): Filters => {
  try { return { ...DEFAULT_FILTERS, ...JSON.parse(localStorage.getItem(FILTER_KEY) ?? '{}') } } catch { return DEFAULT_FILTERS }
}

type Progress = { type: string; source?: string; title?: string; fit?: string; score?: number; added?: number; done?: number }

export default function App({ me }: { me: Me }) {
  const qc = useQueryClient()
  const isDesktop = useIsDesktop()
  const { theme, toggle } = useTheme()
  const [filters, setFilters] = useState<Filters>(loadFilters)
  const [selected, setSelected] = useState<string | null>(() => sessionStorage.getItem('jf-selected'))
  useEffect(() => { if (selected) sessionStorage.setItem('jf-selected', selected) }, [selected])
  const [sheetOpen, setSheetOpen] = useState(false)
  const [resumeOpen, setResumeOpen] = useState(false)
  const [applyFor, setApplyFor] = useState<string | null>(null)  // q: the Applied dialog for this posting
  const [added, setAdded] = useState<string | null>(null)  // desktop: a posting just added by hand, in a side sheet
  const [last, setLast] = useState<Progress | null>(null)
  useEffect(() => localStorage.setItem(FILTER_KEY, JSON.stringify(filters)), [filters])

  const status = useQuery({ queryKey: ['status'], queryFn: () => api<Status>('/api/status', undefined, { quiet: true }),
    refetchInterval: 15000, staleTime: 5000 })
  const facets = useQuery({ queryKey: ['facets'], queryFn: () => api<Facets>('/api/facets') })
  const list = useQuery({ queryKey: ['postings', filters], queryFn: () => api<Posting[]>(postingsQuery(filters)),
    placeholderData: keepPreviousData })
  const items = useMemo(() => list.data ?? [], [list.data])

  const refresh = () => ['postings', 'status', 'facets'].forEach(k => void qc.invalidateQueries({ queryKey: [k] }))
  const fetchJob = useJob<Progress>('fetch', setLast, s => { refresh(); if (s.status === 'done') toast('Fetch finished', 'success') })
  const rankJob = useJob<Progress>('rank', p => { setLast(p); if (p.type === 'result' && (p.done ?? 0) % 10 === 0) refresh() },
    s => { refresh(); if (s.status === 'done') toast('Ranking finished', 'success') })

  // On desktop something is always selected: the top item when the chosen one leaves the list.
  const active = items.some(p => p.id === selected) ? selected : isDesktop ? items[0]?.id ?? null : selected

  function move(by: number) {
    if (!items.length) return
    const i = items.findIndex(p => p.id === active)
    setSelected(items[Math.max(0, Math.min(items.length - 1, (i < 0 ? 0 : i + by)))].id)
  }
  function afterMark(advance: boolean) {
    if (!advance) return
    const i = items.findIndex(p => p.id === active)
    const next = items[i + 1] ?? items[i - 1]
    if (next) setSelected(next.id)
    else setSheetOpen(false)
  }
  async function quickMark(id: string, label: Posting['label']) {
    setSelected(id)
    await mark(qc, id, label, null)
    toast(`Marked ${LABELS.find(l => l.value === label)?.text.toLowerCase()}`, 'success')
  }

  useEffect(() => {
    if (!isDesktop) return
    function onKey(e: KeyboardEvent) {
      const t = e.target as HTMLElement
      if (t.closest('input, textarea, [role="combobox"], [role="listbox"], [role="dialog"]') || e.metaKey || e.ctrlKey
          || e.altKey || applyFor) return
      if (e.key === 'k') move(1)
      else if (e.key === 'j') move(-1)
      else if (e.key === 'n') { e.preventDefault(); document.getElementById(NOTE_ID)?.focus() }
      else if (e.key === 'o' && active) window.open(items.find(p => p.id === active)?.url, '_blank', 'noreferrer')
      else {
        const l = LABELS.find(x => x.key === e.key)
        if (l?.value === 'applied' && active) setApplyFor(active)
        else if (l && active) {
          const id = active
          afterMark(true)
          void mark(qc, id, l.value, null).then(() => toast(`Marked ${l.text.toLowerCase()}`, 'success'))
        }
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  })

  const s = status.data
  const fetchBusy = fetchJob.running || !!s?.fetch.running
  const rankBusy = rankJob.running || !!s?.classify.running
  const progressText = last?.type === 'result' ? `${last.fit} ${last.score} · ${last.title}`
    : last?.source ? `${SOURCE_SHORT[last.source] ?? last.source}${last.added != null ? ` · ${last.added} new` : ''}` : ''

  return (
    <div className="mx-auto flex min-h-full w-full min-w-0 max-w-7xl flex-col gap-4 px-4 pb-6 pt-4 sm:px-6">
      {/* Phones: Jobs + theme/profile on the first row, the three actions sharing the second. */}
      <header className="flex flex-wrap items-center gap-3">
        <h1 className="sr-only">Jobs</h1>
        <TopNav />
        <div className="order-last grid w-full grid-cols-3 gap-2 sm:order-none sm:ml-auto sm:flex sm:w-auto">
          <BusyButton busy={fetchBusy} cli={s?.fetch.where === 'cli'} what="A fetch"
            onClick={() => fetchJob.start('/api/fetch', {}).catch(() => {})}>
            <DownloadCloudIcon />Fetch
          </BusyButton>
          <BusyButton busy={rankBusy} cli={s?.classify.where === 'cli'} what="Ranking" disabled={!s?.pending}
            onClick={() => rankJob.start('/api/rank', {}).catch(() => {})}>
            <SparklesIcon />Rank{s?.pending ? <span className="tabular"> {s.pending}</span> : null}
          </BusyButton>
          <Button variant="outline" size="lg" onClick={() => setResumeOpen(true)}><FileUserIcon />Resume</Button>
        </div>
        <div className="ml-auto flex items-center gap-1 sm:ml-0">
          <Button variant="ghost" size="icon-lg" onClick={toggle} aria-label={theme === 'dark' ? 'Light theme' : 'Dark theme'}>
            {theme === 'dark' ? <SunIcon /> : <MoonIcon />}
          </Button>
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button variant="ghost" size="icon-lg" aria-label={`Signed in as ${me.name}`}><UserRoundIcon /></Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end">
              <DropdownMenuLabel>{me.name}</DropdownMenuLabel>
              <DropdownMenuSeparator />
              <DropdownMenuItem onSelect={() => navigate('/settings')}><SettingsIcon />Settings</DropdownMenuItem>
              <DropdownMenuItem onSelect={() => void logout(qc)}><LogOutIcon />Switch profile</DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
      </header>

      <div className="flex min-h-5 flex-col gap-1">
        {fetchJob.running && <JobProgress job={fetchJob} label={<>Fetching {progressText}</>} onStop={() => void fetchJob.cancel()} />}
        {rankJob.running && <JobProgress job={rankJob} label={<>Ranking {progressText}</>} onStop={() => void rankJob.cancel()} />}
        <StatusBar s={s} />
      </div>

      <FilterBar f={filters} onChange={setFilters} defaults={DEFAULT_FILTERS} facets={facets.data} />

      {/* minmax(0, …) keeps truncated text from widening the column past a phone screen. */}
      <div className="grid min-h-0 flex-1 grid-cols-[minmax(0,1fr)] items-start gap-4 lg:grid-cols-[minmax(0,380px)_minmax(0,1fr)]">
        <Pane title={<span className="tabular">{items.length} postings</span>} bodyClassName="p-0"
          actions={<AddPosting onOpen={id => { if (isDesktop) setAdded(id); else { setSelected(id); setSheetOpen(true) } }} />}
          className="lg:sticky lg:top-4 lg:max-h-[calc(100vh-2rem)]" >
          <div className="lg:max-h-[calc(100vh-6rem)] lg:overflow-auto">
            {list.error ? <EmptyHint icon={TriangleAlertIcon} title="Couldn’t load postings" description={String(list.error)} />
              : !list.data ? <div className="flex flex-col gap-2 p-4">{[0, 1, 2, 3].map(i => <Skeleton key={i} className="h-12" />)}</div>
                : items.length ? <Queue items={items} selected={active} onMark={(id, l) => void quickMark(id, l)}
                    onSelect={id => { setSelected(id); setSheetOpen(true) }} />
                  : <EmptyHint icon={InboxIcon} title="Nothing here" className="py-10"
                      description={filters.view === 'unmarked' ? 'All caught up for these filters.' : 'Try other filters.'} />}
          </div>
          {!isDesktop && items.length > 0 && (
            <p className="hidden border-t px-4 py-2 text-xs text-muted-foreground pointer-coarse:block">Swipe a row right for interested, left for not interested.</p>
          )}
        </Pane>

        {isDesktop && (
          <Pane className="min-h-[60vh]" bodyClassName="p-5">
            {active ? <Detail key={active} id={active} onMarked={afterMark} sticky={false} />
              : <EmptyHint icon={InboxIcon} title="Pick a posting" />}
          </Pane>
        )}
      </div>

      {/* The master resume; per-posting tailored copies live in each posting's drafts. */}
      {isDesktop ? (
        <Sheet open={resumeOpen} onOpenChange={setResumeOpen}>
          <SheetContent side="right" className="flex flex-col gap-0 p-5 pt-10 data-[side=right]:w-[min(1400px,96vw)] data-[side=right]:sm:max-w-none">
            <SheetHeader className="p-0 pb-2"><SheetTitle>Your resume</SheetTitle></SheetHeader>
            {resumeOpen && <ResumeEditor className="flex-1" />}
          </SheetContent>
        </Sheet>
      ) : (
        <PhoneSheet open={resumeOpen} onOpenChange={setResumeOpen} title="Your resume" bodyClassName="pt-0">
          {resumeOpen && <ResumeEditor />}
        </PhoneSheet>
      )}

      {isDesktop && (
        <Sheet open={!!added} onOpenChange={o => { if (!o) setAdded(null) }}>
          <SheetContent side="right" className="overflow-auto p-5 pt-10 data-[side=right]:w-[min(760px,96vw)] data-[side=right]:sm:max-w-none">
            <SheetHeader className="sr-only"><SheetTitle>Added posting</SheetTitle></SheetHeader>
            {added && <Detail key={added} id={added} onMarked={() => {}} sticky={false} />}
          </SheetContent>
        </Sheet>
      )}

      {applyFor && <AppliedDialog id={applyFor} open onOpenChange={o => { if (!o) setApplyFor(null) }}
        onDone={() => { if (applyFor === active) afterMark(true) }} />}

      {!isDesktop && (
        <PhoneSheet open={sheetOpen && !!selected} onOpenChange={setSheetOpen} title="Posting" bodyClassName="pb-0">
          {selected && <Detail key={selected} id={selected} onMarked={afterMark} sticky />}
        </PhoneSheet>
      )}
    </div>
  )
}

function BusyButton({ busy, cli, what, disabled, onClick, children }: {
  busy: boolean; cli: boolean; what: string; disabled?: boolean; onClick: () => void; children: React.ReactNode
}) {
  const button = <Button variant="outline" size="lg" disabled={busy || disabled} onClick={onClick}>{children}</Button>
  if (!busy) return button
  return (
    <Tooltip>
      <TooltipTrigger asChild><span tabIndex={0} className="grid">{button}</span></TooltipTrigger>
      <TooltipContent>{what} is already running{cli ? ' from the command line' : ''}.</TooltipContent>
    </Tooltip>
  )
}

// Phones: the whole screen (dynamic viewport height, so no gap under the browser bars), a title
// bar with Close that stays put, and the body scrolling beneath it.
function PhoneSheet({ open, onOpenChange, title, bodyClassName, children }: {
  open: boolean; onOpenChange: (open: boolean) => void; title: string; bodyClassName?: string; children: React.ReactNode
}) {
  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent side="bottom" showCloseButton={false} aria-describedby={undefined}
        className="gap-0 pl-[env(safe-area-inset-left)] pr-[env(safe-area-inset-right)] data-[side=bottom]:h-dvh data-[side=bottom]:border-t-0">
        <div className="flex shrink-0 items-center gap-2 border-b pb-1 pl-5 pr-2 pt-[max(env(safe-area-inset-top),0.25rem)]">
          <SheetTitle className="min-w-0 flex-1 truncate text-sm text-muted-foreground">{title}</SheetTitle>
          <SheetClose asChild>
            <Button variant="ghost" size="icon-lg" className="size-11" aria-label="Close"><XIcon className="size-5" /></Button>
          </SheetClose>
        </div>
        <div className={cn('min-h-0 flex-1 overflow-y-auto overscroll-contain px-5 pt-5 pb-[max(env(safe-area-inset-bottom),1.25rem)]', bodyClassName)}>
          {children}
        </div>
      </SheetContent>
    </Sheet>
  )
}
