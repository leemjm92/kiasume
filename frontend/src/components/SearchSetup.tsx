// Editors for what a profile searches for: keyword lists (search terms, title keywords) and
// company boards. Shared by onboarding and Settings.
import { PlusIcon, XIcon } from 'lucide-react'
import { useState, type KeyboardEvent } from 'react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { api, errorMessage } from '@/lib/api'
import { toast } from '@/lib/toast'

export type Company = { name: string; ats: 'greenhouse' | 'lever' | 'ashby'; slug: string; jobs?: number }
export type SearchSettings = { queries: string[]; title_include: string[]; title_exclude: string[]; companies: Company[] }

// Changes go in as updates: checking a board takes seconds, and what was edited meanwhile must stay.
type Update<T> = (fn: (v: T) => T) => void

export function TermsEditor({ label, hint, values, onChange, placeholder }: {
  label: string; hint: string; values: string[]; onChange: (v: string[]) => void; placeholder: string
}) {
  const [draft, setDraft] = useState('')
  function add() {
    const items = draft.split(',').map(s => s.trim()).filter(Boolean)
    if (items.length) onChange([...new Set([...values, ...items])])
    setDraft('')
  }
  function onKey(e: KeyboardEvent<HTMLInputElement>) {
    if (e.key === 'Enter' || e.key === ',') { e.preventDefault(); add() }
    if (e.key === 'Backspace' && !draft && values.length) onChange(values.slice(0, -1))
  }
  return (
    <div className="flex flex-col gap-1.5">
      <span className="text-sm font-medium">{label}</span>
      <span className="text-xs text-muted-foreground">{hint}</span>
      <div className="flex flex-wrap items-center gap-1.5 rounded-lg border p-2">
        {values.map(v => (
          <Badge key={v} variant="secondary" className="h-auto max-w-full gap-1 pr-1 font-normal whitespace-normal">
            {v}
            <button type="button" aria-label={`Remove ${v}`} className="relative rounded after:absolute after:-inset-2 hover:bg-foreground/10" onClick={() => onChange(values.filter(x => x !== v))}>
              <XIcon className="size-3" /></button>
          </Badge>
        ))}
        <input aria-label={label} value={draft} onChange={e => setDraft(e.target.value)} onKeyDown={onKey} onBlur={add} placeholder={placeholder}
          className="min-w-32 flex-1 bg-transparent px-1 text-base outline-none md:text-sm placeholder:text-muted-foreground" />
      </div>
    </div>
  )
}

export function CompaniesEditor({ values, onChange }: { values: Company[]; onChange: Update<Company[]> }) {
  const [name, setName] = useState('')
  const [slug, setSlug] = useState('')
  const [ats, setAts] = useState('unknown')
  const [busy, setBusy] = useState(false)

  async function add() {
    setBusy(true)
    try {
      const found = await api<Company>('/api/onboarding/check-company', { name: name || slug, slug, ats }, { quiet: true, retries: 0 })
      onChange(cs => cs.some(c => c.ats === found.ats && c.slug === found.slug) ? cs : [...cs, found])
      toast(`Found ${found.name} on ${found.ats} (${found.jobs} open roles)`, 'success')
      setName(''); setSlug('')
    } catch (e) { toast(errorMessage(e)) } finally { setBusy(false) }
  }

  return (
    <div className="flex flex-col gap-1.5">
      <span className="text-sm font-medium">Company job boards</span>
      <span className="text-xs text-muted-foreground">
        Companies whose own careers page runs on Greenhouse, Lever or Ashby. Every open role there is read on each fetch.
      </span>
      {values.length > 0 && (
        <ul className="flex flex-col divide-y rounded-lg border text-sm">
          {values.map(c => (
            <li key={`${c.ats}:${c.slug}`} className="flex items-center gap-2 px-3 py-1.5">
              <span className="flex-1">{c.name}</span>
              <span className="text-xs text-muted-foreground">{c.ats}/{c.slug}{c.jobs != null && ` · ${c.jobs} roles`}</span>
              <Button size="icon-sm" variant="ghost" aria-label={`Remove ${c.name}`}
                onClick={() => onChange(cs => cs.filter(x => x !== c))}><XIcon /></Button>
            </li>
          ))}
        </ul>
      )}
      <div className="flex flex-wrap items-center gap-2">
        <Input className="w-36" aria-label="Company name" placeholder="Name" value={name} onChange={e => setName(e.target.value)} />
        <Input className="w-36" aria-label="Board slug" placeholder="Board slug" value={slug} onChange={e => setSlug(e.target.value)} />
        <Select value={ats} onValueChange={setAts}>
          <SelectTrigger className="w-36" aria-label="Job board"><SelectValue /></SelectTrigger>
          <SelectContent position="popper">
            <SelectItem value="unknown">Any board</SelectItem>
            <SelectItem value="greenhouse">Greenhouse</SelectItem>
            <SelectItem value="lever">Lever</SelectItem>
            <SelectItem value="ashby">Ashby</SelectItem>
          </SelectContent>
        </Select>
        <Button size="sm" variant="outline" disabled={busy || !slug.trim()} onClick={() => void add()}><PlusIcon />Check and add</Button>
      </div>
      <span className="text-xs text-muted-foreground">The slug is the name in the board’s address, e.g. “stripe” in boards.greenhouse.io/stripe.</span>
    </div>
  )
}

export function SearchFields({ s, onChange }: { s: SearchSettings; onChange: Update<SearchSettings> }) {
  return (
    <div className="flex flex-col gap-5">
      <TermsEditor label="Search terms" placeholder="e.g. data analyst" values={s.queries} onChange={v => onChange(x => ({ ...x, queries: v }))}
        hint="Searched on MyCareersFuture, the public service Workday site and LinkedIn, the way a recruiter would title the roles you want." />
      <TermsEditor label="Titles must contain one of" placeholder="e.g. analy" values={s.title_include}
        onChange={v => onChange(x => ({ ...x, title_include: v }))}
        hint="Matched at the start of a word: “analy” catches analyst and analytics. Postings whose title has none of these never reach your list." />
      <TermsEditor label="Never show titles with" placeholder="e.g. intern" values={s.title_exclude}
        onChange={v => onChange(x => ({ ...x, title_exclude: v }))} hint="Roles you would never take." />
      <CompaniesEditor values={s.companies} onChange={fn => onChange(x => ({ ...x, companies: fn(x.companies) }))} />
    </div>
  )
}
