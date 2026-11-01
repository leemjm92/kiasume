import { InfoIcon } from 'lucide-react'
import type { ReactNode } from 'react'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
import { cn } from '@/lib/utils'

/** Small ⓘ that reveals a short explanation on hover/tap. Keep the content under ~25 words. */
export function InfoTip({ children, className, label = 'More info' }: { children: ReactNode; className?: string; label?: string }) {
  return (
    <Popover>
      <PopoverTrigger asChild>
        <button type="button" aria-label={label}
          className={cn('relative inline-flex size-4 shrink-0 items-center after:absolute after:-inset-2 justify-center rounded-full text-muted-foreground/70 transition-colors hover:text-foreground', className)}>
          <InfoIcon className="size-3.5" />
        </button>
      </PopoverTrigger>
      <PopoverContent side="top" className="w-64 text-xs leading-relaxed text-muted-foreground">{children}</PopoverContent>
    </Popover>
  )
}
