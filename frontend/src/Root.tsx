// Picks the screen: a setup link, the profile picker when nobody is logged in, onboarding for a new
// profile, then /settings, /applications (the tracker), /apply/<id> (a posting's application) or the
// triage list.
import { TriangleAlertIcon } from 'lucide-react'
import App from './App'
import { ApplicationPage } from '@/components/ApplicationPage'
import { ApplicationsPage } from '@/components/Applications'
import { Home, Setup } from '@/components/Auth'
import { EmptyHint } from '@/components/kit'
import { Onboarding } from '@/components/Onboarding'
import { SettingsPage } from '@/components/Settings'
import { useMe } from '@/lib/auth'
import { applyId, usePath } from '@/lib/nav'

export function Root() {
  const path = usePath()
  const me = useMe()
  const setup = path.match(/^\/setup\/([\w-]+)$/)
  if (setup) return <Setup token={setup[1]} />
  if (me.error && me.data === undefined) return <EmptyHint icon={TriangleAlertIcon} title="Couldn’t reach the server" description={String(me.error)} />
  if (me.data === undefined) return null
  if (me.data === null) return <Home />
  if (!me.data.onboarded) return <Onboarding me={me.data} />
  if (path === '/settings') return <SettingsPage me={me.data} />
  if (path === '/applications') return <ApplicationsPage me={me.data} />
  const id = applyId(path)
  return id ? <ApplicationPage key={id} id={id} me={me.data} /> : <App me={me.data} />
}
