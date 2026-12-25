// Edit a resume in Reactive Resume's JSON shape: the master (data/resume.json) or one posting's
// tailored copy. Save writes the JSON (the server keeps history); the preview and the PDF export
// are the same HTML template, printed by Chrome on the server as A4 pages or one free-form page.
import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  ArrowDownIcon, ArrowUpIcon, ChevronDownIcon, DownloadIcon, EyeIcon, EyeOffIcon, ExternalLinkIcon, PlusIcon,
  SaveIcon, Trash2Icon, TriangleAlertIcon,
} from 'lucide-react'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { EditConflict } from '@/components/EditConflict'
import { EmptyHint } from '@/components/kit'
import { Button } from '@/components/ui/button'
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import { Textarea } from '@/components/ui/textarea'
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group'
import { useAction, useEdits } from '@/hooks/use-edits'
import { useIsDesktop } from '@/hooks/use-media-query'
import { api } from '@/lib/api'
import {
  FIELDS, htmlToText, itemTitle, newItem, SECTION_TITLES, sectionOrder, textToHtml, type Item, type Resume, type Section,
} from '@/lib/resume'
import { toast } from '@/lib/toast'
import { cn } from '@/lib/utils'

type Page = 'a4' | 'free'
const PAGE_KEY = 'jf-resume-page'

type Props = {
  id?: string; className?: string
  preview?: boolean  // false: no preview column (the application page shows its own review view)
  onSaved?: () => void; onDirty?: (dirty: boolean) => void
}

export function ResumeEditor({ id, className, preview = true, onSaved, onDirty }: Props) {
  const q = useQuery({ queryKey: ['resume', id ?? 'master'], staleTime: Infinity,
    queryFn: () => api<Resume>(`/api/resume${id ? `?id=${encodeURIComponent(id)}` : ''}`, undefined, { retries: 0 }) })
  if (q.error && !q.data) return <EmptyHint icon={TriangleAlertIcon} title="Couldn’t load the resume" description={String(q.error)} />
  if (!q.data) return <div className="flex flex-col gap-3"><Skeleton className="h-10" /><Skeleton className="h-64" /></div>
  return <Editor key={id ?? 'master'} server={q.data} id={id} className={className} preview={preview}
    onSaved={onSaved} onDirty={onDirty} />
}

// Takes the server's copy when it changes underneath (e.g. a change accepted on the application page), unless
// there are unsaved edits.
function Editor({ server, id, className, preview, onSaved, onDirty }: Props & { server: Resume }) {
  const qc = useQueryClient()
  const isDesktop = useIsDesktop()
  const { value: r, setValue: setR, dirty, version, conflict, saved, reload } = useEdits(server)
  const [saving, run] = useAction()
  const [page, setPage] = useState<Page>(() => (localStorage.getItem(PAGE_KEY) as Page | null) ?? 'a4')
  const [rev, setRev] = useState(0)
  useEffect(() => {
    onDirty?.(dirty)
    return () => onDirty?.(false)
  }, [dirty, onDirty])
  const qs = `${id ? `id=${encodeURIComponent(id)}&` : ''}page=${page}`

  const edit = (fn: (d: Resume) => void) => setR(prev => { const d = structuredClone(prev); fn(d); return d })

  const save = () => run(async () => {
    const queryKey = ['resume', id ?? 'master']
    await api('/api/resume/save', { id: id ?? null, resume: r })
    await qc.cancelQueries({ queryKey })  // a refetch from before the save would bring the old copy back
    saved(r)
    qc.setQueryData(queryKey, r)
    setRev(n => n + 1)
    onSaved?.()
    toast('Resume saved', 'success')
  })

  function pickPage(p: string) {
    if (p !== 'a4' && p !== 'free') return
    localStorage.setItem(PAGE_KEY, p)
    setPage(p)
  }

  const toolbar = (
    <div className="sticky top-0 z-10 flex flex-wrap items-center gap-2 border-b bg-background/95 py-2 backdrop-blur">
      <Button size="sm" disabled={!dirty || saving} onClick={() => void save()}><SaveIcon />Save</Button>
      {dirty && <span className="text-xs text-muted-foreground">Unsaved changes</span>}
      <EditConflict show={conflict} onReload={reload} />
      {preview && <>
        <ToggleGroup type="single" variant="outline" size="sm" value={page} onValueChange={pickPage} className="ml-auto">
          <ToggleGroupItem value="a4">A4</ToggleGroupItem>
          <ToggleGroupItem value="free">Free-form</ToggleGroupItem>
        </ToggleGroup>
        {!isDesktop && (
          <Button size="sm" variant="outline" asChild>
            <a href={`/api/resume/html?${qs}`} target="_blank" rel="noreferrer"><ExternalLinkIcon />Preview</a>
          </Button>
        )}
        {dirty ? <Button size="sm" variant="outline" disabled title="Save first"><DownloadIcon />PDF</Button>
          : <PdfButton href={`/api/resume/pdf?${qs}`} label="PDF" title="Your resume as saved" />}
      </>}
    </div>
  )

  const form = (
    <div key={version} className="flex flex-col gap-3">
      <Basics r={r} edit={edit} />
      <Block title="Summary" hidden={r.summary.hidden} onHide={() => edit(d => { d.summary.hidden = !d.summary.hidden })}>
        <RichText html={r.summary.content} onChange={html => edit(d => { d.summary.content = html })} rows={5} />
      </Block>
      {sectionOrder(r).filter(k => k !== 'summary').map(key => {
        const sec = r.sections[key] ?? r.customSections.find(c => c.id === key)
        return sec && <SectionEditor key={key} k={key} sec={sec} edit={edit} />
      })}
    </div>
  )

  // Phones: one scrolling column (the sheet scrolls); `className` sizes the desktop split view.
  if (!isDesktop || !preview) return <div className={cn('flex flex-col gap-3', !isDesktop ? '' : className)}>{toolbar}{form}</div>
  return (
    <div className={cn('grid min-h-0 grid-cols-[minmax(0,1fr)_minmax(0,1fr)] grid-rows-[minmax(0,1fr)] gap-4', className)}>
      <div className="min-h-0 overflow-auto pr-1">{toolbar}<div className="pt-3">{form}</div></div>
      <Preview src={`/api/resume/html?${qs}&rev=${rev}`} stale={dirty} />
    </div>
  )
}

