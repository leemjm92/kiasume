// The filters above the queue, each with a small label. What narrows the list (fit, role type,
// employer, source, work mode, posted, deadline) on the first row, how it is shown (which postings, sort,
// search) on the second. A filter changed from its default is tinted, so it is clear what is hiding
// postings. Phones: fit and search stay out, the rest open from "Filters".
import { ChevronDownIcon, SearchIcon, SlidersHorizontalIcon, SquareCheckIcon, SquareIcon } from 'lucide-react'
import { useState, type ReactNode } from 'react'
import { InfoTip } from '@/components/kit'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group'
import { useMediaQuery } from '@/hooks/use-media-query'
import { cn } from '@/lib/utils'
import { DEADLINES, EMPLOYERS, FIT_LABEL, POSTED, REMOTE, ROLE_TEXT, SORTS, SOURCES, VIEWS, type Facets, type Filters, type Fit } from '@/lib/types'

const FITS: Fit[] = ['strong', 'maybe', 'weak', 'no']  // every ranked posting has one, so all four = no fit filter
const ACTIVE = 'border-sure/40 bg-sure/8 text-sure dark:bg-sure/15'

export function FilterBar({ f, onChange, defaults, facets }: {
  f: Filters; onChange: (f: Filters) => void; defaults: Filters; facets: Facets | undefined
}) {
  const wide = useMediaQuery('(min-width: 640px)')
  const [open, setOpen] = useState(false)
  const set = (patch: Partial<Filters>) => onChange({ ...f, ...patch })
  const fits = f.fit.length ? f.fit : FITS  // none ticked (older saved filters) shows everything, so draw it that way
  const pick = (key: 'employer' | 'source' | 'remote' | 'days' | 'deadline' | 'view' | 'sort', items: { value: string; text: string }[],
                label: string, tint = true) => (
    <Field label={label}>
      <Select value={f[key]} onValueChange={v => set({ [key]: v })}>
        <SelectTrigger aria-label={label} className={cn('h-9 min-w-28 bg-background data-[size=default]:h-9', tint && f[key] !== defaults[key] && ACTIVE)}>
          <SelectValue />
        </SelectTrigger>
        <SelectContent position="popper">
          {items.map(i => <SelectItem key={i.value} value={i.value}>{i.text}</SelectItem>)}
        </SelectContent>
      </Select>
    </Field>
  )
  // Narrowing filters that are not the fit (which always shows): counted on the phone's Filters button.
  const changed = (['employer', 'source', 'remote', 'days', 'deadline', 'view'] as const).filter(k => f[k] !== defaults[k]).length
    + (f.roles.length ? 1 : 0)

  const fit = (
    <Field label="Fit" className="max-sm:w-full"
      info={<div className="flex flex-col gap-1.5">
        <p>How well the posting matches your profile, scored by Haiku out of 100:</p>
        <ul className="flex flex-col gap-0.5">
          <li><b className="text-foreground">Strong</b> 75-100: apply</li>
          <li><b className="text-foreground">Maybe</b> 50-74: worth a look</li>
          <li><b className="text-foreground">Weak</b> 25-49: only if little else</li>
          <li><b className="text-foreground">No</b> below 25</li>
        </ul>
      </div>}
      aside={fits.length < FITS.length && (
        <button type="button" onClick={() => set({ fit: FITS })} className="text-xs text-sure hover:underline">Show all</button>
      )}>
      <ToggleGroup type="multiple" variant="outline" size="sm" spacing={0} value={fits} className="max-sm:w-full"
        onValueChange={v => { if (v.length) set({ fit: v as Fit[] }) }} aria-label="Fit">
        {FITS.map(k => (
          <ToggleGroupItem key={k} value={k} className="h-9 px-2.5 max-sm:flex-1 sm:px-3">
            <SquareCheckIcon className="hidden group-data-[state=on]/toggle:block" />
            <SquareIcon className="group-data-[state=on]/toggle:hidden" />
            {FIT_LABEL[k]}{facets?.fit[k] != null && <span className="tabular hidden opacity-70 sm:inline"> {facets.fit[k]}</span>}
          </ToggleGroupItem>
        ))}
      </ToggleGroup>
    </Field>
  )
  const narrowing = <>
    <Field label="Role type"><Roles value={f.roles} counts={facets?.role} onChange={roles => set({ roles })} /></Field>
    {pick('employer', EMPLOYERS, 'Employer')}
    {pick('source', SOURCES, 'Source')}
    {pick('remote', REMOTE, 'Work mode')}
    {pick('days', POSTED, 'Posted')}
    {pick('deadline', DEADLINES, 'Deadline')}
  </>
  const showing = <>
    {pick('view', VIEWS, 'Show')}
    {pick('sort', SORTS, 'Sort by', false)}
  </>
  const search = (
    <Field label="Search" className="min-w-48 flex-1">
      <div className="relative">
        <SearchIcon className="pointer-events-none absolute left-2.5 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
        <Input value={f.q} onChange={e => set({ q: e.target.value })} placeholder="Title or company"
          className={cn('h-9 bg-background pl-8', f.q.trim() && ACTIVE)} />
      </div>
    </Field>
  )

  if (wide) {
    return (
      <div className="flex flex-col gap-3">
        <div className="flex flex-wrap items-end gap-x-4 gap-y-3">{fit}{narrowing}</div>
        <div className="flex flex-wrap items-end gap-x-4 gap-y-3">{showing}{search}</div>
      </div>
    )
  }
  return (
    <div className="flex flex-col gap-3">
      {fit}
      <div className="flex items-end gap-2">
        {search}
        <Button variant="outline" size="lg" aria-expanded={open} onClick={() => setOpen(!open)}
          className={cn('h-9 bg-background', changed > 0 && ACTIVE)}>
          <SlidersHorizontalIcon />Filters{changed > 0 && <span className="tabular"> · {changed}</span>}
        </Button>
      </div>
      {open && <div className="grid grid-cols-2 gap-x-3 gap-y-3 [&>*]:min-w-0 [&_button[role=combobox]]:w-full">{narrowing}{showing}</div>}
    </div>
  )
}

