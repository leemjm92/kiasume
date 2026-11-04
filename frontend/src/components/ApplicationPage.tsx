// One posting's application (/apply/<id>): draft, then review the proposed resume changes on the
// rendered resume itself (red = removed, green = added), accept or reject them one by one or all
// at once, comment on any line or highlighted text and send comments back to the Claude session that
// wrote the draft. The cover letter works the same way: highlight text in it to comment.
// The manual editor sits beside the review, open by default. Discard draft moves the work to a backup
// folder: either just the resume copy (with its changes and the Claude session) or everything.
// Applied (with or without a draft) records the application and keeps a PDF of what was sent.
import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  ArchiveIcon, ArrowLeftIcon, CheckIcon, SendHorizontalIcon, ChevronDownIcon, DownloadIcon, ExternalLinkIcon, MessageSquarePlusIcon,
  RefreshCwIcon, SendIcon, Trash2Icon, TriangleAlertIcon, XIcon,
} from 'lucide-react'
import { useCallback, useEffect, useRef, useState } from 'react'
import { ExtraInfo, FileEditor, SentFiles } from '@/components/ApplicationPanel'
import { AppliedDialog } from '@/components/AppliedDialog'
import { EmptyHint, JobProgress } from '@/components/kit'
import { PageFrame } from '@/components/PageFrame'
import { ResumeEditor } from '@/components/ResumeEditor'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible'
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, DialogTrigger,
} from '@/components/ui/dialog'
import { Skeleton } from '@/components/ui/skeleton'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { Textarea } from '@/components/ui/textarea'
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group'
import { usePersistedOpen } from '@/hooks/use-persisted-open'
import { useIsDesktop } from '@/hooks/use-media-query'
import { api } from '@/lib/api'
import type { Me } from '@/lib/auth'
import { useJob } from '@/lib/jobs'
import { navigate } from '@/lib/nav'
import { toast } from '@/lib/toast'
import { cn } from '@/lib/utils'
import type { PostingDetail, ResumeChange, Review, StyleNote } from '@/lib/types'

type Page = 'a4' | 'free'
type Pick = { ref: string; quote: string; change: string | null; x: number; y: number; w: number }
const enc = encodeURIComponent
const LETTER_REF = 'cover-letter'  // a comment's ref when it is on the cover letter (applications.LETTER_REF)
const refText = (ref: string) => (ref === LETTER_REF ? 'Cover letter' : ref)

