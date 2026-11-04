// Shapes returned by the jobs-filter API (src/jobs_filter/web/server.py).

export type Fit = 'strong' | 'maybe' | 'weak' | 'no'
export type Label = 'applied' | 'interested' | 'considering' | 'not_interested' | 'irrelevant'
export type Remote = 'not_remote' | 'eligible' | 'not_eligible' | 'unclear'

export type Posting = {
  id: string; source: string; url: string; title: string; company: string | null; location: string | null
  posted_at: string | null; first_seen: string; closes: string | null; salary: string | null; fit: Fit; score: number
  role_type: string | null; remote: Remote | null; summary: string | null; label: Label | null; note: string | null
}

export type Verdict = {
  summary: string; reasons: string[]; gaps: string[]; red_flags: string[]; role_type: string
  seniority_match: string; swe_depth_required: string; remote_eligibility?: Remote; interest_signals: string[]
  score: number; fit: Fit
}

export type PostingDetail = {
  id: string; source: string; url: string; title: string; company: string | null; location: string | null
  posted_at: string | null; description: string | null; salary: string | null; meta: Record<string, unknown>
  user_label: Label | null; user_note: string | null; user_label_at: string | null
  fit: Fit | null; score: number | null; payload: Verdict | null
  also_posted_at: string[]; application: string[]; can_draft: boolean; draft_job: string | null; additional_info: string
  tailored_resume: boolean; pending_changes: number; has_letter: boolean; sent: Sent[]; events: AppEvent[]
}

// The tracker (src/jobs_filter/tracker.py): what happened after you applied.
export type Stage = 'applied' | 'acknowledged' | 'assessment' | 'interview' | 'offer' | 'accepted' | 'declined'
  | 'rejected' | 'withdrawn'
export type AppEvent = { id: number; stage: Stage; on_date: string; note: string | null; created_at: string
  meta: { round?: number; at_stage?: Stage; sent?: string } }
export type Sent = { stamp: string; files: string[]; resume?: 'tailored' | 'master'; cover?: 'drafted' | 'upload' | 'none'
  on_date?: string | null; at?: string }
export type Application = {
  id: string; title: string; company: string | null; source: string; url: string; location: string | null
  score: number | null; fit: Fit | null; role_type: string | null; label: Label | null; closes: string | null
  applied_on: string | null; events: AppEvent[]; stage: Stage; status: Stage | 'no_reply'; last_date: string
  days_since: number; follow_up: boolean; follow_up_from: string | null
}
export type Rates = { key: string; applications: number; responded: number; interviewed: number
  response_rate: number | null; interview_rate: number | null }
export type Stats = {
  total: number; funnel: { key: string; count: number }[]
  flow: { source: string; target: string; count: number }[]; per_week: { week: string; count: number }[]
  by_band: Rates[]; by_source: Rates[]; by_role: Rates[]
  response_time: { key: 'government' | 'private'; applications: number; responses: number; median_days: number | null }[]
}

export type Busy = { running: boolean; job_id: string | null; pid: number | null; where: 'ui' | 'cli' | null }

export type Status = {
  counts: Record<string, number>; pending: number; ranked: number; last_runs: Record<string, string>
  linkedin: {
    enabled: boolean; queue: number; running_pid: number | null; log_tail: string[]
    cooldown: { until: string; reason: string } | null
    state: { active?: boolean; rounds?: number; next_allowed?: string; finish_reason?: string; started?: string
             queries?: Record<string, { page: number; done: boolean }> }
  }
  fetch: Busy; classify: Busy
}

export type Filters = {
  fit: Fit[]; roles: string[]; employer: string; source: string; remote: string; view: string; q: string; sort: string; days: string; deadline: string
}
export type Facets = { fit: Record<string, number>; role: Record<string, number> }

export const FIT_LABEL: Record<Fit, string> = { strong: 'Strong', maybe: 'Maybe', weak: 'Weak', no: 'No' }
export const FIT_TONE: Record<Fit, string> = {
  strong: 'bg-sure/10 text-sure', maybe: 'bg-unsure/15 text-unsure-foreground dark:text-unsure',
  weak: 'bg-muted text-muted-foreground', no: 'bg-muted text-muted-foreground/70',
}

// Best to worst, on the top-left row of the keyboard.
export const LABELS: { value: Label; text: string; key: string }[] = [
  { value: 'applied', text: 'Applied', key: 'q' },
  { value: 'interested', text: 'Interested', key: 'w' },
  { value: 'considering', text: 'Considering', key: 'e' },
  { value: 'not_interested', text: 'Not interested', key: 'r' },
  { value: 'irrelevant', text: 'Irrelevant', key: 't' },
]
export const LABEL_TEXT: Record<Label, string> = Object.fromEntries(LABELS.map(l => [l.value, l.text])) as Record<Label, string>