// Fetches the PDF and saves it from the page: rendering takes a few seconds, the button says so, and a
// failure shows as a toast instead of a browser download that silently does nothing.
export function PdfButton({ href, label, title }: { href: string; label: string; title: string }) {
  const [busy, setBusy] = useState(false)
  const save = async (e: React.MouseEvent) => {
    e.preventDefault()
    if (busy) return
    setBusy(true)
    try {
      const res = await fetch(href, { credentials: 'same-origin' })
      if (!res.ok) throw new Error((await res.json().catch(() => null))?.detail ?? `HTTP ${res.status}`)
      const name = /filename="([^"]+)"/.exec(res.headers.get('content-disposition') ?? '')?.[1] ?? 'document.pdf'
      const url = URL.createObjectURL(await res.blob())
      const a = Object.assign(document.createElement('a'), { href: url, download: name })
      document.body.append(a)
      a.click()
      a.remove()
      setTimeout(() => URL.revokeObjectURL(url), 60_000)
    } catch (err) {
      toast(`Couldn't make the PDF: ${err instanceof Error ? err.message : String(err)}`)
    } finally {
      setBusy(false)
    }
  }
  return (
    <Button size="sm" variant="outline" asChild title={title}>
      <a href={href} onClick={save} aria-busy={busy}><DownloadIcon />{busy ? 'Preparing…' : label}</a>
    </Button>
  )
}

// The template at A4 width (794 CSS px), scaled to fit the column.
function Preview({ src, stale }: { src: string; stale: boolean }) {
  const box = useRef<HTMLDivElement>(null)
  const [scale, setScale] = useState(0.6)
  const [height, setHeight] = useState(1123)
  useEffect(() => {
    const el = box.current
    if (!el) return
    const ro = new ResizeObserver(() => setScale(Math.min(1, el.clientWidth / 794)))
    ro.observe(el)
    return () => ro.disconnect()
  }, [])
  return (
    <div className="flex min-h-0 flex-col gap-1">
      <p className="text-xs text-muted-foreground">{stale ? 'Preview shows the last saved version' : 'Preview'}</p>
      <div ref={box} className="min-h-0 flex-1 overflow-auto rounded-lg border bg-muted/40">
        <div style={{ width: 794 * scale, height: height * scale }}>
          <iframe title="Resume preview" src={src} className="origin-top-left border-0 bg-white"
            style={{ width: 794, height, transform: `scale(${scale})` }}
            onLoad={e => setHeight(e.currentTarget.contentDocument?.documentElement.scrollHeight ?? 1123)} />
        </div>
      </div>
    </div>
  )
}

type Edit = (fn: (d: Resume) => void) => void

