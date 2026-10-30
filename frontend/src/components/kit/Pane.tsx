import type { ReactNode } from 'react'
import { cn } from '@/lib/utils'

/** A main workspace surface (white, hairline border, rounded-xl). Optional header row with title + actions. */
export function Pane({ title, actions, children, className, bodyClassName }: {
  title?: ReactNode; actions?: ReactNode; children: ReactNode; className?: string; bodyClassName?: string
}) {
  return (
    <section className={cn('flex min-h-0 min-w-0 flex-col rounded-xl border bg-card text-card-foreground shadow-xs', className)}>
      {(title || actions) && (
        <div className="flex min-h-12 items-center justify-between gap-2 border-b px-4 py-2">
          <div className="min-w-0 truncate text-sm font-medium">{title}</div>
          {actions && <div className="flex shrink-0 items-center gap-1.5">{actions}</div>}
        </div>
      )}
      <div className={cn('min-h-0 flex-1', bodyClassName ?? 'p-4')}>{children}</div>
    </section>
  )
}
