// One posting's application (/apply/<id>): draft, then review the proposed resume changes on the
// rendered resume itself (red = removed, green = added), accept or reject them one by one or all
// at once, comment on any line or highlighted text and send comments back to the Claude session that
// wrote the draft. The cover letter is reviewed the same way, in the same viewer.
// The manual editor sits beside the review, open by default. Discard draft moves the work to a backup
// folder: either just the resume copy (with its changes and the Claude session) or everything.
// Applied (with or without a draft) records the application and keeps a PDF of what was sent.
import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  ArchiveIcon, ArrowLeftIcon, CheckIcon, SendHorizontalIcon, ChevronDownIcon, ExternalLinkIcon, MessageSquarePlusIcon,
  PlusIcon, RefreshCwIcon, SendIcon, Trash2Icon, TriangleAlertIcon, XIcon,
} from 'lucide-react'
import { useCallback, useEffect, useRef, useState } from 'react'
import { ExtraInfo, FileEditor, SentFiles } from '@/components/ApplicationPanel'
import { AppliedDialog } from '@/components/AppliedDialog'
import { EmptyHint, JobProgress } from '@/components/kit'
import { PageFrame } from '@/components/PageFrame'
import { PdfButton, ResumeEditor } from '@/components/ResumeEditor'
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
import { useAction, useEdits } from '@/hooks/use-edits'
import { usePersistedOpen } from '@/hooks/use-persisted-open'
import { useIsDesktop } from '@/hooks/use-media-query'
import { api } from '@/lib/api'
import type { Me } from '@/lib/auth'
import { useJob } from '@/lib/jobs'
import { navigate, useUnsaved } from '@/lib/nav'
import { toast } from '@/lib/toast'
import { cn } from '@/lib/utils'
import type { PostingDetail, ResumeChange, Review, StyleNote } from '@/lib/types'