// A filter's small label above its control, with an optional ⓘ and an action at the right.
function Field({ label, info, aside, className, children }: {
  label: string; info?: ReactNode; aside?: ReactNode; className?: string; children: ReactNode
}) {
  return (
    <div className={cn('flex flex-col gap-1', className)}>
      <div className="flex min-h-4 items-center gap-1.5 text-xs font-medium text-muted-foreground">
        {label}{info && <InfoTip label={`About ${label}`}>{info}</InfoTip>}
        {aside && <span className="ml-auto pl-3">{aside}</span>}
      </div>
      {children}
    </div>
  )
}

// Role types, any number of them; none ticked = all.
function Roles({ value, counts, onChange }: { value: string[]; counts?: Record<string, number>; onChange: (v: string[]) => void }) {
  const text = !value.length ? 'All' : value.length === 1 ? ROLE_TEXT[value[0]] ?? value[0] : `${value.length} roles`
  const toggle = (k: string) => onChange(value.includes(k) ? value.filter(x => x !== k) : [...value, k])
  return (
    <Popover>
      <PopoverTrigger asChild>
        <Button variant="outline" aria-label="Role type"
          className={cn('h-9 min-w-36 justify-between bg-background px-2.5 font-normal', value.length > 0 && ACTIVE)}>
          <span className="truncate">{text}</span><ChevronDownIcon className="text-muted-foreground" />
        </Button>
      </PopoverTrigger>
      <PopoverContent align="start" className="w-60 p-1">
        {Object.entries(ROLE_TEXT).map(([k, t]) => (
          <label key={k} className="flex min-h-9 cursor-pointer items-center gap-2.5 rounded-md px-2 text-sm hover:bg-accent">
            <Checkbox checked={value.includes(k)} onCheckedChange={() => toggle(k)} />
            <span className="flex-1">{t}</span>
            {counts?.[k] != null && <span className="tabular text-xs text-muted-foreground">{counts[k]}</span>}
          </label>
        ))}
        {value.length > 0 && (
          <button type="button" onClick={() => onChange([])}
            className="mt-1 w-full border-t px-2 pb-1 pt-2 text-left text-xs text-sure hover:underline">Clear: all role types</button>
        )}
      </PopoverContent>
    </Popover>
  )
}
