// First visit of a new profile: upload the resume PDF, check what was read from it, answer a
// few questions, then review the drafted profile and search setup. Each step is saved on the
// server, so leaving and coming back resumes where you were.
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowLeftIcon, ArrowRightIcon, FileUpIcon, LogOutIcon, SparklesIcon, TriangleAlertIcon } from 'lucide-react'
import { useState } from 'react'
import { EmptyHint, JobProgress } from '@/components/kit'
import { ResumeEditor } from '@/components/ResumeEditor'
import { SearchFields, type SearchSettings } from '@/components/SearchSetup'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import { Textarea } from '@/components/ui/textarea'
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group'
import { useAction } from '@/hooks/use-edits'
import { useIsDesktop } from '@/hooks/use-media-query'
import { api, ApiError } from '@/lib/api'
import { logout, type Me } from '@/lib/auth'
import { useJob } from '@/lib/jobs'
import { mayLeave, useUnsaved } from '@/lib/nav'
import { toast } from '@/lib/toast'
import { cn } from '@/lib/utils'

type Settings = SearchSettings & { profile: string; has_resume: boolean }
type Suggestions = SearchSettings & { profile_md: string; notes: string; answers: Record<string, string> }
type Setup = { profile: string; search: SearchSettings }  // step 4, as edited
const STEPS = ['Resume', 'Check it', 'About you', 'Your setup']

const QUESTIONS: { key: string; label: string; placeholder: string; long?: boolean }[] = [
  { key: 'target_roles', label: 'Which roles do you want next?', placeholder: 'e.g. data analyst, business intelligence analyst' },
  { key: 'seniority', label: 'What level?', placeholder: 'e.g. mid-level, 4 years of experience; open to senior' },
  { key: 'salary_floor', label: 'Lowest monthly salary you’d take (SGD)?', placeholder: 'e.g. 6000' },
  { key: 'work_arrangement', label: 'Onsite, hybrid or remote?', placeholder: 'e.g. hybrid in Singapore; remote fine if APAC hours' },
  { key: 'industries', label: 'Industries or companies you’d like?', placeholder: 'e.g. e-commerce, fintech; Shopee, Grab' },
  { key: 'avoid', label: 'What should be rated down?', placeholder: 'e.g. pure sales, heavy travel, contract roles', long: true },
  { key: 'anything_else', label: 'Anything else?', placeholder: 'e.g. learning to code in Python; want a mentor', long: true },
]

export function Onboarding({ me }: { me: Me }) {
  const qc = useQueryClient()
  const settings = useQuery({ queryKey: ['settings'], queryFn: () => api<Settings>('/api/me/settings') })
  const suggestions = useQuery({ queryKey: ['suggestions'], retry: false, queryFn: async () => {
    try { return await api<Suggestions>('/api/onboarding/suggestions', undefined, { quiet: true, retries: 0 }) } catch (e) {
      if (e instanceof ApiError && e.status === 404) return null
      throw e
    }
  } })
  const [step, setStep] = useState<number | null>(null)
  // Kept here, so going back a step and forward again loses nothing.
  const [answers, setAnswers] = useState<Record<string, string> | null>(null)
  const [setup, setSetup] = useState<Setup | null>(null)
  useUnsaved(setup !== null || (answers !== null && !sameAnswers(answers, suggestions.data?.answers ?? {})))

  const failed = (!settings.data && settings.error) || (suggestions.data === undefined && suggestions.error)
  if (failed) return (
    <Frame me={me} step={0}>
      <EmptyHint icon={TriangleAlertIcon} title="Couldn’t load your setup" description={String(failed)}
        action={<Button size="sm" variant="outline" onClick={() => { void settings.refetch(); void suggestions.refetch() }}>Try again</Button>} />
    </Frame>
  )
  if (!settings.data || suggestions.data === undefined) return <Frame me={me} step={0}><Skeleton className="h-64" /></Frame>
  const current = step ?? (suggestions.data ? 3 : settings.data.has_resume ? 1 : 0)
  const go = (n: number) => setStep(n)
  const s = suggestions.data
  const uploaded = () => {
    void qc.invalidateQueries({ queryKey: ['settings'] })
    qc.removeQueries({ queryKey: ['resume', 'master'] })  // read from the PDF before this one
    go(1)
  }
  const suggested = async () => {
    await qc.invalidateQueries({ queryKey: ['suggestions'] })  // step 4 starts from the new ones
    setSetup(null)
    go(3)
  }

  return (
    <Frame me={me} step={current}>
      {current === 0 && <Upload onDone={uploaded} onKeep={settings.data.has_resume ? () => go(1) : undefined} />}
      {current === 1 && <Check onBack={() => go(0)} onNext={() => go(2)} />}
      {current === 2 && <Questions answers={answers ?? s?.answers ?? {}} onChange={setAnswers} onBack={() => go(1)}
        onDone={() => void suggested()} onKeep={s ? () => go(3) : undefined} />}
      {current === 3 && s && <Review notes={s.notes} onChange={fn => setSetup(v => fn(v ?? setupOf(s)))} setup={setup ?? setupOf(s)} onBack={() => go(2)} />}
    </Frame>
  )
}

