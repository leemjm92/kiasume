// The posting's application, in short: what has been drafted and what is waiting for review, with
// a link to the application page (/apply/<id>) where drafting, review and editing happen.
import { ArrowRightIcon, CopyIcon, DownloadIcon, FileTextIcon, SaveIcon } from 'lucide-react'
import { useState } from 'react'
import { Button } from '@/components/ui/button'
import { Textarea } from '@/components/ui/textarea'
import { useQueryClient } from '@tanstack/react-query'
import { api } from '@/lib/api'
import { applyPath, navigate } from '@/lib/nav'
import { toast } from '@/lib/toast'
import type { PostingDetail } from '@/lib/types'

export function ApplicationPanel({ d }: { d: PostingDetail }) {
  if (!d.can_draft && !d.application.length && !d.tailored_resume) return null
  const status = !d.application.length ? 'Not drafted yet.'
    : d.pending_changes ? `Drafted · ${d.pending_changes} resume change${d.pending_changes === 1 ? '' : 's'} to review.`
      : 'Drafted · nothing left to review.'
  return (
    <section className="flex flex-wrap items-center gap-2 rounded-xl border p-3">
      <FileTextIcon className="size-4 text-muted-foreground" />
      <div className="flex min-w-0 flex-col">
        <span className="text-sm font-medium">Application</span>
        <span className="text-xs text-muted-foreground">{status}</span>
      </div>
      <Button size="sm" className="ml-auto" asChild>
        <a href={applyPath(d.id)} onClick={e => { e.preventDefault(); navigate(applyPath(d.id)) }}>
          Open application<ArrowRightIcon /></a>
      </Button>
    </section>
  )
}

// Your own context for the posting; only saved here, the next Draft or revision uses it.
export function ExtraInfo({ id, text }: { id: string; text: string }) {
  const qc = useQueryClient()
  const [value, setValue] = useState(text)
  const dirty = value.trim() !== text

  async function save() {
    await api('/api/application/extra', { id, text: value })
    qc.setQueryData<PostingDetail>(['posting', id], p => p && { ...p, additional_info: value.trim() })
    toast('Saved; used on the next draft or revision', 'success')
  }

  return (
    <div className="flex flex-col gap-2">
      <label htmlFor={`extra-${id}`} className="text-xs text-muted-foreground">
        A relevant project, why this company, availability: facts here may be used like your resume.
      </label>
      <Textarea id={`extra-${id}`} value={value} onChange={e => setValue(e.target.value)} rows={3} className="text-base md:text-sm" />
      <div><Button size="sm" variant="outline" disabled={!dirty} onClick={() => void save()}><SaveIcon />Save</Button></div>
    </div>
  )
}

export function FileEditor({ id, name, text }: { id: string; name: string; text: string }) {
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
      <Textarea value={value} onChange={e => setValue(e.target.value)} rows={22} className="font-mono text-base leading-relaxed md:text-xs" />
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
