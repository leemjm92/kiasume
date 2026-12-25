import type { QueryClient } from '@tanstack/react-query'
import { api } from './api'
import type { JobSnapshot } from './jobs'
import { toast } from './toast'
import type { Label, Posting, PostingDetail } from './types'

export const NOTE_ID = 'mark-note'

// Notes typed but not saved yet, by posting: a posting without a mark has nowhere to keep one, so the
// next mark (button, key or swipe) takes it along, and it is still there when you come back.
export const unsavedNotes = new Map<string, string>()

// One save at a time per posting, in order: leaving the note saves it, and the click that left it may
// be another label.
const saving = new Map<string, Promise<unknown>>()

/** note: undefined sends what was typed, else keeps the saved one. */
export function mark(qc: QueryClient, id: string, label: Label | null, note = unsavedNotes.get(id)): Promise<void> {
  const next = (saving.get(id) ?? Promise.resolve()).catch(() => {}).then(() => save(qc, id, label, note))
  saving.set(id, next)
  return next
}

// Marking interested in the UI starts a draft on the server (once per posting). Its job id goes where
// the application page's useJob(`draft:<id>`) looks, so opening the page follows it.
async function save(qc: QueryClient, id: string, label: Label | null, typed: string | undefined) {
  const { note, draft } = await api<{ note: string | null; draft: JobSnapshot | null }>('/api/label', { id, label, note: typed?.trim() })
  if (label && unsavedNotes.get(id) === typed) unsavedNotes.delete(id)
  if (draft) {
    sessionStorage.setItem(`jfjob:draft:${id}`, draft.id)
    toast('Drafting the resume changes and cover letter in the background', 'success')
  }
  // Optimistically patch every cached list, then refetch in the background.
  qc.setQueriesData<Posting[]>({ queryKey: ['postings'] }, rows => rows?.map(r => (r.id === id ? { ...r, label, note } : r)))
  qc.setQueryData<PostingDetail>(['posting', id], d => d && { ...d, user_label: label, user_note: note,
    can_draft: label === 'applied' || label === 'interested', draft_job: draft?.id ?? d.draft_job })
  void qc.invalidateQueries({ queryKey: ['postings'] })
  void qc.invalidateQueries({ queryKey: ['status'] })
}
