import type { QueryClient } from '@tanstack/react-query'
import { api } from './api'
import type { JobSnapshot } from './jobs'
import { toast } from './toast'
import type { Label, Posting, PostingDetail } from './types'

export const NOTE_ID = 'mark-note'

// Marking interested in the UI starts a draft on the server (once per posting). Its job id goes where
// the application page's useJob(`draft:<id>`) looks, so opening the page follows it.
export async function mark(qc: QueryClient, id: string, label: Label | null, note: string | null) {
  const res = await api<{ draft: JobSnapshot | null }>('/api/label', { id, label, note })
  if (res.draft) {
    sessionStorage.setItem(`jfjob:draft:${id}`, res.draft.id)
    toast('Drafting the resume changes and cover letter in the background', 'success')
  }
  // Optimistically patch every cached list, then refetch in the background.
  qc.setQueriesData<Posting[]>({ queryKey: ['postings'] }, rows => rows?.map(r => (r.id === id ? { ...r, label, note } : r)))
  qc.setQueryData<PostingDetail>(['posting', id], d => d && { ...d, user_label: label, user_note: note,
    can_draft: label === 'applied' || label === 'interested', draft_job: res.draft?.id ?? d.draft_job })
  void qc.invalidateQueries({ queryKey: ['postings'] })
  void qc.invalidateQueries({ queryKey: ['status'] })
}
