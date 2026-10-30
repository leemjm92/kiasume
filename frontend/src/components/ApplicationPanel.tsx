// Drafts for a posting you marked applied/interested: resume edits, cover letter, notes.
// Drafting is a server job (Opus via your Claude subscription, ~1-3 min); the files are plain
// markdown you can edit here, copy or download. "Additional information" is your own context for
// this posting; it is only saved, and the next Draft / Redraft press uses it.
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { CopyIcon, DownloadIcon, FileTextIcon, RefreshCwIcon, SaveIcon } from 'lucide-react'
import { useState } from 'react'
import { JobProgress } from '@/components/kit'
import { Button } from '@/components/ui/button'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { Textarea } from '@/components/ui/textarea'
import { api } from '@/lib/api'
import { useJob } from '@/lib/jobs'
import { toast } from '@/lib/toast'
import type { PostingDetail } from '@/lib/types'

const TABS = [
  { name: 'cover-letter.md', text: 'Cover letter' },
  { name: 'resume-edits.md', text: 'Resume edits' },
  { name: 'notes.md', text: 'Notes & checks' },
]

export function ApplicationPanel({ d }: { d: PostingDetail }) {
  const qc = useQueryClient()
  const files = useQuery({ queryKey: ['application', d.id], enabled: d.application.length > 0,
    queryFn: () => api<Record<string, string>>(`/api/application?id=${encodeURIComponent(d.id)}`) })
  const job = useJob<{ type: string }>(`draft:${d.id}`, () => {}, snap => {
    if (snap.status === 'done') toast('Drafts ready - review before sending', 'success')
    void qc.invalidateQueries({ queryKey: ['posting', d.id] })
    void qc.invalidateQueries({ queryKey: ['application', d.id] })
  })

  if (!d.can_draft && !d.application.length) return null
  const have = d.application.length > 0

  return (
    <section className="flex flex-col gap-3 rounded-xl border p-3">
      <div className="flex flex-wrap items-center gap-2">
        <FileTextIcon className="size-4 text-muted-foreground" />
        <span className="text-sm font-medium">Application drafts</span>
        <Button size="sm" variant={have ? 'outline' : 'default'} className="ml-auto" disabled={job.running}
          onClick={() => job.start('/api/draft', { id: d.id }).catch(() => { /* toast shown */ })}>
          {have ? <><RefreshCwIcon />Redraft</> : 'Draft resume edits + cover letter'}
        </Button>
      </div>
      {job.running
        ? <JobProgress job={job} label="Drafting with Opus (1-3 min)" />
        : !have && <p className="text-xs text-muted-foreground">Uses only your resume, profile and the information below; anything it can't back up is listed under "Notes & checks".</p>}
      <ExtraInfo key={d.additional_info} id={d.id} text={d.additional_info} />
      {have && files.data && (
        <Tabs defaultValue="cover-letter.md">
          <TabsList className="w-full">{TABS.map(t => <TabsTrigger key={t.name} value={t.name}>{t.text}</TabsTrigger>)}</TabsList>
          {TABS.map(t => (
            <TabsContent key={t.name} value={t.name}>
              <FileEditor key={files.data[t.name] ?? ''} id={d.id} name={t.name} text={files.data[t.name] ?? ''} />
            </TabsContent>
          ))}
        </Tabs>
      )}
    </section>
  )
}

function ExtraInfo({ id, text }: { id: string; text: string }) {
  const qc = useQueryClient()
  const [value, setValue] = useState(text)
  const dirty = value.trim() !== text

  async function save() {
    await api('/api/application/extra', { id, text: value })
    qc.setQueryData<PostingDetail>(['posting', id], p => p && { ...p, additional_info: value.trim() })
    toast('Saved; used on the next draft', 'success')
  }

  return (
    <div className="flex flex-col gap-2">
      <label htmlFor={`extra-${id}`} className="text-xs text-muted-foreground">
        Additional information for this application (a relevant project, why this company, availability)
      </label>
      <Textarea id={`extra-${id}`} value={value} onChange={e => setValue(e.target.value)} rows={3}
        placeholder="Facts here may be used in the drafts, like your resume." className="text-sm" />
      <div><Button size="sm" variant="outline" disabled={!dirty} onClick={() => void save()}><SaveIcon />Save</Button></div>
    </div>
  )
}

function FileEditor({ id, name, text }: { id: string; name: string; text: string }) {
  const qc = useQueryClient()
  const [value, setValue] = useState(text)
  const dirty = value !== text

  async function save() {
    await api('/api/application/save', { id, name, text: value })
    qc.setQueryData<Record<string, string>>(['application', id], f => f && { ...f, [name]: value })
    toast('Saved', 'success')
  }

  return (
    <div className="flex flex-col gap-2">
      <Textarea value={value} onChange={e => setValue(e.target.value)} rows={14} className="font-mono text-xs leading-relaxed" />
      <div className="flex flex-wrap gap-2">
        <Button size="sm" disabled={!dirty} onClick={() => void save()}><SaveIcon />Save</Button>
        <Button size="sm" variant="outline" onClick={() => void navigator.clipboard.writeText(value).then(() => toast('Copied', 'success'))}>
          <CopyIcon />Copy</Button>
        <Button size="sm" variant="outline" asChild>
          <a href={`/api/application/download?id=${encodeURIComponent(id)}&name=${name}`}><DownloadIcon />Download</a>
        </Button>
      </div>
    </div>
  )
}
