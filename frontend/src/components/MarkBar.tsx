// Your verdict on a posting, plus an optional note. Marks feed the classifier as calibration.
// On phones the bar sticks to the bottom of the sheet with large tap targets: three buttons over two.
// Applied opens the Applied dialog (date, what was sent); un-marking applied keeps the application's timeline.
import { useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { AppliedDialog } from '@/components/AppliedDialog'
import { Button } from '@/components/ui/button'
import { Kbd } from '@/components/ui/kbd'
import { Textarea } from '@/components/ui/textarea'
import { mark, NOTE_ID, unsavedNotes } from '@/lib/mark'
import { toast } from '@/lib/toast'
import { cn } from '@/lib/utils'
import { LABELS, type Label, type PostingDetail } from '@/lib/types'

export function MarkBar({ d, onMarked, sticky }: { d: PostingDetail; onMarked: (next: boolean) => void; sticky: boolean }) {
  const qc = useQueryClient()
  const [note, setNoteText] = useState(unsavedNotes.get(d.id) ?? d.user_note ?? '')
  const setNote = (text: string) => { unsavedNotes.set(d.id, text); setNoteText(text) }
  const [saving, setSaving] = useState(false)
  const [applying, setApplying] = useState(false)

  async function choose(label: Label) {
    const clear = d.user_label === label
    if (label === 'applied' && !clear) { setApplying(true); return }
    if (label === 'applied' && d.events.length
        && !confirm('Un-mark applied? The application’s timeline stays on the Applications tab.')) return
    setSaving(true)
    try {
      if (clear && note.trim()) unsavedNotes.set(d.id, note)  // the note goes with the mark; keep it for the next one
      await mark(qc, d.id, clear ? null : label, note)
      if (!clear) toast(`Marked ${LABELS.find(l => l.value === label)?.text.toLowerCase()}`, 'success')
      onMarked(!clear)
    } catch { /* api() already toasted */ } finally {
      setSaving(false)
    }
  }

  return (
    <section className={cn('flex flex-col gap-2', sticky && 'sticky bottom-0 z-10 -mx-5 border-t bg-background/95 px-5 pb-[max(env(safe-area-inset-bottom),12px)] pt-3 backdrop-blur')}>
      <div className={cn('grid gap-2', sticky ? 'grid-cols-6 md:grid-cols-5' : 'grid-cols-3 sm:grid-cols-5')}>
        {LABELS.map((l, i) => (
          <Button key={l.value} variant={d.user_label === l.value ? 'default' : 'outline'} disabled={saving}
            onClick={() => void choose(l.value)}
            className={cn(sticky ? 'h-12 px-1 text-base md:col-span-1' : 'h-9', sticky && (i < 3 ? 'col-span-2' : 'col-span-3'))}
            aria-pressed={d.user_label === l.value}>
            {l.text}{!sticky && <Kbd className="ml-auto hidden lg:inline-flex">{l.key}</Kbd>}
          </Button>
        ))}
      </div>
      <Textarea id={NOTE_ID} value={note} onChange={e => setNote(e.target.value)} rows={sticky ? 1 : 2}
        placeholder="Note (optional): why, so the classifier learns your taste"
        className="min-h-0 resize-none text-base md:text-sm" onBlur={() => {
          if (d.user_label && note.trim() !== (d.user_note ?? '')) mark(qc, d.id, d.user_label, note).catch(() => {})
        }} />
      <AppliedDialog id={d.id} open={applying} onOpenChange={setApplying} onDone={() => onMarked(true)} />
    </section>
  )
}
