// Home page (pick a profile, enter its password; "forgot password" for non-admin profiles) and
// the setup page a one-time link from the admin opens (/setup/<token>).
import { useQuery } from '@tanstack/react-query'
import { ArrowLeftIcon, KeyRoundIcon, TriangleAlertIcon, UserRoundIcon } from 'lucide-react'
import { useState, type FormEvent } from 'react'
import { EmptyHint } from '@/components/kit'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import { api, errorMessage } from '@/lib/api'
import { useSignedIn, type Me, type Profile } from '@/lib/auth'
import { navigate } from '@/lib/nav'

function Shell({ children }: { children: React.ReactNode }) {
  return (
    <div className="mx-auto flex min-h-full w-full max-w-md flex-col gap-6 px-5 pb-10 pt-16">
      <h1 className="font-display text-4xl leading-none">Jobs</h1>
      {children}
    </div>
  )
}

function LoadError({ error, retry }: { error: Error; retry: () => void }) {
  return <Shell><EmptyHint icon={TriangleAlertIcon} title="Couldn’t load this page" description={errorMessage(error)}
    action={<Button variant="outline" onClick={retry}>Try again</Button>} /></Shell>
}

export function Home() {
  const profiles = useQuery({ queryKey: ['profiles'], queryFn: () => api<Profile[]>('/api/auth/profiles') })
  const [picked, setPicked] = useState<Profile | null>(null)
  if (profiles.error && !profiles.data) return <LoadError error={profiles.error} retry={() => void profiles.refetch()} />
  if (!profiles.data) return <Shell><Skeleton className="h-32" /></Shell>
  const ready = profiles.data.filter(p => p.has_password)
  if (picked) return <Shell><Login p={picked} back={() => setPicked(null)} /></Shell>
  return (
    <Shell>
      <p className="text-sm text-muted-foreground">Who’s looking?</p>
      {ready.length ? (
        <div className="grid grid-cols-2 gap-3">
          {ready.map(p => (
            <button key={p.id} onClick={() => setPicked(p)}
              className="flex flex-col items-center gap-2 rounded-xl border bg-card p-5 text-sm shadow-xs hover:bg-muted/50">
              <UserRoundIcon className="size-8 text-muted-foreground" />{p.name}
            </button>
          ))}
        </div>
      ) : <EmptyHint icon={KeyRoundIcon} title="No profile has a password yet"
            description="On the host machine: uv run kiasume user passwd" />}
    </Shell>
  )
}

function Login({ p, back }: { p: Profile; back: () => void }) {
  const signedIn = useSignedIn()
  const [password, setPassword] = useState('')
  const [again, setAgain] = useState('')
  const [forgot, setForgot] = useState(false)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  async function submit(e: FormEvent) {
    e.preventDefault()
    if (forgot && password !== again) { setError('The passwords differ'); return }
    setBusy(true); setError('')
    try {
      signedIn(await api<Me>(forgot ? '/api/auth/reset' : '/api/auth/login', { id: p.id, password }, { quiet: true, retries: 0 }))
    } catch (err) { setError(errorMessage(err)) } finally { setBusy(false) }
  }

  return (
    <form onSubmit={e => void submit(e)} className="flex flex-col gap-3">
      <Button type="button" variant="ghost" size="sm" className="self-start" onClick={back}><ArrowLeftIcon />Profiles</Button>
      <p className="text-lg font-medium">{p.name}</p>
      {forgot && <p className="text-sm text-muted-foreground">Choose a new password (at least 8 characters). Your data stays.</p>}
      <Input type="password" autoFocus autoComplete={forgot ? 'new-password' : 'current-password'} placeholder={forgot ? 'New password' : 'Password'}
        value={password} onChange={e => setPassword(e.target.value)} />
      {forgot && <Input type="password" autoComplete="new-password" placeholder="New password again" value={again} onChange={e => setAgain(e.target.value)} />}
      {error && <p className="text-sm text-fail">{error}</p>}
      <Button type="submit" disabled={busy || !password}>{forgot ? 'Set password and continue' : 'Continue'}</Button>
      {p.is_admin
        ? <p className="text-xs text-muted-foreground">Forgot it? On the host machine: <code>uv run kiasume user passwd {p.id}</code></p>
        : <button type="button" className="self-start text-xs text-muted-foreground underline" onClick={() => { setForgot(f => !f); setError('') }}>
            {forgot ? 'I remember it' : 'Forgot password?'}</button>}
    </form>
  )
}

export function Setup({ token }: { token: string }) {
  const signedIn = useSignedIn()
  const invite = useQuery({ queryKey: ['invite', token], queryFn: () => api<{ valid: boolean }>(`/api/auth/invite?token=${encodeURIComponent(token)}`) })
  const [name, setName] = useState('')
  const [password, setPassword] = useState('')
  const [again, setAgain] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  async function submit(e: FormEvent) {
    e.preventDefault()
    if (password !== again) { setError('The passwords differ'); return }
    setBusy(true); setError('')
    try {
      const me = await api<Me>('/api/auth/setup', { token, name, password }, { quiet: true, retries: 0 })
      navigate('/')
      signedIn(me)
    } catch (err) { setError(errorMessage(err)) } finally { setBusy(false) }
  }

  if (invite.error && !invite.data) return <LoadError error={invite.error} retry={() => void invite.refetch()} />
  if (!invite.data) return <Shell><Skeleton className="h-32" /></Shell>
  if (!invite.data.valid) return <Shell><EmptyHint icon={KeyRoundIcon} title="This setup link was used or has expired" description="Ask for a new one." /></Shell>
  return (
    <Shell>
      <form onSubmit={e => void submit(e)} className="flex flex-col gap-3">
        <p className="text-lg font-medium">Create your profile</p>
        <p className="text-sm text-muted-foreground">Next you’ll upload your resume, check what was read from it, and pick what to search for.</p>
        <Input autoFocus placeholder="Your name" value={name} onChange={e => setName(e.target.value)} />
        <Input type="password" autoComplete="new-password" placeholder="Password (at least 8 characters)" value={password} onChange={e => setPassword(e.target.value)} />
        <Input type="password" autoComplete="new-password" placeholder="Password again" value={again} onChange={e => setAgain(e.target.value)} />
        {error && <p className="text-sm text-fail">{error}</p>}
        <Button type="submit" disabled={busy || !name.trim() || !password}>Create profile</Button>
      </form>
    </Shell>
  )
}
