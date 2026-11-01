import { SearchIcon } from 'lucide-react'
import { Input } from '@/components/ui/input'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group'
import { FIT_LABEL, REMOTE, SOURCES, VIEWS, type Filters, type Fit } from '@/lib/types'

const FITS: Fit[] = ['strong', 'maybe', 'weak', 'no']

export function FilterBar({ f, onChange, counts }: {
  f: Filters; onChange: (f: Filters) => void; counts: Record<string, number> | undefined
}) {
  const set = (patch: Partial<Filters>) => onChange({ ...f, ...patch })
  const pick = (value: string, items: { value: string; text: string }[], key: keyof Filters, label: string) => (
    <Select value={value} onValueChange={v => set({ [key]: v } as Partial<Filters>)}>
      <SelectTrigger className="h-9 bg-background" aria-label={label}><SelectValue /></SelectTrigger>
      <SelectContent position="popper">{items.map(i => <SelectItem key={i.value} value={i.value}>{i.text}</SelectItem>)}</SelectContent>
    </Select>
  )
  return (
    <div className="flex flex-col gap-2">
      <div className="flex flex-wrap items-center gap-2">
        <ToggleGroup type="multiple" variant="outline" size="sm" spacing={0} value={f.fit}
          onValueChange={v => set({ fit: v as Fit[] })} aria-label="Fit">
          {FITS.map(k => (
            <ToggleGroupItem key={k} value={k} className="h-9 px-2.5 sm:px-3">
              {FIT_LABEL[k]}{counts?.[k] != null && <span className="tabular hidden text-muted-foreground sm:inline"> {counts[k]}</span>}
            </ToggleGroupItem>
          ))}
        </ToggleGroup>
        {pick(f.view, VIEWS, 'view', 'Which postings')}
      </div>
      <div className="flex flex-wrap items-center gap-2">
        {pick(f.source, SOURCES, 'source', 'Source')}
        {pick(f.remote, REMOTE, 'remote', 'Work mode')}
        <div className="relative min-w-40 flex-1">
          <SearchIcon className="pointer-events-none absolute left-2.5 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
          <Input value={f.q} onChange={e => set({ q: e.target.value })} placeholder="Title or company" className="h-9 bg-background pl-8" />
        </div>
      </div>
    </div>
  )
}