type Page = 'a4' | 'free'
type Pick = { ref: string; quote: string; change: string | null; x: number; y: number; w: number }
const enc = encodeURIComponent
// Documents reviewed whole (applications.DOCS); a comment's ref is the document's name when it is on one.
type Doc = 'cover-letter' | 'answers'
const DOC_TEXT: Record<Doc, { title: string; name: string }> = {
  'cover-letter': { title: 'Cover letter', name: 'letter' }, answers: { title: 'Answers', name: 'answers' },
}
const refText = (ref: string) => DOC_TEXT[ref as Doc]?.title ?? ref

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
    return Promise.all(['review', 'posting', 'application', 'resume'].map(k => qc.invalidateQueries({ queryKey: [k, id] })))
  }, [qc, id])
  const discarded = () => {  // its resume copy is gone: close the editor before anything asks for it again
    qc.setQueryData<Review>(['review', id], r => r && { ...r, tailored: false })
    qc.removeQueries({ queryKey: ['resume', id] })
    void refresh()
  }
  // A tab stays mounted once opened, so text typed in it is still there when you come back.
  const [tab, setTab] = useState('resume')
  const [opened, setOpened] = useState(['resume'])
  const panel = (value: string) => ({ value, forceMount: opened.includes(value) || undefined, className: 'data-[state=inactive]:hidden' })
  const [queued, setQueued] = useState(false)
  const draft = useJob<{ type: string }>(`draft:${id}`, item => setQueued(item.type === 'queued'), snap => {
    void refresh()
    if (snap.status === 'done') toast('Draft ready: review the resume changes and the cover letter', 'success')
  })
  // A draft started by marking the posting interested (maybe on another device): follow it here too.
  const running = posting.data?.draft_job
  const { attach } = draft
  useEffect(() => { if (running && draft.id !== running) attach(running) }, [running, draft.id, attach])
  const revise = useJob<{ type: string; reply?: string }>(`revise:${id}`, item => {
    if (item.type === 'revised' && item.reply) toast(item.reply, 'success')
  }, () => void refresh())

  if (posting.error && !posting.data) return <Shell me={me}><EmptyHint icon={TriangleAlertIcon} title="Couldn’t load this posting" description={String(posting.error)} /></Shell>
  if (review.error && !review.data) return <Shell me={me}><EmptyHint icon={TriangleAlertIcon} title="Couldn’t load this application" description={String(review.error)} /></Shell>
  if (!posting.data || !review.data) return <Shell me={me}><Skeleton className="h-10 w-1/2" /><Skeleton className="h-[70vh]" /></Shell>
  const d = posting.data, r = review.data
  const drafted = d.application.includes('cover-letter.md')
  const answers = d.application.includes('answers.md') ? files.data?.['answers.md'] : ''
  const busy = draft.running || revise.running
  if (!drafted && (tab === 'cover-letter.md' || tab === 'notes.md')) setTab('resume')  // the draft was discarded
  const waiting = files.error ? <EmptyHint icon={TriangleAlertIcon} title="Couldn’t load the drafts" description={String(files.error)} />
    : <Skeleton className="h-64" />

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
          {(drafted || r.tailored || r.session) && <DiscardDraft id={id} r={r} busy={busy} onDone={discarded} />}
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

      <Tabs value={tab} className="gap-4"
        onValueChange={t => { setTab(t); setOpened(o => o.includes(t) ? o : [...o, t]) }}>
        <TabsList className="max-w-full justify-start overflow-x-auto overflow-y-hidden">
          <TabsTrigger value="resume">Resume{r.changes.length > 0 && <Badge variant="secondary" className="ml-1">{r.changes.length}</Badge>}</TabsTrigger>
          <TabsTrigger value="cover-letter.md" disabled={!drafted}>Cover letter{r.proposed['cover-letter'] && <Badge variant="secondary" className="ml-1">1</Badge>}</TabsTrigger>
          <TabsTrigger value="answers">Questions{r.proposed.answers && <Badge variant="secondary" className="ml-1">1</Badge>}</TabsTrigger>
          <TabsTrigger value="notes.md" disabled={!drafted}>Notes & checks</TabsTrigger>
        </TabsList>
        <TabsContent {...panel('resume')}>
          <ResumeReview id={id} company={d.company} hasLetter={d.has_letter} r={r} rev={rev} refresh={refresh} revise={revise} busy={busy} />
        </TabsContent>
        <TabsContent {...panel('cover-letter.md')}>
          {drafted && (files.data?.['cover-letter.md'] != null
            ? <DocReview doc="cover-letter" id={id} text={files.data['cover-letter.md']} r={r} rev={rev} refresh={refresh}
                revise={revise} busy={busy} />
            : waiting)}
        </TabsContent>
        <TabsContent {...panel('answers')}>
          {answers != null
            ? <DocReview doc="answers" id={id} text={answers} r={r} rev={rev} refresh={refresh} revise={revise} busy={busy}
                before={<Questions id={id} r={r} revise={revise} busy={busy} hasAnswers={!!answers} />} />
            : waiting}
        </TabsContent>
        <TabsContent {...panel('notes.md')}>
          {drafted && (files.data?.['notes.md'] != null
            ? <FileEditor id={id} name="notes.md" text={files.data['notes.md']} />
            : waiting)}
        </TabsContent>
      </Tabs>
    </Shell>
  )
}

function Shell({ me, children }: { me: Me; children: React.ReactNode }) {
  return <PageFrame me={me} title="Application" className="wrap-anywhere">{children}</PageFrame>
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
      <CollapsibleContent forceMount className="pt-2 data-[state=closed]:hidden"><ExtraInfo id={d.id} text={d.additional_info} /></CollapsibleContent>
    </Collapsible>
  )
}

type JobLike = ReturnType<typeof useJob<{ type: string; reply?: string }>>