const sameAnswers = (a: Record<string, string>, b: Record<string, string>) =>
  QUESTIONS.every(q => (a[q.key] ?? '').trim() === (b[q.key] ?? '').trim())

const setupOf = (s: Suggestions): Setup => ({ profile: s.profile_md, search: { queries: s.queries,
  title_include: s.title_include, title_exclude: s.title_exclude, companies: s.companies } })

function Frame({ me, step, children }: { me: Me; step: number; children: React.ReactNode }) {
  const qc = useQueryClient()
  return (
    <div className="mx-auto flex min-h-full w-full max-w-[1500px] flex-col gap-5 px-4 pb-10 pt-4 sm:px-6">
      <header className="flex flex-wrap items-center gap-3">
        <h1 className="font-display text-3xl leading-none">Welcome, {me.name.split(' ')[0]}</h1>
        {/* Narrow screens: the steps get their own row, so Log out stays beside the greeting. */}
        <ol className="order-last flex w-full flex-wrap items-center gap-1 text-xs md:order-none md:w-auto">
          {STEPS.map((s, i) => (
            <li key={s} className={cn('rounded-full px-2.5 py-1', i === step ? 'bg-primary text-primary-foreground'
              : i < step ? 'bg-muted text-foreground' : 'text-muted-foreground')}>{i + 1}. {s}</li>
          ))}
        </ol>
        <Button variant="ghost" size="sm" className="ml-auto" onClick={() => { if (mayLeave()) void logout(qc) }}><LogOutIcon />Log out</Button>
      </header>
      {children}
    </div>
  )
}

function Upload({ onDone, onKeep }: { onDone: () => void; onKeep?: () => void }) {
  const job = useJob<{ type: string }>('parse', () => {}, snap => { if (snap.status === 'done') onDone() })
  const [name, setName] = useState('')

  async function pick(file: File | undefined) {
    if (!file) return
    if (file.size > 10 * 1024 * 1024) { toast('That PDF is over 10 MB'); return }
    setName(file.name)
    const bytes = new Uint8Array(await file.arrayBuffer())
    let bin = ''
    for (let i = 0; i < bytes.length; i += 0x8000) bin += String.fromCharCode(...bytes.subarray(i, i + 0x8000))
    job.start('/api/onboarding/resume', { pdf_base64: btoa(bin) }).catch(() => {})
  }

  return (
    <section className="flex max-w-xl flex-col gap-3">
      <p className="text-sm">Upload your resume as a PDF. Claude reads it into an editable resume (wording kept exactly as
        you wrote it); next you check it against the original.</p>
      <label className={cn('flex cursor-pointer flex-col items-center gap-2 rounded-xl border-2 border-dashed p-10 text-sm text-muted-foreground hover:bg-muted/40',
        job.running && 'pointer-events-none opacity-60')}>
        <FileUpIcon className="size-8" />{name || 'Choose a PDF'}
        <input type="file" accept="application/pdf" className="sr-only" onChange={e => {
          void pick(e.target.files?.[0])
          e.target.value = ''  // so the same file can be chosen again after a failure
        }} />
      </label>
      <JobProgress job={job} label="Reading your resume (about a minute)" />
      {onKeep && !job.running && <div><Button variant="outline" onClick={onKeep}>Keep the resume already read<ArrowRightIcon /></Button></div>}
    </section>
  )
}