export function ApplicationPage({ id, me }: { id: string; me: Me }) {
  const qc = useQueryClient()
  const posting = useQuery({ queryKey: ['posting', id], queryFn: () => api<PostingDetail>(`/api/posting?id=${enc(id)}`) })
  const review = useQuery({ queryKey: ['review', id], queryFn: () => api<Review>(`/api/application/review?id=${enc(id)}`) })
  const files = useQuery({ queryKey: ['application', id], enabled: !!posting.data?.application.length,
    queryFn: () => api<Record<string, string>>(`/api/application?id=${enc(id)}`) })
  const [rev, setRev] = useState(0)
  const [applying, setApplying] = useState(false)

  const refresh = useCallback(() => {
    setRev(n => n + 1)
    for (const k of ['review', 'posting', 'application', 'resume']) void qc.invalidateQueries({ queryKey: [k, id] })
  }, [qc, id])
  const [queued, setQueued] = useState(false)
  const draft = useJob<{ type: string }>(`draft:${id}`, item => setQueued(item.type === 'queued'), snap => {
    refresh()
    if (snap.status === 'done') toast('Draft ready: review the resume changes and the cover letter', 'success')
  })
  // A draft started by marking the posting interested (maybe on another device): follow it here too.
  const running = posting.data?.draft_job
  const { attach } = draft
  useEffect(() => { if (running && draft.id !== running) attach(running) }, [running, draft.id, attach])
  const revise = useJob<{ type: string; reply?: string }>(`revise:${id}`, item => {
    if (item.type === 'revised' && item.reply) toast(item.reply, 'success')
  }, refresh)

  if (posting.error) return <Shell me={me}><EmptyHint icon={TriangleAlertIcon} title="Couldn’t load this posting" description={String(posting.error)} /></Shell>
  if (!posting.data || !review.data) return <Shell me={me}><Skeleton className="h-10 w-1/2" /><Skeleton className="h-[70vh]" /></Shell>
  const d = posting.data, r = review.data
  const drafted = d.application.length > 0
  const busy = draft.running || revise.running

  return (
    <Shell me={me}>
      {/* The title wants ~24rem: on narrow screens it takes its own row and the actions go below it. */}
      <header className="flex flex-wrap items-start gap-3">
        <Button variant="ghost" size="sm" onClick={() => navigate('/')}><ArrowLeftIcon />Jobs</Button>
        <div className="flex min-w-0 flex-1 basis-96 flex-col gap-0.5">
          <h2 className="text-lg font-medium leading-snug">{d.title}</h2>
          <p className="text-sm text-muted-foreground">
            {[d.company, d.location].filter(Boolean).join(' · ')}
            {d.url && <>{' · '}<a href={d.url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-sure hover:underline">
              Open posting<ExternalLinkIcon className="size-3.5" /></a></>}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button variant={drafted ? 'outline' : 'default'} disabled={busy || !d.can_draft}
            title={d.can_draft ? undefined : 'Mark the posting applied or interested first'}
            onClick={() => {
              if (drafted && r.changes.length && !confirm('Redraft? The pending changes are replaced by a new draft (your accepted changes and edits stay).')) return
              draft.start('/api/draft', { id }).catch(() => {})
            }}>
            {drafted ? <><RefreshCwIcon />Redraft</> : 'Draft resume changes + cover letter'}
          </Button>
          {(drafted || r.tailored || r.session) && <DiscardDraft id={id} r={r} busy={busy} onDone={refresh} />}
          <Button variant="outline" disabled={busy} onClick={() => setApplying(true)}>
            <SendHorizontalIcon />{d.events.some(e => e.stage === 'applied') ? 'Update applied' : 'Applied…'}
          </Button>
        </div>
      </header>
      <JobProgress job={draft} label={queued ? 'Waiting for another draft to finish' : 'Drafting with Opus (1-3 min)'} />
      <AppliedDialog id={id} open={applying} onOpenChange={setApplying} />
      {d.sent.length > 0 && (
        <section className="flex flex-col gap-1.5 rounded-xl border px-3 py-2">
          <h2 className="text-sm font-medium">What you sent</h2>
          <SentFiles id={id} sent={d.sent} />
        </section>
      )}

      <AdditionalInfo d={d} />

      <Tabs defaultValue="resume" className="gap-4">
        <TabsList>
          <TabsTrigger value="resume">Resume{r.changes.length > 0 && <Badge variant="secondary" className="ml-1">{r.changes.length}</Badge>}</TabsTrigger>
          <TabsTrigger value="cover-letter.md" disabled={!drafted}>Cover letter</TabsTrigger>
          <TabsTrigger value="notes.md" disabled={!drafted}>Notes & checks</TabsTrigger>
        </TabsList>
        <TabsContent value="resume">
          <ResumeReview id={id} company={d.company} hasLetter={d.has_letter} r={r} rev={rev} refresh={refresh} revise={revise} busy={busy} />
        </TabsContent>
        <TabsContent value="cover-letter.md">
          {files.data?.['cover-letter.md'] != null
            ? <LetterReview id={id} text={files.data['cover-letter.md']} r={r} refresh={refresh} revise={revise} busy={busy} />
            : <Skeleton className="h-64" />}
        </TabsContent>
        <TabsContent value="notes.md">
          {files.data?.['notes.md'] != null
            ? <FileEditor key={files.data['notes.md']} id={id} name="notes.md" text={files.data['notes.md']} />
            : <Skeleton className="h-64" />}
        </TabsContent>
      </Tabs>
    </Shell>
  )
}

function Shell({ me, children }: { me: Me; children: React.ReactNode }) {
  return <PageFrame me={me} title="Application">{children}</PageFrame>
}

type Mode = 'resume' | 'all'

function DiscardDraft({ id, r, busy, onDone }: { id: string; r: Review; busy: boolean; onDone: () => void }) {
  const [open, setOpen] = useState(false)
  const [working, setWorking] = useState<Mode | null>(null)
  const hasResume = r.tailored || r.session || r.changes.length > 0
  async function discard(mode: Mode) {
    setWorking(mode)
    try {
      const res = await api<{ backup: string }>('/api/application/discard', { id, mode })
      toast(`${mode === 'all' ? 'Draft discarded' : 'Resume reset to your master'}; moved to ${res.backup}`, 'success')
      setOpen(false)
      onDone()
    } catch { /* api() already toasted */ } finally { setWorking(null) }
  }
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button variant="ghost" disabled={busy} title="Start over from your master resume"><ArchiveIcon />Discard draft</Button>
      </DialogTrigger>
      <DialogContent className="max-h-[calc(100dvh-2rem)] overflow-y-auto sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Discard draft?</DialogTitle>
          <DialogDescription>
            Nothing is deleted: files move to <code>applications-discarded/</code> in your data folder, so you can get them back.
          </DialogDescription>
        </DialogHeader>
        <ul className="flex list-disc flex-col gap-1.5 pl-4 text-xs text-muted-foreground">
          <li><span className="font-medium text-foreground">Reset resume only</span>: this posting’s resume copy, its
            pending changes and the Claude conversation go; the next draft or revision starts a new session from your
            master resume. Cover letter, notes, comments and additional information stay.</li>
          <li><span className="font-medium text-foreground">Discard whole draft</span>: everything for this posting,
            additional information included; the posting shows as not drafted.</li>
        </ul>
        <DialogFooter>
          <Button variant="outline" disabled={!hasResume || !!working} onClick={() => void discard('resume')}>
            {working === 'resume' ? 'Resetting…' : 'Reset resume only'}
          </Button>
          <Button variant="destructive" disabled={!!working} onClick={() => void discard('all')}>
            {working === 'all' ? 'Discarding…' : 'Discard whole draft'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

function AdditionalInfo({ d }: { d: PostingDetail }) {
  const [open, setOpen] = usePersistedOpen('jf-extra-open', true)
  return (
    <Collapsible open={open} onOpenChange={setOpen} className="rounded-xl border px-3 py-2">
      <CollapsibleTrigger className="group flex w-full items-center gap-1 text-left text-sm font-medium">
        <ChevronDownIcon className="size-4 transition-transform group-data-[state=open]:rotate-180" />Additional information
        {!open && d.additional_info && <span className="truncate pl-2 text-xs font-normal text-muted-foreground">{d.additional_info}</span>}
      </CollapsibleTrigger>
      <CollapsibleContent className="pt-2"><ExtraInfo key={d.additional_info} id={d.id} text={d.additional_info} /></CollapsibleContent>
    </Collapsible>
  )
}

type JobLike = ReturnType<typeof useJob<{ type: string; reply?: string }>>

function ResumeReview({ id, company, hasLetter, r, rev, refresh, revise, busy }: {
  id: string; company: string | null; hasLetter: boolean; r: Review; rev: number; refresh: () => void; revise: JobLike; busy: boolean
}) {
  const isDesktop = useIsDesktop()
  const [page, setPage] = useState<Page>(() => (localStorage.getItem('jf-resume-page') as Page | null) ?? 'a4')
  const [pick, setPick] = useState<Pick | null>(null)
  const [focus, setFocus] = useState<string | null>(null)
  const [editorDirty, setEditorDirty] = useState(false)

  async function decide(changeId: string | null, action: 'accept' | 'reject') {
    if (action === 'accept' && editorDirty) { toast('Save or undo your manual edits first'); return }
    const res = await api<{ done: number; skipped: number }>('/api/application/change', { id, change_id: changeId, action })
    if (res.skipped) toast(`${res.skipped} change${res.skipped === 1 ? '' : 's'} no longer apply; reject them or ask Claude`)
    setPick(null)
    refresh()
  }

  const pdfHref = `/api/resume/pdf?${r.tailored ? `id=${enc(id)}&` : ''}page=${page}`
  const viewer = (
    <div className="flex min-h-0 flex-col gap-2">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-xs text-muted-foreground">
          {r.changes.length ? 'Click a change to accept or reject it; click a line or highlight text to comment.'
            : 'Click a line or highlight text to comment on it.'}
        </span>
        <ToggleGroup type="single" variant="outline" size="sm" value={page} className="ml-auto"
          onValueChange={p => { if (p === 'a4' || p === 'free') { localStorage.setItem('jf-resume-page', p); setPage(p) } }}>
          <ToggleGroupItem value="a4">A4</ToggleGroupItem>
          <ToggleGroupItem value="free">Free-form</ToggleGroupItem>
        </ToggleGroup>
        <Button size="sm" variant="outline" asChild title="Your resume for this posting, without pending changes">
          <a href={pdfHref}><DownloadIcon />PDF</a>
        </Button>
        {hasLetter && (
          <Button size="sm" variant="outline" asChild title="The cover letter (A4), then this resume as shown, in one PDF">
            <a href={`/api/application/pdf?id=${enc(id)}&page=${page}`}><DownloadIcon />Letter + resume</a>
          </Button>
        )}
      </div>
      <Viewer src={`/api/application/review/html?id=${enc(id)}&page=${page}&rev=${rev}`} pick={pick} setPick={setPick}
        focus={focus} className={isDesktop ? 'h-[calc(100vh-13rem)]' : 'h-[75vh]'}
        popover={pick && <PickPopover id={id} pick={pick} change={r.changes.find(c => c.id === pick.change)}
          onDecide={decide} onClose={() => setPick(null)} onCommented={refresh} />} />
      <p className="text-xs text-muted-foreground">
        {company ? `PDF: your resume for ${company}` : 'PDF'} with accepted changes only; pending ones aren’t in it yet.
      </p>
    </div>
  )

  const side = (
    <div className="flex min-w-0 flex-col gap-3">
      <ChangeList changes={r.changes} onDecide={decide} onFocus={setFocus} />
      <AskClaude id={id} r={r} revise={revise} busy={busy} />
      <ManualEditor id={id} tailored={r.tailored} onSaved={refresh} onDirty={setEditorDirty} />
    </div>
  )

  if (!isDesktop) return <div className="flex flex-col gap-4">{viewer}{side}</div>
  return (
    <div className="grid grid-cols-[minmax(0,1fr)_minmax(380px,480px)] items-start gap-4">
      <div className="sticky top-4">{viewer}</div>
      {side}
    </div>
  )
}

// The review HTML at A4 width, scaled to the column. Clicks inside come back as `jf-pick` messages.
function Viewer({ src, pick, setPick, focus, popover, className }: {
  src: string; pick: Pick | null; setPick: (p: Pick | null) => void; focus: string | null
  popover: React.ReactNode; className?: string
}) {
  const box = useRef<HTMLDivElement>(null)
  const frame = useRef<HTMLIFrameElement>(null)
  const [scale, setScale] = useState(0.7)
  const [height, setHeight] = useState(1123)

  useEffect(() => {
    const el = box.current
    if (!el) return
    const ro = new ResizeObserver(() => setScale(Math.min(1.15, (el.clientWidth - 2) / 794)))
    ro.observe(el)
    return () => ro.disconnect()
  }, [])

  useEffect(() => {
    function onMessage(e: MessageEvent) {
      if (e.origin !== location.origin || e.source !== frame.current?.contentWindow || e.data?.type !== 'jf-pick') return
      setPick(e.data.ref == null ? null : e.data as Pick)
    }
    window.addEventListener('message', onMessage)
    return () => window.removeEventListener('message', onMessage)
  }, [setPick])

  // Scroll a change from the list into view and outline it.
  useEffect(() => {
    const doc = frame.current?.contentDocument
    const el = focus && doc?.querySelector(`[data-change="${CSS.escape(focus)}"]`)
    if (!el || !box.current) return
    doc!.querySelectorAll('.picked').forEach(x => x.classList.remove('picked'))
    el.classList.add('picked')
    box.current.scrollTo({ top: el.getBoundingClientRect().top * scale - 80, behavior: 'smooth' })
  }, [focus, scale])

  const left = pick ? Math.max(4, Math.min(pick.x * scale, 794 * scale - 324)) : 0
  return (
    <div ref={box} className={cn('relative min-h-0 overflow-auto rounded-lg border bg-muted/40', className)}>
      <div className="relative" style={{ width: 794 * scale, height: height * scale }}>
        <iframe ref={frame} title="Resume with proposed changes" src={src} className="origin-top-left border-0 bg-white"
          style={{ width: 794, height, transform: `scale(${scale})` }}
          onLoad={e => { setHeight(e.currentTarget.contentDocument?.documentElement.scrollHeight ?? 1123); setPick(null) }} />
        {pick && <div className="absolute z-10 w-80" style={{ left, top: pick.y * scale + 6 }}>{popover}</div>}
      </div>
    </div>
  )
}

function PickPopover({ id, pick, change, onDecide, onClose, onCommented }: {
  id: string; pick: Pick; change?: ResumeChange; onDecide: (id: string, a: 'accept' | 'reject') => Promise<void>
  onClose: () => void; onCommented: () => void
}) {
  const [text, setText] = useState('')
  async function add() {
    if (!text.trim()) return
    await api('/api/application/comment', { id, ref: pick.ref, quote: pick.quote, text })
    toast('Comment added; send it to Claude when you’re ready', 'success')
    onClose()
    onCommented()
  }
  return (
    <div className="flex flex-col gap-2 rounded-xl border bg-popover p-3 text-sm text-popover-foreground shadow-lg"
      onKeyDown={e => { if (e.key === 'Escape') onClose() }}>
      <div className="flex items-start gap-2">
        <p className="line-clamp-2 flex-1 text-xs text-muted-foreground">{pick.ref && <span className="font-medium">{refText(pick.ref)} · </span>}{pick.quote}</p>
        <Button size="icon-sm" variant="ghost" aria-label="Close" onClick={onClose}><XIcon /></Button>
      </div>
      {change && (
        <div className="flex flex-col gap-1.5 rounded-lg bg-muted/60 p-2">
          <p className="text-xs">{change.why}</p>
          <div className="flex gap-2">
            <Button size="sm" disabled={!change.applies} onClick={() => void onDecide(change.id, 'accept')}><CheckIcon />Accept</Button>
            <Button size="sm" variant="outline" onClick={() => void onDecide(change.id, 'reject')}><XIcon />Reject</Button>
          </div>
        </div>
      )}
      <Textarea autoFocus={!change} value={text} onChange={e => setText(e.target.value)} rows={2} placeholder="Comment for Claude…"
        onKeyDown={e => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) void add() }} className="text-base md:text-sm" />
      <div><Button size="sm" variant="outline" disabled={!text.trim()} onClick={() => void add()}><MessageSquarePlusIcon />Add comment</Button></div>
    </div>
  )
}

// The cover letter as a page: highlight any text to comment on it. Its comments join the resume's in
// Ask Claude, so one send revises both; commented text stays highlighted until then. Edit by hand below.
function LetterReview({ id, text, r, refresh, revise, busy }: {
  id: string; text: string; r: Review; refresh: () => void; revise: JobLike; busy: boolean
}) {
  const isDesktop = useIsDesktop()
  const page = useRef<HTMLDivElement>(null)
  const [pick, setPick] = useState<Pick | null>(null)
  const [editing, setEditing] = usePersistedOpen('jf-letter-editor-open', false)

  // From the highlighted text, if it is in the letter. Never closes: focusing the comment box clears it.
  const select = useCallback(() => {
    const el = page.current, sel = getSelection()
    const quote = sel && !sel.isCollapsed ? sel.toString().replace(/\s+/g, ' ').trim() : ''
    if (!el || !quote || !el.contains(sel!.anchorNode)) return
    const box = el.getBoundingClientRect(), at = sel!.getRangeAt(0).getBoundingClientRect()
    const x = Math.max(4, Math.min(at.left - box.left, el.clientWidth - 324))  // the popover stays on the page
    setPick({ ref: LETTER_REF, quote, change: null, x, y: at.bottom - box.top, w: at.width })
  }, [])
  // Touch screens adjust a selection with handles, without a pointerup on the page.
  useEffect(() => {
    let t: ReturnType<typeof setTimeout>
    const onChange = () => { clearTimeout(t); t = setTimeout(select, 400) }
    document.addEventListener('selectionchange', onChange)
    return () => { clearTimeout(t); document.removeEventListener('selectionchange', onChange) }
  }, [select])

  const quotes = r.comments.filter(c => c.ref === LETTER_REF).map(c => c.quote)
  const letter = (
    <div className="flex min-w-0 flex-col gap-2">
      <span className="text-xs text-muted-foreground">Highlight any text to comment on it for Claude.</span>
      <div className="relative">
        <div ref={page} onPointerUp={() => setTimeout(() => {
            if (getSelection()?.isCollapsed) setPick(null)
            else select()
          })}
          className="whitespace-pre-wrap rounded-lg border bg-card p-6 text-sm leading-relaxed selection:bg-sure/25 sm:p-8">
          {highlight(text.trim(), quotes)}
        </div>
        {pick && (
          <div className="absolute z-10 w-80" style={{ left: pick.x, top: pick.y + 6 }}>
            <PickPopover id={id} pick={pick} onDecide={async () => {}} onClose={() => setPick(null)}
              onCommented={() => { getSelection()?.removeAllRanges(); refresh() }} />
          </div>
        )}
      </div>
    </div>
  )
  const side = (
    <div className="flex min-w-0 flex-col gap-3">
      <AskClaude id={id} r={r} revise={revise} busy={busy} />
      <Collapsible open={editing} onOpenChange={setEditing} className="rounded-xl border p-3">
        <CollapsibleTrigger className="group flex w-full items-center gap-1 text-left text-sm font-medium">
          <ChevronDownIcon className="size-4 transition-transform group-data-[state=open]:rotate-180" />Edit by hand
        </CollapsibleTrigger>
        <CollapsibleContent className="pt-2"><FileEditor key={text} id={id} name="cover-letter.md" text={text} /></CollapsibleContent>
      </Collapsible>
    </div>
  )

  if (!isDesktop) return <div className="flex flex-col gap-4">{letter}{side}</div>
  return <div className="grid grid-cols-[minmax(0,1fr)_minmax(380px,480px)] items-start gap-4">{letter}{side}</div>
}

// The letter with each commented quote marked (its first match; whitespace may differ).
function highlight(text: string, quotes: string[]): React.ReactNode[] {
  const spans: [number, number][] = []
  for (const q of quotes) {
    const words = q.split(' ').filter(Boolean).map(w => w.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'))
    const m = words.length ? new RegExp(words.join('\\s+')).exec(text) : null
    if (m) spans.push([m.index, m.index + m[0].length])
  }
  spans.sort((a, b) => a[0] - b[0])
  const out: React.ReactNode[] = []
  let at = 0
  for (const [from, to] of spans) {
    if (from < at) continue  // overlaps the one before
    out.push(text.slice(at, from), <mark key={from} className="rounded-sm bg-yellow-500/20 text-inherit">{text.slice(from, to)}</mark>)
    at = to
  }
  out.push(text.slice(at))
  return out
}

function ChangeList({ changes, onDecide, onFocus }: {
  changes: ResumeChange[]; onDecide: (id: string | null, a: 'accept' | 'reject') => Promise<void>; onFocus: (id: string) => void
}) {
  return (
    <section className="flex flex-col gap-2 rounded-xl border p-3">
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="text-sm font-medium">Proposed changes{changes.length > 0 && <span className="tabular text-muted-foreground"> · {changes.length}</span>}</h3>
        {changes.length > 0 && <div className="ml-auto flex gap-1.5">
          <Button size="sm" onClick={() => void onDecide(null, 'accept')}><CheckIcon />Accept all</Button>
          <Button size="sm" variant="outline" onClick={() => { if (confirm('Reject every pending change?')) void onDecide(null, 'reject') }}>Reject all</Button>
        </div>}
      </div>
      {!changes.length && <p className="text-xs text-muted-foreground">Nothing to review. Draft, or ask Claude for changes below.</p>}
      {changes.map(c => (
        <div key={c.id} role="button" tabIndex={0} onClick={() => onFocus(c.id)} onKeyDown={e => { if (e.key === 'Enter') onFocus(c.id) }}
          className="flex cursor-pointer flex-col gap-1 rounded-lg border p-2 text-sm hover:bg-muted/40">
          <div className="flex items-center gap-1.5">
            <span className="min-w-0 flex-1 truncate text-xs font-medium">{c.label}</span>
            {c.risk === 'stretch' && <Badge variant="outline" className="border-amber-500/50 text-amber-700 dark:text-amber-400">stretch</Badge>}
            <Button size="icon-sm" variant="ghost" aria-label="Accept" disabled={!c.applies}
              onClick={e => { e.stopPropagation(); void onDecide(c.id, 'accept') }}><CheckIcon /></Button>
            <Button size="icon-sm" variant="ghost" aria-label="Reject"
              onClick={e => { e.stopPropagation(); void onDecide(c.id, 'reject') }}><XIcon /></Button>
          </div>
          <ChangeText c={c} />
          {c.why && <p className="text-xs text-muted-foreground">{c.why}</p>}
          {!c.applies && <p className="text-xs text-fail">No longer applies: its line was edited or removed.</p>}
          {c.unbacked.length > 0 && (
            <p className="text-xs text-amber-700 dark:text-amber-400">Check {c.unbacked.join(', ')}: not in your resume, profile or the posting.</p>
          )}
        </div>
      ))}
    </section>
  )
}

const ACTION_TEXT: Record<string, string> = { hide: 'Hide', show: 'Show', order_sections: 'Reorder sections:' }

function ChangeText({ c }: { c: ResumeChange }) {
  if (c.action in ACTION_TEXT) return <p className="text-xs">{ACTION_TEXT[c.action]} {c.text}</p>
  return (
    <div className="flex flex-col gap-0.5 text-xs leading-relaxed">
      {c.action === 'set_field' && <span className="text-muted-foreground">{c.field}</span>}
      {c.original && c.action !== 'insert_after' && <span className="rounded bg-red-500/10 px-1 text-red-800 line-through dark:text-red-300">{c.original}</span>}
      {c.text && <span className="rounded bg-green-500/10 px-1 text-green-800 dark:text-green-300">{c.text}</span>}
    </div>
  )
}

function AskClaude({ id, r, revise, busy }: { id: string; r: Review; revise: JobLike; busy: boolean }) {
  const qc = useQueryClient()
  const [instruction, setInstruction] = useState('')
  const [history, setHistory] = usePersistedOpen('jf-history-open', false)
  const canSend = (r.comments.length > 0 || instruction.trim().length > 0) && !busy

  async function remove(commentId: string) {
    await api('/api/application/comment/delete', { id, comment_id: commentId })
    void qc.invalidateQueries({ queryKey: ['review', id] })
  }
  function send() {
    revise.start('/api/revise', { id, instruction }).then(() => setInstruction('')).catch(() => {})
  }
  const talk = r.turns.filter(t => t.role !== 'draft')

  return (
    <section className="flex flex-col gap-2 rounded-xl border p-3">
      <h3 className="text-sm font-medium">Ask Claude</h3>
      <p className="text-xs text-muted-foreground">
        {r.session ? 'Goes to the same Claude session that wrote the draft, so it keeps the context.'
          : 'Starts a Claude session with your resume, profile and the posting.'}
      </p>
      {r.comments.map(c => (
        <div key={c.id} className="flex items-start gap-2 rounded-lg bg-yellow-500/10 p-2 text-xs">
          <div className="min-w-0 flex-1">
            {c.quote && <p className="line-clamp-2 text-muted-foreground">{c.ref && `${refText(c.ref)} · `}“{c.quote}”</p>}
            <p>{c.text}</p>
          </div>
          <Button size="icon-sm" variant="ghost" aria-label="Delete comment" onClick={() => void remove(c.id)}><Trash2Icon /></Button>
        </div>
      ))}
      <Textarea value={instruction} onChange={e => setInstruction(e.target.value)} rows={2} className="text-base md:text-sm"
        placeholder="Anything else? e.g. “shorter summary”, “lead with the agent work”, “rewrite the letter’s opening”"
        onKeyDown={e => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey) && canSend) send() }} />
      <div className="flex items-center gap-2">
        <Button size="sm" disabled={!canSend} onClick={send}><SendIcon />Send to Claude</Button>
        {r.comments.length > 0 && <span className="text-xs text-muted-foreground">{r.comments.length} comment{r.comments.length === 1 ? '' : 's'}</span>}
      </div>
      <JobProgress job={revise} label="Claude is revising (1-3 min)" />
      {r.style_notes.length > 0 && (
        <div className="flex flex-col gap-2 rounded-lg border border-dashed p-2">
          <p className="text-xs"><span className="font-medium">Add to your writing style?</span>
            <span className="text-muted-foreground"> Claude noticed these in your comments. Added notes shape every future
              draft and revision.</span></p>
          {r.style_notes.map(n => <StyleSuggestion key={n.id} id={id} n={n} />)}
        </div>
      )}
      {talk.length > 0 && (
        <Collapsible open={history} onOpenChange={setHistory}>
          <CollapsibleTrigger className="group flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground">
            <ChevronDownIcon className="size-3.5 transition-transform group-data-[state=open]:rotate-180" />Conversation · {talk.length}
          </CollapsibleTrigger>
          <CollapsibleContent className="flex flex-col gap-1.5 pt-2 text-xs">
            {talk.map((t, i) => t.role === 'you'
              ? <p key={i} className="rounded-lg bg-muted/60 p-2"><span className="font-medium">You: </span>
                  {[...(t.comments ?? []).map(c => `“${c.quote.slice(0, 60)}”: ${c.text}`), t.instruction].filter(Boolean).join(' · ')}</p>
              : <p key={i} className="p-2"><span className="font-medium">Claude: </span>{t.reply}
                  {t.cover_letter && <span className="text-muted-foreground"> (cover letter updated)</span>}
                  {t.style_notes ? <span className="text-muted-foreground"> ({t.style_notes} writing-style suggestion{t.style_notes === 1 ? '' : 's'})</span> : null}
                  {t.unbacked?.length ? <span className="text-amber-700 dark:text-amber-400"> Check {t.unbacked.join(', ')} in the letter.</span> : null}</p>)}
          </CollapsibleContent>
        </Collapsible>
      )}
    </section>
  )
}