function Basics({ r, edit }: { r: Resume; edit: Edit }) {
  const b = r.basics
  const set = (k: 'name' | 'headline' | 'email' | 'phone' | 'location') => (v: string) => edit(d => { d.basics[k] = v })
  return (
    <Block title="Basics" defaultOpen>
      <div className="grid gap-2 sm:grid-cols-2">
        <Field label="Name" value={b.name} onChange={set('name')} />
        <Field label="Headline" value={b.headline} onChange={set('headline')} />
        <Field label="Email" value={b.email} onChange={set('email')} />
        <Field label="Phone" value={b.phone} onChange={set('phone')} />
        <Field label="Location" value={b.location} onChange={set('location')} />
        <Field label="Website" value={b.website.url} onChange={v => edit(d => { d.basics.website.url = v })} />
      </div>
      {b.customFields.map((c, i) => (
        <div key={c.id} className="grid grid-cols-[minmax(0,1fr)_minmax(0,1.4fr)_auto] items-end gap-2">
          <Field label={c.icon ? c.icon.replace('-logo', '') : 'Link'} value={c.text}
            onChange={v => edit(d => { d.basics.customFields[i].text = v })} />
          <Field label="URL" value={c.link} onChange={v => edit(d => { d.basics.customFields[i].link = v })} />
          <Button size="icon" variant="ghost" aria-label="Remove link"
            onClick={() => edit(d => { d.basics.customFields.splice(i, 1) })}><Trash2Icon /></Button>
        </div>
      ))}
      <div>
        <Button size="sm" variant="outline" onClick={() => edit(d => {
          d.basics.customFields.push({ id: crypto.randomUUID(), icon: '', text: '', link: '' })
        })}><PlusIcon />Link</Button>
      </div>
    </Block>
  )
}

function SectionEditor({ k, sec, edit }: { k: string; sec: Section; edit: Edit }) {
  const get = (d: Resume) => d.sections[k] ?? d.customSections.find(c => c.id === k)!
  const kind = typeof sec.type === 'string' ? sec.type : k
  function moveSection(by: number) {
    edit(d => {
      const pages = (d.metadata.layout ??= {}).pages ??= [{ main: [], sidebar: [] }]
      const main = pages[0].main
      if (!main.includes(k)) main.push(k)
      const i = main.indexOf(k), j = i + by
      if (j < 0 || j >= main.length) return
      ;[main[i], main[j]] = [main[j], main[i]]
    })
  }
  return (
    <Block title={`${sec.title || SECTION_TITLES[k] || k} · ${sec.items.length}`} hidden={sec.hidden}
      onHide={() => edit(d => { get(d).hidden = !get(d).hidden })}
      actions={<>
        <Button size="icon-sm" variant="ghost" aria-label="Move section up" onClick={() => moveSection(-1)}><ArrowUpIcon /></Button>
        <Button size="icon-sm" variant="ghost" aria-label="Move section down" onClick={() => moveSection(1)}><ArrowDownIcon /></Button>
      </>}>
      {sec.items.map((it, i) => (
        <ItemEditor key={it.id} it={it} first={i === 0} last={i === sec.items.length - 1}
          set={fn => edit(d => fn(get(d).items[i]))}
          move={by => edit(d => { const a = get(d).items; [a[i], a[i + by]] = [a[i + by], a[i]] })}
          remove={() => { if (confirm(`Delete “${itemTitle(it)}”?`)) edit(d => { get(d).items.splice(i, 1) }) }} />
      ))}
      <div>
        <Button size="sm" variant="outline" onClick={() => edit(d => { get(d).items.push(newItem(kind, sec.items[0])) })}>
          <PlusIcon />Add</Button>
      </div>
    </Block>
  )
}

