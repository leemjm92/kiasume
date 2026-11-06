// Your profile (what the ranking reads), what you search for, your password; for the admin also
// the list of profiles and one-time setup links for new ones.
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { CopyIcon, LinkIcon, SaveIcon } from 'lucide-react'
import { useState, type FormEvent } from 'react'
import { PageFrame } from '@/components/PageFrame'
import { SearchFields, type SearchSettings } from '@/components/SearchSetup'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import { Textarea } from '@/components/ui/textarea'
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
    <PageFrame me={me} title="Settings">
      {/* Forms read best narrow: the frame (and its header) stays full width, the sections don't. */}
      <div className="flex w-full max-w-4xl flex-col gap-6">
        <h2 className="text-lg font-medium">Settings · {me.name}</h2>
        {!q.data ? <Skeleton className="h-96" /> : <>
          <NameSection key={me.name} name={me.name} />
          <ProfileSection key={q.data.profile} text={q.data.profile} />
          {q.data.config ? <ConfigSearch c={q.data.config} /> : <SearchSection key={JSON.stringify(q.data.queries)} s={q.data} />}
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

function NameSection({ name }: { name: string }) {
  const qc = useQueryClient()
  const [value, setValue] = useState(name)
  async function save(e: FormEvent) {
    e.preventDefault()
    await api('/api/me/settings', { name: value })
    void qc.invalidateQueries({ queryKey: ['me'] })
    toast('Name saved', 'success')
  }
  return (
    <Section title="Your name" hint="Shown in the app and on the profile picker. Your profile id stays the same.">
      <form className="flex gap-2" onSubmit={e => void save(e)}>
        <Input value={value} onChange={e => setValue(e.target.value)} className="max-w-xs" autoComplete="name" />
        <Button size="sm" type="submit" disabled={value.trim() === name || !value.trim()}><SaveIcon />Save</Button>
      </form>
    </Section>
  )
}

function ProfileSection({ text }: { text: string }) {
  const qc = useQueryClient()
  const [value, setValue] = useState(text)
  async function save() {
    await api('/api/me/settings', { profile: value })
    void qc.invalidateQueries({ queryKey: ['settings'] })
    toast('Profile saved; it applies to postings ranked from now on', 'success')
  }
  return (
    <Section title="Your profile" hint="What the ranking reads for every posting: background, what you want, what to rate down.">
      <Textarea value={value} onChange={e => setValue(e.target.value)} rows={18}
        className="max-h-[70dvh] font-mono text-base leading-relaxed md:text-xs lg:max-h-none" />
      <div><Button size="sm" disabled={value === text || !value.trim()} onClick={() => void save()}><SaveIcon />Save</Button></div>
    </Section>
  )
}

function SearchSection({ s }: { s: SearchSettings }) {
  const qc = useQueryClient()
  const [value, setValue] = useState<SearchSettings>({ queries: s.queries, title_include: s.title_include,
    title_exclude: s.title_exclude, companies: s.companies })
  const dirty = JSON.stringify(value) !== JSON.stringify({ queries: s.queries, title_include: s.title_include,
    title_exclude: s.title_exclude, companies: s.companies })
  async function save() {
    await api('/api/me/settings', value)
    void qc.invalidateQueries({ queryKey: ['settings'] })
    toast('Saved; new search terms and boards are fetched on the next Fetch', 'success')
  }
  return (
    <Section title="What to search for" hint="Postings are shared: everyone’s search terms are fetched together, and each person only sees what their own title keywords keep.">
      <SearchFields s={value} onChange={setValue} />
      <div><Button size="sm" disabled={!dirty} onClick={() => void save()}><SaveIcon />Save</Button></div>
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
        <Input type="password" autoComplete="current-password" placeholder="Current" className="w-48" value={current} onChange={e => setCurrent(e.target.value)} />
        <Input type="password" autoComplete="new-password" placeholder="New (8+ characters)" className="w-48" value={next} onChange={e => setNext(e.target.value)} />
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
  async function invite() {
    const r = await api<{ path: string; days: number }>('/api/admin/invite', {})
    setLink(`${location.origin}${r.path}`)
  }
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
        <Button size="sm" variant="outline" onClick={() => void invite()}><LinkIcon />New setup link</Button>
        {link && <>
          <code className="min-w-0 flex-1 truncate rounded bg-muted px-2 py-1 text-xs">{link}</code>
          <Button size="sm" variant="ghost" onClick={() => void navigator.clipboard.writeText(link).then(() => toast('Copied', 'success'))}>
            <CopyIcon />Copy</Button>
        </>}
      </div>
    </Section>
  )
}