const SCOPE_TEXT: Record<StyleNote['scope'], string> = {
  both: 'Resume and cover letter', resume: 'Resume only', cover_letter: 'Cover letter only',
}

// One suggested note: edit the wording, then add it to writing-style.md or dismiss it.
function StyleSuggestion({ id, n }: { id: string; n: StyleNote }) {
  const qc = useQueryClient()
  const [note, setNote] = useState(n.note)
  async function act(action: 'accept' | 'dismiss') {
    await api('/api/application/style-note', { id, note_id: n.id, action, note })
    if (action === 'accept') toast('Added to your writing style', 'success')
    void qc.invalidateQueries({ queryKey: ['review', id] })
  }
  return (
    <div className="flex flex-col gap-1.5 rounded-md bg-muted/50 p-2">
      <span className="text-[0.7rem] text-muted-foreground">{SCOPE_TEXT[n.scope]}</span>
      <Textarea value={note} onChange={e => setNote(e.target.value)} rows={2} className="min-h-0 bg-background text-base md:text-xs" />
      <div className="flex gap-1.5">
        <Button size="sm" variant="outline" disabled={!note.trim()} onClick={() => void act('accept')}><CheckIcon />Add to writing style</Button>
        <Button size="sm" variant="ghost" onClick={() => void act('dismiss')}><XIcon />Dismiss</Button>
      </div>
    </div>
  )
}

