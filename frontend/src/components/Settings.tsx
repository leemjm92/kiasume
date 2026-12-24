// Your profile (what the ranking reads), what you search for, your password; for the admin also
// the list of profiles and one-time setup links for new ones.
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { CopyIcon, LinkIcon, SaveIcon, TriangleAlertIcon } from 'lucide-react'
import { useState, type FormEvent } from 'react'
import { copyText } from '@/components/ApplicationPanel'
import { EditConflict } from '@/components/EditConflict'
import { EmptyHint } from '@/components/kit'
import { PageFrame } from '@/components/PageFrame'
import { SearchFields, type SearchSettings } from '@/components/SearchSetup'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import { Textarea } from '@/components/ui/textarea'
import { useAction, useEdits } from '@/hooks/use-edits'
import { api, errorMessage } from '@/lib/api'
import type { Me } from '@/lib/auth'
import { toast } from '@/lib/toast'

type Settings = SearchSettings & {
  profile: string; is_admin: boolean
  config?: { mcf: string[]; workday?: string[]; linkedin: string[]; title_exclude: string[] }  // admin searching from config.toml
}

export function SettingsPage({ me }: { me: Me }) {
  const q = useQuery({ queryKey: ['settings'], queryFn: () => api<Settings>('/api/me/settings') })
  return (
    <PageFrame me={me} title="Settings" className="wrap-anywhere">
      {/* Forms read best narrow: the frame (and its header) stays full width, the sections don't. */}
      <div className="flex w-full max-w-4xl flex-col gap-6">
        <h2 className="text-lg font-medium">Settings · {me.name}</h2>
        {!q.data ? q.error ? <EmptyHint icon={TriangleAlertIcon} title="Couldn’t load your settings" description={String(q.error)} />
          : <Skeleton className="h-96" /> : <>
          <NameSection name={me.name} />
          <ProfileSection text={q.data.profile} />
          {q.data.config ? <ConfigSearch c={q.data.config} /> : <SearchSection s={q.data} />}
          {!me.is_admin && <PasswordSection />}
          {me.is_admin && <UsersSection />}
        </>}
      </div>
    </PageFrame>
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

const sameText = (a: string, b: string) => a.trim() === b.trim()

function NameSection({ name }: { name: string }) {
  const qc = useQueryClient()
  const { value, setValue, dirty, saved } = useEdits(name, sameText)
  const [saving, run] = useAction()
  const save = () => run(async () => {
    await api('/api/me/settings', { name: value })
    saved(value)
    void qc.invalidateQueries({ queryKey: ['me'] })
    toast('Name saved', 'success')
  })
  return (
    <Section title="Your name" hint="Shown in the app and on the profile picker. Your profile id stays the same.">
      <form className="flex gap-2" onSubmit={e => { e.preventDefault(); void save() }}>
        <Input value={value} onChange={e => setValue(e.target.value)} className="max-w-xs" aria-label="Your name" autoComplete="name" />
        <Button size="sm" type="submit" disabled={!dirty || !value.trim() || saving}><SaveIcon />Save</Button>
      </form>
    </Section>
  )
}

function ProfileSection({ text }: { text: string }) {
  const qc = useQueryClient()
  const { value, setValue, dirty, conflict, saved, reload } = useEdits(text, sameText)
  const [saving, run] = useAction()
  const save = () => run(async () => {
    await api('/api/me/settings', { profile: value })
    saved(value)
    void qc.invalidateQueries({ queryKey: ['settings'] })
    toast('Profile saved; it applies to postings ranked from now on', 'success')
  })
  return (
    <Section title="Your profile" hint="What the ranking reads for every posting: background, what you want, what to rate down.">
      <Textarea aria-label="Your profile" value={value} onChange={e => setValue(e.target.value)} rows={18}
        className="max-h-[70dvh] font-mono text-base leading-relaxed md:text-xs lg:max-h-none" />
      <div className="flex flex-wrap items-center gap-2">
        <Button size="sm" disabled={!dirty || !value.trim() || saving} onClick={() => void save()}><SaveIcon />Save</Button>
        <EditConflict show={conflict} onReload={reload} />
      </div>
    </Section>
  )
}

const searchOf = (s: SearchSettings): SearchSettings => ({ queries: s.queries, title_include: s.title_include,
  title_exclude: s.title_exclude, companies: s.companies })
// `jobs` (open roles when the board was checked) is only shown, never stored.
const sameSearch = (a: SearchSettings, b: SearchSettings) => {
  const text = (s: SearchSettings) => JSON.stringify({ ...s, companies: s.companies.map(c => [c.name, c.ats, c.slug]) })
  return text(a) === text(b)
}

function SearchSection({ s }: { s: SearchSettings }) {
  const qc = useQueryClient()
  const { value, setValue, dirty, conflict, saved, reload } = useEdits(searchOf(s), sameSearch)
  const [saving, run] = useAction()
  const save = () => run(async () => {
    await api('/api/me/settings', value)
    saved(value)
    void qc.invalidateQueries({ queryKey: ['settings'] })
    toast('Saved; new search terms and boards are fetched on the next Fetch', 'success')
  })
  return (
    <Section title="What to search for" hint="Postings are shared: everyone’s search terms are fetched together, and each person only sees what their own title keywords keep.">
      <SearchFields s={value} onChange={setValue} />
      <div className="flex flex-wrap items-center gap-2">
        <Button size="sm" disabled={!dirty || saving} onClick={() => void save()}><SaveIcon />Save</Button>
        <EditConflict show={conflict} onReload={reload} />
      </div>
    </Section>
  )
}

function ConfigSearch({ c }: { c: NonNullable<Settings['config']> }) {
  const list = (xs: string[]) => <div className="flex flex-wrap gap-1.5">{xs.map(x => <Badge key={x} variant="secondary" className="font-normal">{x}</Badge>)}</div>
  return (
    <Section title="What you search for" hint="Yours live in config.toml (as before): edit them there.">
      <span className="text-xs text-muted-foreground">MyCareersFuture</span>{list(c.mcf)}
      <span className="text-xs text-muted-foreground">Public Service (Workday)</span>{list(c.workday ?? [])}
      <span className="text-xs text-muted-foreground">LinkedIn</span>{list(c.linkedin)}
    </Section>
  )
}

function PasswordSection() {
  const [current, setCurrent] = useState('')
  const [next, setNext] = useState('')
  const [error, setError] = useState('')
  async function submit(e: FormEvent) {
    e.preventDefault()
    setError('')
    try {
      await api('/api/me/password', { current, new: next }, { quiet: true, retries: 0 })
      toast('Password changed; other devices need to log in again', 'success')
      setCurrent(''); setNext('')
    } catch (err) { setError(errorMessage(err)) }
  }
  return (
    <Section title="Password">
      <form onSubmit={e => void submit(e)} className="flex flex-wrap items-center gap-2">
        <Input type="password" autoComplete="current-password" placeholder="Current" aria-label="Current password" className="w-48" value={current} onChange={e => setCurrent(e.target.value)} />
        <Input type="password" autoComplete="new-password" placeholder="New (8+ characters)" aria-label="New password" className="w-48" value={next} onChange={e => setNext(e.target.value)} />
        <Button type="submit" size="sm" disabled={!current || !next}>Change</Button>
        {error && <span className="text-sm text-fail">{error}</span>}
      </form>
    </Section>
  )
}

type UserRow = Me & { created_at: string; has_password: boolean }

function UsersSection() {
  const users = useQuery({ queryKey: ['admin-users'], queryFn: () => api<UserRow[]>('/api/admin/users') })
  const [link, setLink] = useState('')
  const [inviting, run] = useAction()
  const invite = () => run(async () => {
    const r = await api<{ path: string; days: number }>('/api/admin/invite', {})
    setLink(`${location.origin}${r.path}`)
  })
  return (
    <Section title="Profiles" hint="New profiles join with a one-time setup link (valid 7 days). People who forget their password can set a new one from the login screen.">
      <ul className="flex flex-col divide-y rounded-lg border text-sm">
        {users.data?.map(u => (
          <li key={u.id} className="flex items-center gap-2 px-3 py-2">
            <span className="flex-1">{u.name} <span className="text-xs text-muted-foreground">({u.id})</span></span>
            {u.is_admin && <Badge variant="outline">admin</Badge>}
            {!u.onboarded && <Badge variant="outline">setting up</Badge>}
          </li>
        ))}
      </ul>
      <div className="flex flex-wrap items-center gap-2">
        <Button size="sm" variant="outline" disabled={inviting} onClick={() => void invite()}><LinkIcon />New setup link</Button>
        {link && <>
          <code className="min-w-0 flex-1 truncate rounded bg-muted px-2 py-1 text-xs">{link}</code>
          <Button size="sm" variant="ghost" onClick={() => void copyText(link)}>
            <CopyIcon />Copy</Button>
        </>}
      </div>
    </Section>
  )
}
