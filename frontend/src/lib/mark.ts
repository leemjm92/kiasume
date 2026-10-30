import type { QueryClient } from '@tanstack/react-query'
import { api } from './api'
import type { Label, Posting, PostingDetail } from './types'

export const NOTE_ID = 'mark-note'

export async function mark(qc: QueryClient, id: string, label: Label | null, note: string | null) {
  await api('/api/label', { id, label, note })
  // Optimistically patch every cached list, then refetch in the background.
  qc.setQueriesData<Posting[]>({ queryKey: ['postings'] }, rows => rows?.map(r => (r.id === id ? { ...r, label, note } : r)))
  qc.setQueryData<PostingDetail>(['posting', id], d => d && { ...d, user_label: label, user_note: note,
    can_draft: label === 'applied' || label === 'interested' })
  void qc.invalidateQueries({ queryKey: ['postings'] })
  void qc.invalidateQueries({ queryKey: ['status'] })
}
