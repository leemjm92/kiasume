// The triage list. Click (or j/k) selects; on touch screens a row can be swiped:
// right = interested, left = not interested.
import { useEffect, useRef, useState } from 'react'
import { cn } from '@/lib/utils'
import { daysUntil, FIT_TONE, LABEL_TEXT, SOURCE_SHORT, type Label, type Posting } from '@/lib/types'

const SWIPE_PX = 90
const CLOSING_DAYS = 14  // show "Closes in N d" from this close; amber from a week
const NEW_DAYS = 7

// "Expired" once the closing date has passed, "Expiring today" on it, "Closes in 3 d" for postings
// closing soon, else "New" for ones posted this week.
function When({ p }: { p: Posting }) {
  const closes = p.closes ? daysUntil(p.closes) : null
  if (closes != null && closes < 0) {
    return <span className="shrink-0 rounded-md bg-muted px-1.5 py-0.5 text-[0.7rem] text-muted-foreground"
      title={`Closed ${p.closes}`}>Expired</span>
  }
  if (closes != null && closes >= 0 && closes <= CLOSING_DAYS) {
    return (
      <span className={cn('tabular shrink-0 rounded-md px-1.5 py-0.5 text-[0.7rem]',
        closes <= 7 ? 'bg-unsure/15 text-unsure-foreground dark:text-unsure' : 'bg-muted text-muted-foreground')}
        title={`Closes ${p.closes}`}>
        {closes === 0 ? 'Expiring today' : `Closes in ${closes} d`}
      </span>
    )
  }
  const posted = p.posted_at ?? p.first_seen
  if (-daysUntil(posted) < NEW_DAYS) {
    return <span className="shrink-0 rounded-md bg-sure/10 px-1.5 py-0.5 text-[0.7rem] text-sure" title={`Posted ${posted.slice(0, 10)}`}>New</span>
  }
  return null
}

export function Queue({ items, selected, onSelect, onMark }: {
  items: Posting[]; selected: string | null; onSelect: (id: string) => void; onMark: (id: string, label: Label) => void
}) {
  return (
    <ul className="divide-y">
      {items.map(p => <Row key={p.id} p={p} active={p.id === selected} onSelect={onSelect} onMark={onMark} />)}
    </ul>
  )
}

function Row({ p, active, onSelect, onMark }: {
  p: Posting; active: boolean; onSelect: (id: string) => void; onMark: (id: string, label: Label) => void
}) {
  const [dx, setDx] = useState(0)
  const li = useRef<HTMLLIElement>(null)
  // Only on becoming the selected row: progress and status updates re-render the list while you scroll it.
  useEffect(() => { if (active) li.current?.scrollIntoView({ block: 'nearest' }) }, [active])
  const start = useRef<{ x: number; y: number; swiping: boolean } | null>(null)

  function down(e: React.PointerEvent) {
    if (e.pointerType !== 'touch') return
    start.current = { x: e.clientX, y: e.clientY, swiping: false }
  }
  function move(e: React.PointerEvent) {
    const s = start.current
    if (!s) return
    const x = e.clientX - s.x, y = e.clientY - s.y
    if (!s.swiping && Math.abs(x) > 12 && Math.abs(x) > Math.abs(y) * 1.5) s.swiping = true
    if (s.swiping) setDx(x)
  }
  function up() {
    const s = start.current
    start.current = null
    if (s?.swiping && Math.abs(dx) >= SWIPE_PX) onMark(p.id, dx > 0 ? 'interested' : 'not_interested')
    setDx(0)
  }

  const hint = dx > 30 ? 'Interested' : dx < -30 ? 'Not interested' : null
  return (
    <li className="relative overflow-hidden" ref={li}>
      {hint && (
        <div className={cn('absolute inset-0 flex items-center px-5 text-sm font-medium',
          dx > 0 ? 'justify-start bg-sure/15 text-sure' : 'justify-end bg-muted text-muted-foreground')}>{hint}</div>
      )}
      <button type="button" onClick={() => onSelect(p.id)}
        onPointerDown={down} onPointerMove={move} onPointerUp={up} onPointerCancel={up}
        style={dx ? { transform: `translateX(${dx}px)` } : undefined}
        className={cn('relative flex w-full touch-pan-y items-start gap-3 bg-card px-4 py-3 text-left transition-colors',
          !dx && 'transition-transform', active ? 'bg-accent' : 'hover:bg-accent/50')}>
        <span className={cn('tabular mt-0.5 flex h-7 w-10 shrink-0 items-center justify-center rounded-md text-sm font-medium', FIT_TONE[p.fit])}>
          {p.score}
        </span>
        <span className="min-w-0 flex-1">
          <span className="block text-sm font-medium leading-snug wrap-anywhere">{p.title}</span>
          <span className="block truncate text-xs text-muted-foreground">
            {p.company ?? '?'} · {SOURCE_SHORT[p.source] ?? p.source}{p.salary ? ` · ${p.salary}` : ''}
          </span>
        </span>
        <span className="flex shrink-0 flex-col items-end gap-1">
          <When p={p} />
          {p.label && (
            <span className={cn('shrink-0 rounded-md px-1.5 py-0.5 text-[0.7rem]',
              p.label === 'applied' ? 'bg-pass/15 text-pass' : p.label === 'interested' ? 'bg-sure/10 text-sure'
                : p.label === 'considering' ? 'bg-unsure/15 text-unsure-foreground dark:text-unsure'
                  : 'bg-muted text-muted-foreground')}>
              {LABEL_TEXT[p.label]}
            </span>
          )}
        </span>
      </button>
    </li>
  )
}