function ItemEditor({ it, first, last, set, move, remove }: {
  it: Item; first: boolean; last: boolean; set: (fn: (it: Item) => void) => void; move: (by: number) => void; remove: () => void
}) {
  const fields = FIELDS.filter(([k]) => typeof it[k] === 'string')
  const website = it.website as { url: string } | undefined
  return (
    <Collapsible className={cn('rounded-lg border', it.hidden && 'opacity-60')}>
      <div className="flex items-center gap-1 px-2 py-1">
        <CollapsibleTrigger className="group flex min-w-0 flex-1 items-center gap-1 py-1 text-left text-sm">
          <ChevronDownIcon className="size-4 shrink-0 transition-transform group-data-[state=open]:rotate-180" />
          {/* Phones: the period goes under the title, or the four buttons squeeze the title out. */}
          <span className="flex min-w-0 flex-col sm:flex-row sm:items-center sm:gap-1">
            <span className="truncate">{itemTitle(it)}</span>
            {typeof it.period === 'string' && it.period && (
              <span className="truncate text-xs text-muted-foreground sm:shrink-0"><span className="hidden sm:inline">· </span>{it.period}</span>
            )}
          </span>
        </CollapsibleTrigger>
        <Button size="icon-sm" variant="ghost" aria-label={it.hidden ? 'Show on resume' : 'Hide from resume'}
          onClick={() => set(x => { x.hidden = !x.hidden })}>{it.hidden ? <EyeOffIcon /> : <EyeIcon />}</Button>
        <Button size="icon-sm" variant="ghost" aria-label="Move up" disabled={first} onClick={() => move(-1)}><ArrowUpIcon /></Button>
        <Button size="icon-sm" variant="ghost" aria-label="Move down" disabled={last} onClick={() => move(1)}><ArrowDownIcon /></Button>
        <Button size="icon-sm" variant="ghost" aria-label="Delete" onClick={remove}><Trash2Icon /></Button>
      </div>
      <CollapsibleContent className="flex flex-col gap-2 border-t p-2">
        <div className="grid gap-2 sm:grid-cols-2">
          {fields.map(([k, label]) => (
            <Field key={k} label={label} value={it[k] as string} onChange={v => set(x => { x[k] = v })} />
          ))}
          {website && <Field label="Link" value={website.url} onChange={v => set(x => { (x.website as { url: string }).url = v })} />}
          {typeof it.level === 'number' && (
            <Field label="Level (0-5)" value={String(it.level)} type="number"
              onChange={v => set(x => { x.level = Math.max(0, Math.min(5, Number(v) || 0)) })} />
          )}
        </div>
        {Array.isArray(it.keywords) && (
          <Keywords words={it.keywords as string[]} onChange={words => set(x => { x.keywords = words })} />
        )}
        {typeof it.description === 'string' && (
          <RichText html={it.description} onChange={html => set(x => { x.description = html })} rows={6} />
        )}
      </CollapsibleContent>
    </Collapsible>
  )
}

// Keeps what you typed (a comma, a space) while the item gets the split list.
function Keywords({ words, onChange }: { words: string[]; onChange: (words: string[]) => void }) {
  const [text, setText] = useState(() => words.join(', '))
  return <Field label="Keywords (comma-separated)" value={text}
    onChange={v => { setText(v); onChange(v.split(',').map(s => s.trim()).filter(Boolean)) }} />
}

// Keeps the original HTML until you actually change the text.
function RichText({ html, onChange, rows }: { html: string; onChange: (html: string) => void; rows: number }) {
  const [text, setText] = useState(() => htmlToText(html))
  return (
    <label className="flex flex-col gap-1">
      <span className="text-xs text-muted-foreground">Text: blank line between paragraphs, “- ” for bullets</span>
      <Textarea value={text} rows={rows} className="text-base leading-relaxed md:text-sm"
        onChange={e => { setText(e.target.value); onChange(textToHtml(e.target.value)) }} />
    </label>
  )
}

function Field({ label, value, onChange, type }: { label: string; value: string; onChange: (v: string) => void; type?: string }) {
  return (
    <label className="flex min-w-0 flex-col gap-1">
      <span className="text-xs text-muted-foreground">{label}</span>
      <Input value={value} type={type} onChange={e => onChange(e.target.value)} />
    </label>
  )
}

function Block({ title, children, hidden, onHide, actions, defaultOpen }: {
  title: string; children: ReactNode; hidden?: boolean; onHide?: () => void; actions?: ReactNode; defaultOpen?: boolean
}) {
  return (
    <Collapsible defaultOpen={defaultOpen} className={cn('rounded-xl border', hidden && 'opacity-60')}>
      <div className="flex items-center gap-1 px-3 py-1.5">
        <CollapsibleTrigger className="group flex flex-1 items-center gap-1 py-1 text-left text-sm font-medium">
          <ChevronDownIcon className="size-4 transition-transform group-data-[state=open]:rotate-180" />{title}
          {hidden && <span className="text-xs font-normal text-muted-foreground">(hidden)</span>}
        </CollapsibleTrigger>
        {actions}
        {onHide && (
          <Button size="icon-sm" variant="ghost" aria-label={hidden ? 'Show section' : 'Hide section'} onClick={onHide}>
            {hidden ? <EyeOffIcon /> : <EyeIcon />}</Button>
        )}
      </div>
      <CollapsibleContent className="flex flex-col gap-2 border-t p-3">{children}</CollapsibleContent>
    </Collapsible>
  )
}
