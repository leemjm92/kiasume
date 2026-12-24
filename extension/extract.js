// Runs in the job page's tab (chrome.scripting.executeScript from the popup, and capture.js as a
// content script on LinkedIn), so it must be self-contained; a classic script, so both can load it.
// Reads what the browser is already showing; it never fetches anything.
// Returns { url, id, title, company, details, text, more, described, selected, via, notes }: on LinkedIn,
// `id` is the job shown and `described` says the text came from its description pane (not a fallback).
// `more` is the rest of the job's page that bears on fit (pay, skills, the company, the hiring team),
// kept apart from `text` because it can change while the description doesn't. `via` says where the
// text came from; `notes` lists the optional steps that failed.
// useSelection=false ignores selected text (capturing as you browse).
//
// The base reading (the known LinkedIn selectors, the tab title, JSON-LD, the page) is the one that has
// worked since 0.2.0. The LinkedIn extras after it (shadow roots, the "About the job" heading, the full
// clamped text, `more`) are each wrapped by optional(): an error or an empty result leaves the base result
// as it was. extension/test/run.mjs checks both against made-up pages.
function extractPosting(useSelection = true) {
  const clean = s => (s || '').replace(/\s+/g, ' ').trim()
  const first = (...sels) => {
    for (const sel of sels) {
      for (const el of document.querySelectorAll(sel)) if (clean(el.innerText)) return el
    }
    return null
  }
  const textOf = (...sels) => first(...sels)?.innerText.trim() ?? ''
  const out = { url: location.href, id: '', title: '', company: '', details: '', text: '', more: '', described: false,
                selected: false, via: '', notes: [] }
  const optional = (name, step) => {
    try { step() } catch (e) { out.notes.push(`${name}: ${e?.message || e}`) }
  }

  // LinkedIn: a job page (/jobs/view/<id>) or a search / collections page showing one (?currentJobId=).
  if (/(^|\.)linkedin\.com$/.test(location.hostname)) {
    const id = new URLSearchParams(location.search).get('currentJobId')
      || location.pathname.match(/\/jobs\/view\/(?:[^/]*-)?(\d+)/)?.[1]
    if (id) { out.id = id; out.url = `https://www.linkedin.com/jobs/view/${id}` }
    out.title = clean(textOf('.job-details-jobs-unified-top-card__job-title', '.jobs-unified-top-card__job-title',
      '.top-card-layout__title', '.jobs-details h1', 'main h1'))
    out.company = clean(textOf('.job-details-jobs-unified-top-card__company-name',
      '.jobs-unified-top-card__company-name', '.topcard__org-name-link'))
    out.details = clean(textOf('.job-details-jobs-unified-top-card__tertiary-description-container',
      '.job-details-jobs-unified-top-card__primary-description-container',
      '.job-details-fit-level-preferences', '.topcard__flavor-row'))
    const DESC = ['#job-details', '.jobs-description__content', '.jobs-description-content__text',
      '.show-more-less-html__markup', '.description__text']
    let descEl = first(...DESC)
    out.text = descEl?.innerText.trim() ?? ''
    out.described = !!out.text
    if (out.described) out.via = 'selector'
    // A job page's tab title is "Title | Company | LinkedIn".
    const parts = document.title.replace(/^\(\d+\)\s*/, '').split(' | ')
    if (id && parts.length >= 3 && parts.at(-1) === 'LinkedIn') {
      out.title ||= clean(parts[0])
      out.company ||= clean(parts[1])
    }

    // -- optional extras: none of these can undo what was found above ---------------------------------
    // Whole text of an element, including what a "…see more" clamp hides with display:none (innerText
    // leaves that out). Never clicks anything.
    const BLOCK = /^(P|DIV|LI|UL|OL|BR|H[1-6]|TR|SECTION|ARTICLE|BLOCKQUOTE)$/
    const SKIP = /^(SCRIPT|STYLE|BUTTON|NOSCRIPT|SVG|TEMPLATE)$/i
    const whole = root => {
      let t = ''
      const walk = n => {
        if (n.nodeType === 3) { t += n.nodeValue; return }
        if (n.nodeType !== 1 || SKIP.test(n.tagName) || n.matches('.visually-hidden, .sr-only, .a11y-text')) return
        if (n.tagName === 'LI') t += '\n- '
        else if (BLOCK.test(n.tagName)) t += '\n'
        for (const c of n.childNodes) walk(c)
        if (BLOCK.test(n.tagName) && n.tagName !== 'LI') t += '\n'
      }
      walk(root)
      return t.replace(/[ \t\u00a0]+/g, ' ').replace(/ ?\n ?/g, '\n').replace(/\n{3,}/g, '\n\n').trim()
    }
    // Newer LinkedIn pages may render the pane inside open shadow roots (e.g. #interop-outlet), which
    // document.querySelectorAll can't see into. Only searched when the document itself had nothing.
    let shadows = null
    const inShadows = sel => {
      if (!shadows) {
        shadows = []
        const roots = [document]
        for (let i = 0; i < roots.length; i++) {
          for (const el of roots[i].querySelectorAll('*')) if (el.shadowRoot) { roots.push(el.shadowRoot); shadows.push(el.shadowRoot) }
        }
      }
      return shadows.flatMap(r => [...r.querySelectorAll(sel)])
    }
    const firstDeep = (...sels) => first(...sels) || sels.flatMap(inShadows).find(el => clean(el.innerText)) || null

    if (!out.described) optional('shadow', () => {
      const el = firstDeep(...DESC)
      if (el) { descEl = el; out.text = el.innerText.trim(); out.described = !!out.text; out.via = 'shadow' }
    })
    // No known class names (LinkedIn renames them): find the "About the job" heading and take the
    // smallest block around it that holds a real description.
    if (!out.described) optional('heading', () => {
      const h = [...document.querySelectorAll('h1,h2,h3,h4,span,p,div'), ...inShadows('h1,h2,h3,h4,span,p,div')]
        .find(n => !n.children.length && /^(about the job|job description)$/i.test(clean(n.textContent)))
      if (!h) return
      let c = h.parentElement
      // Stop at the top of the document or of a shadow root (parentElement is null there).
      for (let i = 0; i < 5 && c?.parentElement && whole(c).length < 250; i++) c = c.parentElement
      const text = c ? whole(c).replace(/^\s*(about the job|job description)\s*/i, '').trim() : ''
      if (text.length >= 100) { descEl = c; out.text = text; out.described = true; out.via = 'heading' }
    })
    if (descEl && out.via !== 'heading') optional('full text', () => {
      const full = whole(descEl)
      if (full.length > out.text.length * 1.05) out.text = full
    })
    if (id && (!out.title || !out.company)) optional('title/company', () => {
      // Links in the detail pane: the nearest ones around the description first.
      const near = sel => {
        for (let c = descEl, i = 0; c && i < 8; c = c.parentElement || c.getRootNode().host, i++) {
          const a = [...c.querySelectorAll(sel)].find(x => clean(x.innerText))
          if (a) return a
        }
        return [...document.querySelectorAll(sel), ...inShadows(sel)].find(x => clean(x.innerText))
      }
      if (!out.title) out.title = clean(near(`a[href*="/jobs/view/${id}"]`)?.innerText.split('\n')[0])
      if (!out.company) out.company = clean(near('a[href*="/company/"]')?.innerText.split('\n')[0])
    })
    if (descEl) optional('more', () => {
      const seen = new Set([out.text])
      const extras = []
      for (const el of [document, ...(shadows || [])].flatMap(r => [...r.querySelectorAll(
        '.job-details-module, .jobs-company__box, .job-details-how-you-match__skills-section, ' +
        '.job-details-preferences-and-skills, .salary-main-rail__data-container, .jobs-details__salary-main-rail-card, ' +
        '.hirer-card__container, .job-details-jobs-unified-top-card__job-insight')])) {
        if (el.contains(descEl) || descEl.contains(el)) continue
        const t = whole(el)
        if (t.length > 15 && !seen.has(t) && !extras.some(x => x.includes(t))) { seen.add(t); extras.push(t) }
      }
      if (extras.length) out.more = ('More details from the page:\n' + extras.join('\n\n')).slice(0, 10000)
    })
  }

  // Any site with a schema.org JobPosting (most applicant tracking systems).
  if (!out.text) {
    const find = node => {
      if (!node || typeof node !== 'object') return null
      if (Array.isArray(node)) { for (const n of node) { const f = find(n); if (f) return f } return null }
      const type = [].concat(node['@type'] || [])
      if (type.includes('JobPosting')) return node
      return find(node['@graph'])
    }
    for (const s of document.querySelectorAll('script[type="application/ld+json"]')) {
      let posting = null
      try { posting = find(JSON.parse(s.textContent)) } catch { continue }
      if (!posting) continue
      const org = posting.hiringOrganization
      // A detached document has no layout, so innerText can't see line breaks: add them by hand.
      const desc = String(posting.description || '').replace(/<li[^>]*>/gi, '$&- ')
        .replace(/<(br|\/p|\/li|\/h\d|\/div|\/ul|\/ol)\b[^>]*>/gi, '$&\n')
      const html = new DOMParser().parseFromString(desc, 'text/html')
      const place = [].concat(posting.jobLocation || []).map(l => l?.address?.addressLocality || l?.address?.addressCountry)
      out.title ||= clean(posting.title)
      out.company ||= clean(typeof org === 'object' ? org?.name : org)
      out.details ||= [place.filter(Boolean).join(', '), posting.datePosted && `posted ${posting.datePosted}`,
        posting.validThrough && `closes ${posting.validThrough}`].filter(Boolean).join(' · ')
      out.text = html.body.textContent.trim()
      break
    }
  }

  // Anything else: the page's main content.
  out.title ||= clean(textOf('h1')) || clean(document.title)
  if (!out.text) {
    out.text = textOf('[class*="job-description" i]', '[id*="job-description" i]', '[class*="jobDescription"]',
      'main', 'article', '[role="main"]') || document.body.innerText.trim()
  }

  // A selection of some length wins: the user is pointing at the posting.
  const sel = useSelection ? String(getSelection() || '').trim() : ''
  if (sel.length > 200) { out.text = sel; out.selected = true }
  out.text = out.text.replace(/\n{3,}/g, '\n\n').slice(0, 30000)
  return out
}
