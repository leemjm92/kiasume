// Stage names and small helpers for the tracker (src/jobs_filter/tracker.py).
import type { QueryClient } from '@tanstack/react-query'
import type { AppEvent, Application, Stage } from './types'

export const STAGE_TEXT: Record<Stage | 'no_reply', string> = {
  applied: 'Applied', acknowledged: 'Acknowledged', assessment: 'Assessment', interview: 'Interview', offer: 'Offer',
  accepted: 'Accepted', declined: 'Declined', rejected: 'Rejected', withdrawn: 'Withdrawn', no_reply: 'No reply',
}

// Groups on the Applications tab, in the order they are shown: what needs you first, finished last.
export const GROUPS: (Stage | 'no_reply')[] = [
  'offer', 'interview', 'assessment', 'acknowledged', 'applied', 'no_reply', 'accepted', 'declined', 'rejected', 'withdrawn',
]

// What can be logged next, most likely first. Accepted / declined only make sense after an offer.
export function nextSteps(a: Application): Stage[] {
  if (a.stage === 'offer') return ['accepted', 'declined', 'withdrawn']
  if (['accepted', 'declined', 'rejected', 'withdrawn'].includes(a.stage)) return []
  const later: Stage[] = a.stage === 'applied' ? ['acknowledged', 'assessment', 'interview']
    : a.stage === 'acknowledged' ? ['assessment', 'interview'] : ['interview', 'assessment']
  return [...later, 'offer', 'rejected', 'withdrawn']
}

export const STAGE_TONE: Partial<Record<Stage | 'no_reply', string>> = {
  offer: 'bg-pass/15 text-pass', accepted: 'bg-pass/15 text-pass', interview: 'bg-sure/10 text-sure',
  assessment: 'bg-sure/10 text-sure', rejected: 'bg-muted text-muted-foreground', withdrawn: 'bg-muted text-muted-foreground',
  declined: 'bg-muted text-muted-foreground', no_reply: 'bg-unsure/15 text-unsure-foreground dark:text-unsure',
}

export function eventText(e: AppEvent) {
  if (e.stage === 'interview' && e.meta.round) return `Interview, round ${e.meta.round}`
  if (e.meta.at_stage && e.meta.at_stage !== 'applied') return `${STAGE_TEXT[e.stage]} at ${STAGE_TEXT[e.meta.at_stage].toLowerCase()}`
  return STAGE_TEXT[e.stage]
}

export const stageText = (a: Application) => {
  const last = a.events[a.events.length - 1]
  return a.status === 'no_reply' ? STAGE_TEXT.no_reply : last ? eventText(last) : STAGE_TEXT[a.stage]
}

/** Today in the browser's time zone, as YYYY-MM-DD (what <input type="date"> wants). */
export const today = () => new Date().toLocaleDateString('en-CA')

export const shortDate = (iso: string) =>
  new Date(`${iso}T00:00:00`).toLocaleDateString([], { day: 'numeric', month: 'short' })

export function refreshApplications(qc: QueryClient, id?: string) {
  for (const k of ['applications', 'stats', 'postings', 'status']) void qc.invalidateQueries({ queryKey: [k] })
  if (id) void qc.invalidateQueries({ queryKey: ['posting', id] })
}

export const sentHref = (id: string, stamp: string, name: string) =>
  `/api/applications/sent?id=${encodeURIComponent(id)}&stamp=${stamp}&name=${name}`