function ManualEditor({ id, tailored, onSaved, onDirty }: {
  id: string; tailored: boolean; onSaved: () => void; onDirty: (d: boolean) => void
}) {
  const qc = useQueryClient()
  const [open, setOpen] = usePersistedOpen('jf-manual-editor-open', true)
  async function start() {
    await api('/api/resume/tailor', { id })
    void qc.invalidateQueries({ queryKey: ['review', id] })
    void qc.invalidateQueries({ queryKey: ['posting', id] })
  }
  return (
    <Collapsible open={open} onOpenChange={setOpen} className="rounded-xl border p-3">
      <CollapsibleTrigger className="group flex w-full flex-wrap items-center gap-1 text-left text-sm font-medium">
        <ChevronDownIcon className="size-4 transition-transform group-data-[state=open]:rotate-180" />Edit by hand
        <span className="pl-1 text-xs font-normal text-muted-foreground">this posting’s copy; your master resume is unchanged</span>
      </CollapsibleTrigger>
      <CollapsibleContent className="pt-2">
        {tailored ? <ResumeEditor id={id} preview={false} onSaved={onSaved} onDirty={onDirty} />
          : <div className="flex flex-col items-start gap-2 text-xs text-muted-foreground">
              <p>This posting uses your master resume until you accept a change or start a copy.</p>
              <Button size="sm" variant="outline" onClick={() => void start()}>Start a copy for this posting</Button>
            </div>}
      </CollapsibleContent>
    </Collapsible>
  )
}