function ResumeReview({ id, company, hasLetter, r, rev, refresh, revise, busy }: {
  id: string; company: string | null; hasLetter: boolean; r: Review; rev: number; refresh: () => Promise<unknown>; revise: JobLike; busy: boolean
}) {
  const qc = useQueryClient()
  const isDesktop = useIsDesktop()
  const [page, setPage] = useState<Page>(() => (localStorage.getItem('jf-resume-page') as Page | null) ?? 'a4')
  const [pick, setPick] = useState<Pick | null>(null)
  const [focus, setFocus] = useState<string | null>(null)
  const [editorDirty, setEditorDirty] = useState(false)
  const [deciding, setDeciding] = useState<string[]>([])  // change ids on their way to the server, or 'all'

  async function decide(changeId: string | null, action: 'accept' | 'reject') {
    if (action === 'accept' && editorDirty) { toast('Save or undo your manual edits first'); return }
    const key = changeId ?? 'all'
    if (deciding.includes(key)) return
    setDeciding(ks => [...ks, key])
    try {
      const res = await api<{ done: number; skipped: number }>('/api/application/change', { id, change_id: changeId, action })
      if (res.skipped) toast(`${res.skipped} change${res.skipped === 1 ? '' : 's'} no longer apply; reject them or ask Claude`)
      if (changeId) qc.setQueryData<Review>(['review', id], v => v && { ...v, changes: v.changes.filter(c => c.id !== changeId) })
      setPick(p => (!changeId || p?.change === changeId ? null : p))
    } catch { /* api() already toasted */ }
    const fresh = refresh()
    if (!changeId) await fresh
    setDeciding(ks => ks.filter(k => k !== key))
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
        <PdfButton href={pdfHref} label="PDF" title="Your resume for this posting, without pending changes" />
        {hasLetter && (
          <PdfButton href={`/api/application/letter.pdf?id=${enc(id)}`} label="Letter" title="The cover letter alone (A4)" />
        )}
        {hasLetter && (
          <PdfButton href={`/api/application/pdf?id=${enc(id)}&page=${page}`} label="Letter + resume"
            title="The cover letter (A4), then this resume as shown, in one PDF" />
        )}
      </div>
      <Viewer title="Resume with proposed changes" src={`/api/application/review/html?id=${enc(id)}&page=${page}&rev=${rev}`} pick={pick} setPick={setPick}
        focus={focus} className={isDesktop ? 'h-[calc(100vh-13rem)]' : 'h-[75vh]'}
        popover={pick && <PickPopover id={id} pick={pick} change={r.changes.find(c => c.id === pick.change)}
          deciding={deciding} onDecide={decide} onClose={() => setPick(null)} onCommented={refresh} />} />
      <p className="text-xs text-muted-foreground">
        {company ? `PDF: your resume for ${company}` : 'PDF'} with accepted changes only; pending ones aren’t in it yet.
      </p>
    </div>
  )

  const side = (
    <div className="flex min-w-0 flex-col gap-3">
      <ChangeList changes={r.changes} deciding={deciding} onDecide={decide} onFocus={setFocus} />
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
function Viewer({ title, src, pick, setPick, focus, popover, className }: {
  title: string; src: string; pick: Pick | null; setPick: (p: Pick | null) => void; focus: string | null
  popover: React.ReactNode; className?: string
}) {
  const box = useRef<HTMLDivElement>(null)
  const frame = useRef<HTMLIFrameElement>(null)
  const [scale, setScale] = useState(0.7)
  const [height, setHeight] = useState(1123)
  const measure = () => setHeight(h => frame.current?.contentDocument?.documentElement?.scrollHeight || h)

  useEffect(() => {
    const el = box.current
    if (!el) return
    const ro = new ResizeObserver(() => {
      if (!el.clientWidth) return  // in a tab that isn't showing
      setScale(Math.min(1.15, (el.clientWidth - 2) / 794))
      measure()  // the page may have loaded while hidden
    })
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

  // The comment box closed: clear the highlighted text it was about.
  useEffect(() => { if (!pick) frame.current?.contentWindow?.postMessage({ type: 'jf-unpick' }, location.origin) }, [pick])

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
        <iframe ref={frame} title={title} src={src} className="origin-top-left border-0 bg-white"
          style={{ width: 794, height, transform: `scale(${scale})` }}
          onLoad={() => {
            measure()
            if (!box.current?.querySelector('textarea')?.value.trim()) setPick(null)  // keep a comment being typed
          }} />
        {pick && <div className="absolute z-10 w-80" style={{ left, top: pick.y * scale + 6 }}>{popover}</div>}
      </div>
    </div>
  )
}

function PickPopover({ id, pick, change, deciding = [], onDecide, onClose, onCommented }: {
  id: string; pick: Pick; change?: ResumeChange; deciding?: string[]; onDecide?: (id: string, a: 'accept' | 'reject') => Promise<void>
  onClose: () => void; onCommented: () => void
}) {
  const [text, setText] = useState('')
  const [adding, run] = useAction()
  useUnsaved(!!text.trim())
  const inFlight = !!change && (deciding.includes(change.id) || deciding.includes('all'))
  const add = () => run(async () => {
    if (!text.trim()) return
    await api('/api/application/comment', { id, ref: pick.ref, quote: pick.quote, text })
    toast('Comment added; send it to Claude when you’re ready', 'success')
    onClose()
    onCommented()
  })
  return (
    <div className="flex flex-col gap-2 rounded-xl border bg-popover p-3 text-sm text-popover-foreground shadow-lg"
      onKeyDown={e => { if (e.key === 'Escape') onClose() }}>
      <div className="flex items-start gap-2">
        <p className="line-clamp-2 flex-1 text-xs text-muted-foreground">{pick.ref && <span className="font-medium">{refText(pick.ref)} · </span>}{pick.quote}</p>
        <Button size="icon-sm" variant="ghost" aria-label="Close" onClick={onClose}><XIcon /></Button>
      </div>
      {change && onDecide && (
        <div className="flex flex-col gap-1.5 rounded-lg bg-muted/60 p-2">
          <p className="text-xs">{change.why}</p>
          <div className="flex gap-2">
            <Button size="sm" disabled={!change.applies || inFlight} onClick={() => void onDecide(change.id, 'accept')}><CheckIcon />Accept</Button>
            <Button size="sm" variant="outline" disabled={inFlight} onClick={() => void onDecide(change.id, 'reject')}><XIcon />Reject</Button>
          </div>
        </div>
      )}
      <Textarea autoFocus={!change} aria-label="Comment for Claude" value={text} onChange={e => setText(e.target.value)} rows={2} placeholder="Comment for Claude…"
        onKeyDown={e => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) void add() }} className="text-base md:text-sm" />
      <div><Button size="sm" variant="outline" disabled={!text.trim() || adding} onClick={() => void add()}><MessageSquarePlusIcon />Add comment</Button></div>
    </div>
  )
}

// The cover letter or the answers to the application questions, reviewed like the resume: rendered
// as an A4 page in the same viewer, Claude's proposed version shown as changes to accept or reject,
// any paragraph or highlighted text to comment on. Comments join the resume's in Ask Claude, so one
// send revises everything. `before` goes above Ask Claude (the questions). Edit by hand below.
function DocReview({ doc, id, text, r, rev, refresh, revise, busy, before }: {
  doc: Doc; id: string; text: string; r: Review; rev: number; refresh: () => Promise<unknown>; revise: JobLike; busy: boolean
  before?: React.ReactNode
}) {
  const isDesktop = useIsDesktop()
  const [pick, setPick] = useState<Pick | null>(null)
  const [editing, setEditing] = usePersistedOpen(`jf-${doc}-editor-open`, false)
  const { title, name } = DOC_TEXT[doc], proposed = r.proposed[doc]
  const [deciding, run] = useAction()

  const decide = (action: 'accept' | 'reject') => run(async () => {
    await api('/api/application/doc', { id, doc, action })
    toast(action === 'accept' ? `${title} updated` : `Proposed ${name} rejected`, 'success')
    await refresh()
  })

  const viewer = (
    <div className="flex min-h-0 flex-col gap-2">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-xs text-muted-foreground">
          {proposed ? `Claude proposed changes to the ${name}; click a paragraph or highlight text to comment.`
            : 'Click a paragraph or highlight text to comment on it.'}
        </span>
        <div className="ml-auto flex gap-1.5">
          {proposed && <>
            <Button size="sm" disabled={deciding} onClick={() => void decide('accept')}><CheckIcon />Accept changes</Button>
            <Button size="sm" variant="outline" disabled={deciding} onClick={() => void decide('reject')}><XIcon />Reject</Button>
          </>}
          {doc === 'cover-letter' && text.trim() && (
            <PdfButton href={`/api/application/letter.pdf?id=${enc(id)}`} label="PDF"
              title={proposed ? 'The current cover letter (A4), without the proposed changes' : 'The cover letter (A4)'} />
          )}
        </div>
      </div>
      {text.trim() || proposed
        ? <Viewer title={title} src={`/api/application/doc/html?id=${enc(id)}&doc=${doc}&rev=${rev}`} pick={pick} setPick={setPick}
            focus={null} className={isDesktop ? 'h-[calc(100vh-13rem)]' : 'h-[75vh]'}
            popover={pick && <PickPopover id={id} pick={pick} onClose={() => setPick(null)} onCommented={refresh} />} />
        : <EmptyHint icon={MessageSquarePlusIcon} title={`No ${name} yet`}
            description={doc === 'answers' ? 'Add the application form’s questions, then Answer with Claude.' : undefined} />}
    </div>
  )
  const side = (
    <div className="flex min-w-0 flex-col gap-3">
      {before}
      <AskClaude id={id} r={r} revise={revise} busy={busy} />
      {r.web_facts.length > 0 && (
        <section className="flex flex-col gap-1.5 rounded-xl border p-3">
          <h3 className="text-sm font-medium">From web searches</h3>
          <p className="text-xs text-muted-foreground">What Claude looked up; check each against its page.</p>
          <ul className="flex flex-col gap-1 text-xs">
            {r.web_facts.map(f => (
              <li key={f.fact}>{f.fact} <a href={f.url} target="_blank" rel="noreferrer" className="break-all text-sure hover:underline">{f.url}</a></li>
            ))}
          </ul>
        </section>
      )}
      <Collapsible open={editing} onOpenChange={setEditing} className="rounded-xl border p-3">
        <CollapsibleTrigger className="group flex w-full items-center gap-1 text-left text-sm font-medium">
          <ChevronDownIcon className="size-4 transition-transform group-data-[state=open]:rotate-180" />Edit by hand
          {proposed && <span className="pl-1 text-xs font-normal text-muted-foreground">the current {name}, without the proposed changes</span>}
        </CollapsibleTrigger>
        <CollapsibleContent forceMount className="pt-2 data-[state=closed]:hidden">
          <FileEditor id={id} name={`${doc}.md`} text={text} onSaved={refresh} />
        </CollapsibleContent>
      </Collapsible>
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

const sameQuestions = (a: string[], b: string[]) => {
  const text = (qs: string[]) => qs.map(q => q.trim()).filter(Boolean).join('\n')
  return text(a) === text(b)
}

// The application form's questions, one per box; a limit stated in a question ("max 200 words") is
// kept to. Answer with Claude saves them and asks the drafting session for the answers.
function Questions({ id, r, revise, busy, hasAnswers }: {
  id: string; r: Review; revise: JobLike; busy: boolean; hasAnswers: boolean
}) {
  const qc = useQueryClient()
  const { value: qs, setValue: setQs, dirty, saved } = useEdits(r.questions.length ? r.questions : [''], sameQuestions)
  const [working, run] = useAction()
  const set = (i: number, v: string) => setQs(qs.map((q, j) => (j === i ? v : q)))

  async function save() {
    await api('/api/application/questions', { id, questions: qs })
    saved(qs)
    await qc.invalidateQueries({ queryKey: ['review', id] })
  }
  async function answer() {
    if (dirty) await save()
    revise.start('/api/revise', { id, instruction: hasAnswers
      ? 'Answer the application questions again: new or changed questions get new answers; keep the others.'
      : 'Answer the application questions.' }).catch(() => {})
  }
  return (
    <section className="flex flex-col gap-2 rounded-xl border p-3">
      <h3 className="text-sm font-medium">Questions</h3>
      <p className="text-xs text-muted-foreground">From the application form, one per box. Put any limit in the question, e.g. “(max 200 words)”.</p>
      {qs.map((q, i) => (
        <div key={i} className="flex items-start gap-1.5">
          <span className="tabular pt-2 text-xs text-muted-foreground">{i + 1}.</span>
          <Textarea value={q} onChange={e => set(i, e.target.value)} rows={2} className="min-h-0 text-base md:text-sm" aria-label={`Question ${i + 1}`}
            placeholder="e.g. Why do you want to join us? (max 150 words)" />
          <Button size="icon-sm" variant="ghost" aria-label="Remove question" disabled={qs.length === 1 && !q}
            onClick={() => setQs(qs.length === 1 ? [''] : qs.filter((_, j) => j !== i))}><Trash2Icon /></Button>
        </div>
      ))}
      <div className="flex flex-wrap items-center gap-2">
        <Button size="sm" variant="outline" onClick={() => setQs([...qs, ''])}><PlusIcon />Add question</Button>
        {dirty && <Button size="sm" variant="outline" disabled={working} onClick={() => void run(() => save().then(() => toast('Questions saved', 'success')))}>Save</Button>}
        <Button size="sm" className="ml-auto" disabled={busy || working || !qs.some(q => q.trim())} onClick={() => void run(answer)}>
          <SendIcon />{hasAnswers ? 'Answer again' : 'Answer with Claude'}
        </Button>
      </div>
    </section>
  )
}

function ChangeList({ changes, deciding, onDecide, onFocus }: {
  changes: ResumeChange[]; deciding: string[]; onDecide: (id: string | null, a: 'accept' | 'reject') => Promise<void>; onFocus: (id: string) => void
}) {
  return (
    <section className="flex flex-col gap-2 rounded-xl border p-3">
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="text-sm font-medium">Proposed changes{changes.length > 0 && <span className="tabular text-muted-foreground"> · {changes.length}</span>}</h3>
        {changes.length > 0 && <div className="ml-auto flex gap-1.5">
          <Button size="sm" disabled={deciding.length > 0} onClick={() => void onDecide(null, 'accept')}><CheckIcon />Accept all</Button>
          <Button size="sm" variant="outline" disabled={deciding.length > 0} onClick={() => { if (confirm('Reject every pending change?')) void onDecide(null, 'reject') }}>Reject all</Button>
        </div>}
      </div>
      {!changes.length && <p className="text-xs text-muted-foreground">Nothing to review. Draft, or ask Claude for changes below.</p>}
      {changes.map(c => (
        <div key={c.id} role="button" tabIndex={0} onClick={() => onFocus(c.id)} onKeyDown={e => { if (e.key === 'Enter') onFocus(c.id) }}
          className="flex cursor-pointer flex-col gap-1 rounded-lg border p-2 text-sm hover:bg-muted/40">
          <div className="flex items-center gap-1.5">
            <span className="min-w-0 flex-1 truncate text-xs font-medium">{c.label}</span>
            {c.risk === 'stretch' && <Badge variant="outline" className="border-amber-500/50 text-amber-700 dark:text-amber-400">stretch</Badge>}
            <Button size="icon-sm" variant="ghost" aria-label="Accept" disabled={!c.applies || deciding.includes(c.id) || deciding.includes('all')}
              onClick={e => { e.stopPropagation(); void onDecide(c.id, 'accept') }}><CheckIcon /></Button>
            <Button size="icon-sm" variant="ghost" aria-label="Reject" disabled={deciding.includes(c.id) || deciding.includes('all')}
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
      {c.action === 'add_item' && <span className="text-muted-foreground">New item{c.original ? `, after ${c.original}` : ', first in the section'}</span>}
      {c.original && c.action !== 'insert_after' && c.action !== 'add_item' && <span className="rounded bg-red-500/10 px-1 text-red-800 line-through dark:text-red-300">{c.original}</span>}
      {c.text && <span className="rounded bg-green-500/10 px-1 text-green-800 dark:text-green-300">{c.text}</span>}
    </div>
  )
}

function AskClaude({ id, r, revise, busy }: { id: string; r: Review; revise: JobLike; busy: boolean }) {
  const qc = useQueryClient()
  const [instruction, setInstruction] = useState('')
  useUnsaved(!!instruction.trim())
  const [history, setHistory] = usePersistedOpen('jf-history-open', false)
  const canSend = (r.comments.length > 0 || instruction.trim().length > 0) && !busy

  const [removing, run] = useAction()

  const remove = (commentId: string) => run(async () => {
    await api('/api/application/comment/delete', { id, comment_id: commentId })
    await qc.invalidateQueries({ queryKey: ['review', id] })
  })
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
          <Button size="icon-sm" variant="ghost" aria-label="Delete comment" disabled={removing} onClick={() => void remove(c.id)}><Trash2Icon /></Button>
        </div>
      ))}
      <Textarea aria-label="Instruction for Claude" value={instruction} onChange={e => setInstruction(e.target.value)} rows={2} className="text-base md:text-sm"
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
                  {t.cover_letter && <span className="text-muted-foreground"> (cover letter proposed)</span>}
                  {t.answers && <span className="text-muted-foreground"> (answers proposed)</span>}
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
  useUnsaved(note !== n.note)
  const [acting, run] = useAction()
  const act = (action: 'accept' | 'dismiss') => run(async () => {
    await api('/api/application/style-note', { id, note_id: n.id, action, note })
    if (action === 'accept') toast('Added to your writing style', 'success')
    await qc.invalidateQueries({ queryKey: ['review', id] })
  })
  return (
    <div className="flex flex-col gap-1.5 rounded-md bg-muted/50 p-2">
      <span className="text-[0.7rem] text-muted-foreground">{SCOPE_TEXT[n.scope]}</span>
      <Textarea aria-label="Writing style note" value={note} onChange={e => setNote(e.target.value)} rows={2} className="min-h-0 bg-background text-base md:text-xs" />
      <div className="flex gap-1.5">
        <Button size="sm" variant="outline" disabled={!note.trim() || acting} onClick={() => void act('accept')}><CheckIcon />Add to writing style</Button>
        <Button size="sm" variant="ghost" disabled={acting} onClick={() => void act('dismiss')}><XIcon />Dismiss</Button>
      </div>
    </div>
  )
}

function ManualEditor({ id, tailored, onSaved, onDirty }: {
  id: string; tailored: boolean; onSaved: () => void; onDirty: (d: boolean) => void
}) {
  const qc = useQueryClient()
  const [open, setOpen] = usePersistedOpen('jf-manual-editor-open', true)
  const [starting, run] = useAction()
  const start = () => run(async () => {
    try { await api('/api/resume/tailor', { id }) } finally {
      await Promise.all(['review', 'posting'].map(k => qc.invalidateQueries({ queryKey: [k, id] })))
    }
  })
  return (
    <Collapsible open={open} onOpenChange={setOpen} className="rounded-xl border p-3">
      <CollapsibleTrigger className="group flex w-full flex-wrap items-center gap-1 text-left text-sm font-medium">
        <ChevronDownIcon className="size-4 transition-transform group-data-[state=open]:rotate-180" />Edit by hand
        <span className="pl-1 text-xs font-normal text-muted-foreground">this posting’s copy; your master resume is unchanged</span>
      </CollapsibleTrigger>
      <CollapsibleContent forceMount className="pt-2 data-[state=closed]:hidden">
        {tailored ? <ResumeEditor id={id} preview={false} onSaved={onSaved} onDirty={onDirty} />
          : <div className="flex flex-col items-start gap-2 text-xs text-muted-foreground">
              <p>This posting uses your master resume until you accept a change or start a copy.</p>
              <Button size="sm" variant="outline" disabled={starting} onClick={() => void start()}>Start a copy for this posting</Button>
            </div>}
      </CollapsibleContent>
    </Collapsible>
  )
}
