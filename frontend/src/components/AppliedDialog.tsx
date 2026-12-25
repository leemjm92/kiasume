// "I applied": the date, a note, and what was sent - this posting's resume copy or the master, and the
// drafted cover letter, an uploaded PDF or none. Works with or without a draft. The server records the
// applied event, marks the posting applied and keeps a PDF snapshot of what went out (sent/<time>/).
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { FileUpIcon, TriangleAlertIcon } from 'lucide-react'
import { useState } from 'react'
import { EmptyHint } from '@/components/kit'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import { Textarea } from '@/components/ui/textarea'
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group'
import { api } from '@/lib/api'
import { mark, unsavedNotes } from '@/lib/mark'
import { toast } from '@/lib/toast'
import { refreshApplications, today } from '@/lib/tracker'
import { cn } from '@/lib/utils'
import type { Application, PostingDetail } from '@/lib/types'

type Cover = 'drafted' | 'upload' | 'none'
type ResumeChoice = 'tailored' | 'master'
type Result = { application: Application; sent: string | null; snapshot_error: string | null }

export function AppliedDialog({ id, open, onOpenChange, onDone }: {
  id: string; open: boolean; onOpenChange: (open: boolean) => void; onDone?: () => void
}) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[92dvh] overflow-auto sm:max-w-md">
        {open && <AppliedForm id={id} onClose={() => onOpenChange(false)} onDone={onDone} />}
      </DialogContent>
    </Dialog>
  )
}

function AppliedForm({ id, onClose, onDone }: { id: string; onClose: () => void; onDone?: () => void }) {
  const q = useQuery({ queryKey: ['posting', id], queryFn: () => api<PostingDetail>(`/api/posting?id=${encodeURIComponent(id)}`) })
  const d = q.data
  if (!d) return <><DialogHeader><DialogTitle>Applied</DialogTitle></DialogHeader>
    {q.error ? <EmptyHint icon={TriangleAlertIcon} title="Couldn’t load this posting" description={String(q.error)} /> : <Skeleton className="h-64" />}</>
  return <Form key={d.id} d={d} onClose={onClose} onDone={onDone} />
}

function Form({ d, onClose, onDone }: { d: PostingDetail; onClose: () => void; onDone?: () => void }) {
  const qc = useQueryClient()
  const applied = d.events.find(e => e.stage === 'applied')
  const [date, setDate] = useState(applied?.on_date ?? today())
  const [note, setNote] = useState(applied?.note ?? '')
  const [resume, setResume] = useState<ResumeChoice>(d.tailored_resume ? 'tailored' : 'master')
  const [cover, setCover] = useState<Cover>(d.has_letter ? 'drafted' : 'none')
  const [file, setFile] = useState<File | null>(null)
  const [saving, setSaving] = useState(false)

  async function submit() {
    if (!date) { toast('Enter the full date you applied on'); return }  // empty while half typed
    if (cover === 'upload' && !file) { toast('Choose the cover letter PDF you sent'); return }
    setSaving(true)
    try {
      let cover_pdf_base64: string | undefined
      if (cover === 'upload' && file) {
        const bytes = new Uint8Array(await file.arrayBuffer())
        let bin = ''
        for (let i = 0; i < bytes.length; i += 0x8000) bin += String.fromCharCode(...bytes.subarray(i, i + 0x8000))
        cover_pdf_base64 = btoa(bin)
      }
      const r = await api<Result>('/api/applied', { id: d.id, on_date: date, note, resume, cover, cover_pdf_base64 })
      if (unsavedNotes.has(d.id)) await mark(qc, d.id, 'applied').catch(() => {})  // the posting's own note, typed before
      refreshApplications(qc, d.id)
      if (r.snapshot_error) toast(`Recorded, but the PDFs couldn’t be saved: ${r.snapshot_error}`)
      else toast(applied ? 'Application updated; what you sent is saved' : 'Applied: it’s on the Applications tab', 'success')
      onClose()
      onDone?.()
    } catch { /* api() already toasted */ } finally { setSaving(false) }
  }

  const choice = 'h-11 flex-1 px-2 text-sm sm:h-9'
  return (
    <>
      <DialogHeader>
        <DialogTitle>{applied ? 'Update application' : 'Applied'}</DialogTitle>
        <DialogDescription className="line-clamp-2 wrap-anywhere">{d.title}{d.company ? ` · ${d.company}` : ''}</DialogDescription>
      </DialogHeader>
      <div className="flex flex-col gap-4">
        <Field label="Applied on" htmlFor="applied-on">
          <Input id="applied-on" type="date" value={date} max={today()} onChange={e => setDate(e.target.value)} className="h-11 sm:h-9" />
        </Field>
        <Field label="Resume you sent">
          <ToggleGroup type="single" variant="outline" spacing={0} value={resume} className="w-full"
            onValueChange={v => { if (v) setResume(v as ResumeChoice) }}>
            {d.tailored_resume && <ToggleGroupItem value="tailored" className={choice}>For this posting</ToggleGroupItem>}
            <ToggleGroupItem value="master" className={choice}>Master resume</ToggleGroupItem>
          </ToggleGroup>
        </Field>
        <Field label="Cover letter you sent">
          <ToggleGroup type="single" variant="outline" spacing={0} value={cover} className="w-full"
            onValueChange={v => { if (v) setCover(v as Cover) }}>
            {d.has_letter && <ToggleGroupItem value="drafted" className={choice}>Drafted</ToggleGroupItem>}
            <ToggleGroupItem value="upload" className={choice}>Upload PDF</ToggleGroupItem>
            <ToggleGroupItem value="none" className={choice}>None</ToggleGroupItem>
          </ToggleGroup>
          {cover === 'upload' && (
            <label className="flex cursor-pointer items-center gap-2 rounded-lg border border-dashed px-3 py-3 text-sm text-muted-foreground hover:bg-muted/40">
              <FileUpIcon className="size-4 shrink-0" /><span className="truncate">{file?.name ?? 'Choose a PDF'}</span>
              <input type="file" accept="application/pdf" className="sr-only" onChange={e => {
                const f = e.target.files?.[0] ?? null
                if (f && f.size > 10 * 1024 * 1024) { toast('That PDF is over 10 MB'); return }
                setFile(f)
              }} />
            </label>
          )}
        </Field>
        <Field label="Note (optional)" htmlFor="applied-note">
          <Textarea id="applied-note" value={note} onChange={e => setNote(e.target.value)} rows={2} className="text-sm"
            placeholder="Where you applied, a referral, the job reference" />
        </Field>
        <p className="text-xs text-muted-foreground">
          A PDF of {resume === 'tailored' ? 'this posting’s resume' : 'your master resume'}
          {cover === 'none' ? '' : ' and the cover letter'} is kept with the application.
        </p>
      </div>
      <DialogFooter className="gap-2">
        <Button variant="outline" onClick={onClose} className="h-11 sm:h-9">Cancel</Button>
        <Button disabled={saving} onClick={() => void submit()} className="h-11 sm:h-9">
          {saving ? 'Saving PDFs…' : applied ? 'Save' : 'Record application'}
        </Button>
      </DialogFooter>
    </>
  )
}

function Field({ label, htmlFor, children, className }: { label: string; htmlFor?: string; children: React.ReactNode; className?: string }) {
  return (
    <div className={cn('flex flex-col gap-1.5', className)}>
      <label htmlFor={htmlFor} className="text-xs text-muted-foreground">{label}</label>
      {children}
    </div>
  )
}
