// Add a posting by hand: paste a link, the posting's text, or both. The server fetches the link politely,
// Claude reads it into a posting, and it is ranked for you; if the posting is already stored (from any
// source) that one opens instead. A link that can't be read (LinkedIn when logged out, a login wall)
// comes back asking for the text. Below that, ImportCapture takes the browser extension's zip export.
import { useQueryClient } from '@tanstack/react-query'
import { PlusIcon } from 'lucide-react'
import { useRef, useState } from 'react'
import { ImportCapture } from '@/components/ImportCapture'
import { JobProgress } from '@/components/kit'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, DialogTrigger } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Textarea } from '@/components/ui/textarea'
import { useImport } from '@/lib/capture'
import { useJob } from '@/lib/jobs'
import { toast } from '@/lib/toast'

type Item = { type: string; id?: string; existing?: boolean; title?: string | null; fit?: string; score?: number; error?: string }

const STEP: Record<string, string> = {
  start: 'Starting', fetching: 'Fetching the link', parsing: 'Reading the posting', added: 'Saved', ranking: 'Ranking it for you',
}

export function AddPosting({ onOpen }: { onOpen: (id: string) => void }) {
  const qc = useQueryClient()
  const [open, setOpen] = useState(false)
  const [url, setUrl] = useState('')
  const [text, setText] = useState('')
  const [step, setStep] = useState('')
  const found = useRef<Item | null>(null)
  const job = useJob<Item>('add', item => {
    setStep(STEP[item.type] ?? '')
    if (item.type === 'added') found.current = item
    if (item.type === 'rank_failed') toast(`Saved, but ranking failed: ${item.error}. Rank picks it up later.`)
  }, snap => {
    if (snap.status !== 'done') return
    for (const k of ['postings', 'facets', 'status']) void qc.invalidateQueries({ queryKey: [k] })
    const f = found.current
    found.current = null
    if (!f?.id) return
    toast(f.existing ? 'Already here: opening the one the app has' : 'Added and ranked', 'success')
    onOpen(f.id)
    setOpen(false)
    setUrl('')
    setText('')
  })

  const imp = useImport(open)
  const ready = (url.trim() || text.trim()) && !job.running
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button size="lg" variant="outline"><PlusIcon />Add<span className="hidden sm:inline"> posting</span></Button>
      </DialogTrigger>
      <DialogContent className="max-h-[92dvh] overflow-auto sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Add a posting</DialogTitle>
          <DialogDescription>Paste the link, the posting’s text, or both. Logged-in pages such as LinkedIn need the text.</DialogDescription>
        </DialogHeader>
        <div className="flex flex-col gap-3">
          <div className="flex flex-col gap-1.5">
            <label htmlFor="add-url" className="text-xs text-muted-foreground">Link</label>
            <Input id="add-url" type="url" inputMode="url" value={url} onChange={e => setUrl(e.target.value)}
              placeholder="https://…" className="h-11 sm:h-9" />
          </div>
          <div className="flex flex-col gap-1.5">
            <label htmlFor="add-text" className="text-xs text-muted-foreground">Posting text</label>
            <Textarea id="add-text" value={text} onChange={e => setText(e.target.value)} rows={7} className="min-h-36 text-sm"
              placeholder="Title, company, the description…" />
          </div>
          <JobProgress job={job} label={step || 'Working'} />
          {job.status === 'error' && job.error && <p className="text-sm text-fail" role="alert">{job.error}</p>}
          <ImportCapture imp={imp} />
        </div>
        <DialogFooter className="gap-2">
          <Button variant="outline" onClick={() => setOpen(false)} className="h-11 sm:h-9">Close</Button>
          <Button disabled={!ready} className="h-11 sm:h-9"
            onClick={() => { found.current = null; job.start('/api/postings/manual', { url, text }).catch(() => {}) }}>
            {job.running ? 'Adding…' : 'Add'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
