// Reactive Resume (v5) JSON, as stored in data/resume.json. Only what the editor touches is typed;
// everything else rides along untouched so the file can go back into Reactive Resume.

export type Website = { url: string; label: string; [k: string]: unknown }
export type Item = { id: string; hidden: boolean; [k: string]: unknown }
export type Section = { title: string; hidden: boolean; columns?: number; items: Item[]; [k: string]: unknown }
export type Resume = {
  basics: { name: string; headline: string; email: string; phone: string; location: string; website: Website
            customFields: { id: string; icon: string; text: string; link: string }[]; [k: string]: unknown }
  summary: { title: string; hidden: boolean; content: string; [k: string]: unknown }
  sections: Record<string, Section>
  customSections: (Section & { id: string })[]
  metadata: { layout?: { pages?: { main: string[]; sidebar: string[]; [k: string]: unknown }[] }; [k: string]: unknown }
  [k: string]: unknown
}

export const SECTION_TITLES: Record<string, string> = {
  profiles: 'Profiles', summary: 'Summary', education: 'Education', experience: 'Experience', projects: 'Projects',
  volunteer: 'Volunteering', references: 'References', skills: 'Skills', certifications: 'Certifications',
  awards: 'Awards', languages: 'Languages', interests: 'Interests', publications: 'Publications',
}
const DEFAULT_ORDER = Object.keys(SECTION_TITLES)

// Text fields in the order they're shown; an item shows the ones it has.
export const FIELDS: [string, string][] = [
  ['company', 'Company'], ['school', 'School'], ['organization', 'Organisation'], ['name', 'Name'],
  ['title', 'Title'], ['network', 'Network'], ['language', 'Language'], ['position', 'Position'],
  ['degree', 'Degree'], ['area', 'Area of study'], ['grade', 'Grade'], ['issuer', 'Issuer'], ['awarder', 'Awarder'],
  ['publisher', 'Publisher'], ['username', 'Username'], ['fluency', 'Fluency'], ['proficiency', 'Proficiency'],
  ['phone', 'Phone'], ['location', 'Location'], ['period', 'Period'], ['date', 'Date'],
]

const site = (): Website => ({ url: '', label: '' })
// New items per section, following Reactive Resume v5's item schemas.
const TEMPLATES: Record<string, () => Record<string, unknown>> = {
  experience: () => ({ options: { showLinkInTitle: false }, company: '', position: '', location: '', period: '', website: site(), description: '', roles: [] }),
  education: () => ({ options: { showLinkInTitle: false }, school: '', degree: '', area: '', grade: '', location: '', period: '', website: site(), description: '' }),
  projects: () => ({ options: { showLinkInTitle: false }, name: '', period: '', website: site(), description: '' }),
  skills: () => ({ icon: '', name: '', proficiency: '', level: 0, keywords: [] }),
  awards: () => ({ title: '', awarder: '', date: '', website: site(), description: '' }),
  certifications: () => ({ title: '', issuer: '', date: '', website: site(), description: '' }),
  publications: () => ({ title: '', publisher: '', date: '', website: site(), description: '' }),
  volunteer: () => ({ organization: '', location: '', period: '', website: site(), description: '' }),
  references: () => ({ name: '', position: '', website: site(), phone: '', description: '' }),
  languages: () => ({ language: '', fluency: '', level: 0 }),
  interests: () => ({ icon: '', name: '', keywords: [] }),
  profiles: () => ({ icon: '', network: '', username: '', website: site() }),
}

export function newItem(key: string, like?: Item): Item {
  const base = TEMPLATES[key]?.() ?? blank(like ?? {})
  return { id: crypto.randomUUID(), hidden: false, ...base }
}

function blank(o: Record<string, unknown>): Record<string, unknown> {
  const out: Record<string, unknown> = {}
  for (const [k, v] of Object.entries(o)) {
    if (k === 'id' || k === 'hidden') continue
    out[k] = typeof v === 'string' ? '' : typeof v === 'number' ? 0 : Array.isArray(v) ? []
      : v && typeof v === 'object' ? blank(v as Record<string, unknown>) : v
  }
  return out
}

export function sectionOrder(r: Resume): string[] {
  const pages = r.metadata.layout?.pages ?? []
  const listed = pages.flatMap(p => [...p.main, ...p.sidebar])
  return [...new Set([...listed, ...DEFAULT_ORDER, ...r.customSections.map(c => c.id)])]
}

export function itemTitle(it: Item): string {
  for (const [k] of FIELDS) {
    const v = it[k]
    if (typeof v === 'string' && v.trim()) return v.trim()
  }
  return 'Untitled'
}

// Rich text <-> what the textarea shows: paragraphs separated by a blank line, list items as "- ".
export function htmlToText(html: string): string {
  if (!html) return ''
  const doc = new DOMParser().parseFromString(`<div>${html}</div>`, 'text/html')
  const blocks: string[] = []
  const inline = (n: Node): string => [...n.childNodes].map(c =>
    c.nodeName === 'BR' ? '\n' : c.nodeType === Node.TEXT_NODE ? c.textContent ?? ''
      : ['P', 'DIV'].includes(c.nodeName) ? inline(c) : keepInline(c as Element, inline(c))).join('')
  for (const n of doc.body.firstChild!.childNodes) {
    if (n.nodeName === 'UL' || n.nodeName === 'OL') {
      blocks.push([...n.childNodes].filter(li => li.nodeName === 'LI').map(li => `- ${inline(li).trim()}`).join('\n'))
    } else {
      const t = n.nodeType === Node.TEXT_NODE ? n.textContent ?? ''
        : ['P', 'DIV'].includes(n.nodeName) ? inline(n) : keepInline(n as Element, inline(n))
      if (t.trim()) blocks.push(t.trim())
    }
  }
  return blocks.join('\n\n')
}

// Bold / italic / links survive as their tags; you see them in the textarea.
function keepInline(el: Element, inner: string): string {
  const tag = el.nodeName.toLowerCase()
  if (!['strong', 'b', 'em', 'i', 'u', 's', 'a', 'code'].includes(tag)) return inner
  const href = tag === 'a' && el.getAttribute('href') ? ` href="${el.getAttribute('href')}"` : ''
  return `<${tag}${href}>${inner}</${tag}>`
}

const esc = (s: string) => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
// Escape text but let the inline tags above through unchanged.
const INLINE = /<(\/?)(strong|b|em|i|u|s|code)>|<a href="([^"<>]*)">|<\/a>/g
function escKeepInline(s: string): string {
  let out = '', last = 0
  for (const m of s.matchAll(INLINE)) {
    out += esc(s.slice(last, m.index)) + m[0]
    last = m.index! + m[0].length
  }
  return out + esc(s.slice(last))
}

export function textToHtml(text: string): string {
  return text.trim().split(/\n\s*\n/).filter(b => b.trim()).map(block => {
    const lines = block.split('\n').map(l => l.trim()).filter(Boolean)
    if (lines.every(l => /^[-•*]\s+/.test(l))) {
      return `<ul>${lines.map(l => `<li><p>${escKeepInline(l.replace(/^[-•*]\s+/, ''))}</p></li>`).join('')}</ul>`
    }
    return `<p>${lines.map(escKeepInline).join('<br>')}</p>`
  }).join('')
}