function Check({ onBack, onNext }: { onBack: () => void; onNext: () => void }) {
  const isDesktop = useIsDesktop()
  const [view, setView] = useState<'pdf' | 'rendered'>('pdf')
  const [rev, setRev] = useState(0)
  const [dirty, setDirty] = useState(false)
  const leave = (go: () => void) => { if (!dirty || confirm('Leave without saving your resume edits? They will be lost.')) go() }
  const left = (
    <div className="flex min-h-0 flex-col gap-2">
      <ToggleGroup type="single" variant="outline" size="sm" value={view} onValueChange={v => v && setView(v as 'pdf' | 'rendered')} className="self-start">
        <ToggleGroupItem value="pdf">Your PDF</ToggleGroupItem>
        <ToggleGroupItem value="rendered">As read</ToggleGroupItem>
      </ToggleGroup>
      <iframe key={`${view}-${rev}`} title={view === 'pdf' ? 'Your PDF' : 'Resume as read'}
        src={view === 'pdf' ? '/api/onboarding/resume.pdf' : '/api/resume/html'}
        className={cn('w-full rounded-lg border bg-white', isDesktop ? 'h-[calc(100vh-12rem)]' : 'h-[70vh]')} />
    </div>
  )
  return (
    <section className="flex flex-col gap-4">
      <p className="text-sm">Compare what was read with your PDF and fix anything that’s off. Your drafts and resume PDFs use this version.</p>
      <div className={cn('grid gap-4', isDesktop && 'grid-cols-2')}>
        {left}
        <div className={cn(isDesktop && 'h-[calc(100vh-10rem)] overflow-auto pr-1')}>
          <ResumeEditor preview={false} onSaved={() => setRev(n => n + 1)} onDirty={setDirty} />
        </div>
      </div>
      <Nav onBack={() => leave(onBack)} next={<Button onClick={() => leave(onNext)}>Looks right<ArrowRightIcon /></Button>} />
    </section>
  )
}

function Questions({ answers, onChange, onBack, onDone, onKeep }: {
  answers: Record<string, string>; onChange: (a: Record<string, string>) => void
  onBack: () => void; onDone: () => void; onKeep?: () => void
}) {
  const job = useJob<{ type: string }>('suggest', () => {}, snap => { if (snap.status === 'done') onDone() })
  return (
    <section className="flex max-w-2xl flex-col gap-4">
      <p className="text-sm">A few questions, so the ranking knows what you want. Skip any you like.</p>
      {QUESTIONS.map(q => (
        <label key={q.key} className="flex flex-col gap-1.5 text-sm">
          {q.label}
          {q.long
            ? <Textarea rows={2} placeholder={q.placeholder} value={answers[q.key] ?? ''} onChange={e => onChange({ ...answers, [q.key]: e.target.value })} />
            : <Input placeholder={q.placeholder} value={answers[q.key] ?? ''} onChange={e => onChange({ ...answers, [q.key]: e.target.value })} />}
        </label>
      ))}
      <JobProgress job={job} label="Drafting your profile and search setup (1-2 min)" />
      <Nav onBack={onBack} next={<>
        <Button disabled={job.running} onClick={() => job.start('/api/onboarding/suggest', { answers }).catch(() => {})}>
          <SparklesIcon />Suggest my setup</Button>
        {onKeep && !job.running && <Button variant="outline" onClick={onKeep}>Keep the current setup<ArrowRightIcon /></Button>}
      </>} />
    </section>
  )
}

function Review({ notes, setup, onChange, onBack }: {
  notes: string; setup: Setup; onChange: (fn: (s: Setup) => Setup) => void; onBack: () => void
}) {
  const qc = useQueryClient()
  const { profile, search } = setup
  const [busy, run] = useAction()

  const finish = () => run(async () => {
    await api('/api/me/settings', { profile, ...search, onboarded: true })
    toast('All set. New postings for your searches arrive with the next Fetch; then press Rank.', 'success')
    void qc.invalidateQueries({ queryKey: ['settings'] })
    void qc.invalidateQueries({ queryKey: ['me'] })
  })

  return (
    <section className="grid gap-6 lg:grid-cols-2">
      <div className="flex flex-col gap-2">
        <span className="text-sm font-medium">Your profile</span>
        <span className="text-xs text-muted-foreground">This is what the ranking reads for every posting. Fix anything marked “(guess)”.</span>
        <Textarea aria-label="Your profile" value={profile} onChange={e => onChange(x => ({ ...x, profile: e.target.value }))} rows={28}
          className="max-h-[70dvh] font-mono text-base leading-relaxed md:text-xs lg:max-h-none" />
      </div>
      <div className="flex flex-col gap-5">
        {notes && <p className="rounded-lg bg-muted/60 p-3 text-sm">{notes}</p>}
        <SearchFields s={search} onChange={fn => onChange(x => ({ ...x, search: fn(x.search) }))} />
        <Nav onBack={onBack} next={<Button disabled={busy || !profile.trim() || !search.title_include.length} onClick={() => void finish()}>
          Finish<ArrowRightIcon /></Button>} />
        {!search.title_include.length && <p className="text-xs text-fail">Add at least one title keyword, or every posting would be ranked for you.</p>}
      </div>
    </section>
  )
}

function Nav({ onBack, next }: { onBack: () => void; next: React.ReactNode }) {
  return <div className="flex flex-wrap items-center gap-2"><Button variant="ghost" onClick={onBack}><ArrowLeftIcon />Back</Button>{next}</div>
}