export const SOURCES = [
  { value: 'all', text: 'All' }, { value: 'mcf', text: 'MyCareersFuture' },
  { value: 'careers_gov', text: 'Careers@Gov' }, { value: 'workday', text: 'Public Service (Workday)' },
  { value: 'ats', text: 'Company boards' }, { value: 'linkedin', text: 'LinkedIn' }, { value: 'manual', text: 'Added by hand' },
]
export const SOURCE_SHORT: Record<string, string> = {
  mcf: 'MCF', careers_gov: 'Careers@Gov', workday: 'Workday', greenhouse: 'Greenhouse', lever: 'Lever', ashby: 'Ashby', linkedin: 'LinkedIn',
  manual: 'Added by hand', ats: 'Company boards',
}
export const REMOTE = [
  { value: 'all', text: 'Any' }, { value: 'not_remote', text: 'Onsite / hybrid' },
  { value: 'eligible', text: 'Remote, eligible' }, { value: 'unclear', text: 'Remote, unclear' },
  { value: 'not_eligible', text: 'Remote, not eligible' },
]
export const VIEWS = [
  { value: 'unmarked', text: 'To triage' }, { value: 'all', text: 'Everything' },
  { value: 'applied', text: 'Applied' }, { value: 'interested', text: 'Interested' },
  { value: 'considering', text: 'Considering' }, { value: 'not_interested', text: 'Not interested' }, { value: 'irrelevant', text: 'Irrelevant' },
]
export const SORTS = [
  { value: 'score', text: 'Best match' }, { value: 'closing', text: 'Closing soon' }, { value: 'newest', text: 'Newest' },
]
// Closing date (Careers@Gov, MyCareersFuture, added by hand): still open counts postings without one.
export const DEADLINES = [
  { value: 'any', text: 'Any' }, { value: 'open', text: 'Still open' }, { value: 'expired', text: 'Expired' },
]
export const POSTED = [{ value: 'any', text: 'Any time' }, { value: '7', text: 'Past week' }]
export const EMPLOYERS = [
  { value: 'all', text: 'Any' }, { value: 'government', text: 'Government' }, { value: 'private', text: 'Private' },
]
export const ROLE_TEXT: Record<string, string> = {
  ai_engineering: 'AI engineering', internal_tooling_platform: 'Internal tooling', software_engineering: 'Software',
  forward_deployed_solutions: 'Forward-deployed', ml_research: 'ML research', data: 'Data',
  product_or_management: 'Product / mgmt', other: 'Other',
}

export function postingsQuery(f: Filters) {
  const p = new URLSearchParams()
  if (f.fit.length) p.set('fit', f.fit.join(','))
  if (f.roles.length) p.set('role', f.roles.join(','))
  if (f.employer !== 'all') p.set('employer', f.employer)
  if (f.source !== 'all') p.set('source', f.source)
  if (f.remote !== 'all') p.set('remote', f.remote)
  if (f.view === 'unmarked') p.set('unmarked', '1')
  else if (f.view !== 'all') p.set('label', f.view)
  if (f.q.trim()) p.set('q', f.q.trim())
  if (f.sort !== 'score') p.set('sort', f.sort)
  if (f.days !== 'any') p.set('days', f.days)
  if (f.deadline !== 'any') p.set('deadline', f.deadline)
  return `/api/postings?${p}`
}

// Whole days from today (local) to an ISO date: 0 today, negative in the past.
export const daysUntil = (iso: string) => {
  const [y, m, d] = iso.slice(0, 10).split('-').map(Number)
  const today = new Date()
  return Math.round((Date.UTC(y, m - 1, d) - Date.UTC(today.getFullYear(), today.getMonth(), today.getDate())) / 86400000)
}

export const ago = (iso: string | null | undefined) => {
  if (!iso) return '–'
  const s = (Date.now() - new Date(iso).getTime()) / 1000
  if (s < 90) return 'just now'
  if (s < 5400) return `${Math.round(s / 60)} min ago`
  if (s < 129600) return `${Math.round(s / 3600)} h ago`
  return `${Math.round(s / 86400)} d ago`
}
export const clock = (iso: string | null | undefined) =>
  iso ? new Date(iso).toLocaleString([], { weekday: 'short', hour: '2-digit', minute: '2-digit' }) : '–'

export type ResumeChange = {
  id: string; ref: string; action: string; field: string; original: string; text: string
  risk: 'safe' | 'stretch'; why: string; unbacked: string[]; label: string; applies: boolean
}
export type ReviewComment = { id: string; ref: string; quote: string; text: string }
// A lasting preference Claude noticed in your comments, for writing-style.md once you accept it.
export type StyleNote = { id: string; scope: 'both' | 'resume' | 'cover_letter'; note: string }
export type Turn = { role: 'draft' | 'you' | 'claude'; at: string; changes?: number; comments?: ReviewComment[]
  instruction?: string; reply?: string; cover_letter?: boolean; answers?: boolean; unbacked?: string[]; style_notes?: number }
export type Review = { changes: ResumeChange[]; comments: ReviewComment[]; style_notes: StyleNote[]; turns: Turn[]
  session: boolean; tailored: boolean; proposed: Record<'cover-letter' | 'answers', boolean>; questions: string[]
  web_facts: { fact: string; url: string }[] }
