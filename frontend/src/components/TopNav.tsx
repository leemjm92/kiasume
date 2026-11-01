// The two top-level views: postings to triage (/) and your applications after applying (/applications).
import { navigate, usePath } from '@/lib/nav'
import { cn } from '@/lib/utils'

const VIEWS = [{ path: '/', text: 'Jobs' }, { path: '/applications', text: 'Applications' }]

export function TopNav() {
  const path = usePath()
  return (
    <nav className="flex items-baseline gap-4" aria-label="Views">
      {VIEWS.map(v => (
        <a key={v.path} href={v.path} aria-current={path === v.path ? 'page' : undefined}
          onClick={e => { e.preventDefault(); navigate(v.path) }}
          className={cn('font-display text-3xl leading-none sm:text-4xl',
            path === v.path ? 'text-foreground' : 'text-muted-foreground/70 hover:text-foreground')}>
          {v.text}
        </a>
      ))}
    </nav>
  )
}
