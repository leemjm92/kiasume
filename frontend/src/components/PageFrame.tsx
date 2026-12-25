// Every signed-in page: the same width, the Jobs / Applications switch, the page's actions, and the
// theme and profile buttons. Phones: the switch + theme/profile on the first row, the actions sharing
// the second. Wide screens use the extra width (up to 2400px) instead of centring a narrow column.
import { useQueryClient } from '@tanstack/react-query'
import { LogOutIcon, MoonIcon, SettingsIcon, SunIcon, UserRoundIcon } from 'lucide-react'
import type { ReactNode } from 'react'
import { TopNav } from '@/components/TopNav'
import { Button } from '@/components/ui/button'
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel, DropdownMenuSeparator, DropdownMenuTrigger } from '@/components/ui/dropdown-menu'
import { useTheme } from '@/hooks/use-theme'
import { logout, type Me } from '@/lib/auth'
import { mayLeave, navigate } from '@/lib/nav'
import { cn } from '@/lib/utils'

export function PageFrame({ me, title, actions, children, className }: {
  me: Me; title: string; actions?: ReactNode; children: ReactNode; className?: string
}) {
  const qc = useQueryClient()
  const { theme, toggle } = useTheme()
  return (
    <div className={cn('mx-auto flex min-h-full w-full min-w-0 max-w-[2400px] flex-col gap-4 px-4 pb-6 pt-4 sm:px-6 2xl:px-8', className)}>
      <header className="flex flex-wrap items-center gap-3">
        <h1 className="sr-only">{title}</h1>
        <TopNav />
        {actions && (
          <div className="order-last grid w-full auto-cols-fr grid-flow-col gap-2 sm:order-none sm:ml-auto sm:flex sm:w-auto">
            {actions}
          </div>
        )}
        <div className={cn('ml-auto flex items-center gap-1', actions && 'sm:ml-0')}>
          <Button variant="ghost" size="icon-lg" onClick={toggle} aria-label={theme === 'dark' ? 'Light theme' : 'Dark theme'}>
            {theme === 'dark' ? <SunIcon /> : <MoonIcon />}
          </Button>
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button variant="ghost" size="icon-lg" aria-label={`Signed in as ${me.name}`}><UserRoundIcon /></Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end">
              <DropdownMenuLabel>{me.name}</DropdownMenuLabel>
              <DropdownMenuSeparator />
              <DropdownMenuItem onSelect={() => navigate('/settings')}><SettingsIcon />Settings</DropdownMenuItem>
              <DropdownMenuItem onSelect={() => { if (mayLeave()) void logout(qc) }}><LogOutIcon />Switch profile</DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
      </header>
      {children}
    </div>
  )
}
