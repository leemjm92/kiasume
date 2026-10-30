// Picks the screen from the URL: /apply/<id> is a posting's application, anything else the triage list.
import App from './App'
import { ApplicationPage } from '@/components/ApplicationPage'
import { applyId, usePath } from '@/lib/nav'

export function Root() {
  const id = applyId(usePath())
  return id ? <ApplicationPage key={id} id={id} /> : <App />
}
