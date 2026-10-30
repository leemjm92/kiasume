import type { ReactNode } from 'react'
import { cn } from '@/lib/utils'
import { InfoTip } from './InfoTip'

const TONE = { sure: 'text-sure', unsure: 'text-unsure', pass: 'text-pass', fail: 'text-fail' } as const

/** Compact inline stats separated by hairlines. */
export function StatRow({ children, className }: { children: ReactNode; className?: string }) {
  return <dl className={cn('flex flex-wrap items-stretch gap-y-2 divide-x divide-border', className)}>{children}</dl>
}

export function Stat({ label, value, hint, tone }: {
  label: string; value: ReactNode; hint?: ReactNode; tone?: 'sure' | 'unsure' | 'pass' | 'fail'
}) {
  return (
    <div className="flex flex-col gap-0.5 px-4 first:pl-0 last:pr-0">
      <dd className={cn('tabular text-xl font-medium leading-tight', tone && TONE[tone])}>{value}</dd>
      <dt className="flex items-center gap-1 text-xs text-muted-foreground">{label}{hint && <InfoTip>{hint}</InfoTip>}</dt>
    </div>
  )
}
