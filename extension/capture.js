// Content script on linkedin.com: captures each job the user opens, as they browse.
//
// Passive only. It never clicks, scrolls, navigates or fetches: when the page changes (LinkedIn is a
// single-page app, so a MutationObserver plus a URL check) it reads the job detail pane the user is
// looking at with extractPosting() (extract.js, loaded before this) and keeps it in
// chrome.storage.local under "cap:<LinkedIn job id>". Opening the same job again overwrites it. The
// popup exports them all as one zip for kiasume's Add posting → Import.
// A shortcut (Alt+Shift+K unless changed in the popup's Settings) captures the job on screen at once
// and says so in a toast; when it can't, the toast, the console and the popup say which step failed.
(() => {
  const PREFIX = 'cap:'
  const DEFAULT_SHORTCUT = 'Alt+Shift+KeyK'
  const WAIT_MS = 1200        // after a change, look again this much later (at most once per WAIT_MS)
  const MIN_TEXT = 200        // less than this is a pane still loading
  let timer = null
  let last = { id: '', text: '' }     // what the previous check saw
  let saved = { id: '', text: '' }    // the last posting stored from this tab
  let missed = ''                     // the last reason a check didn't capture (logged once per job)

  const onJobs = () => location.pathname.startsWith('/jobs')

  function schedule() {
    if (!timer && onJobs()) timer = setTimeout(check, WAIT_MS)
  }

  // Why p can't be stored, as [stage, reason], or null when it can. min: the shortest description.
  function problem(p, min) {
    if (!p) return ['read', 'the page could not be read']
    if (!p.id) return ['job id', 'no job is selected (open one; its link has currentJobId)']
    if (!p.described) return ['description', "the job description wasn't found on this page"]
    if (!p.title) return ['title', "the job title wasn't found"]
    if (p.text.length < min) return ['length', `the description is too short (${p.text.length} characters)`]
    return null
  }

  function read() {
    try { return extractPosting(false) } catch (e) { console.warn('[kiasume] reading the page failed:', e); return null }
  }

  async function check() {
    timer = null
    const p = read()
    const bad = problem(p, MIN_TEXT)
    if (bad) {
      // Panes load in steps, so a miss is normal for a moment: log each job's reason once, quietly.
      const key = `${p?.id}:${bad[0]}`
      if (p?.id && key !== missed) { missed = key; console.debug(`[kiasume] not captured yet (${bad[0]}): ${bad[1]}`) }
      return
    }
    // Wait until the pane has settled: the same job and text twice in a row. After a click on another
    // job the URL changes first and the old description lingers for a moment, so text identical to the
    // previous job's isn't this job's yet. Only the description counts here, not p.more (pay, company,
    // hiring team), which can keep changing.
    const settled = last.id === p.id && last.text === p.text
    last = { id: p.id, text: p.text }
    if (!settled || (saved.id !== p.id && saved.text === p.text)) return schedule()
    if (saved.id === p.id && saved.text === p.text) return
    await store(p)
  }

  // Keep the posting under "cap:<id>". False if the extension was reloaded or removed: this page's
  // script is orphaned, so stop watching.
  async function store(p) {
    saved = { id: p.id, text: p.text }
    const posting = {
      id: p.id, url: `https://www.linkedin.com/jobs/view/${p.id}`, title: p.title, company: p.company,
      details: p.details, description: [p.text, p.more].filter(Boolean).join('\n\n'), captured_at: new Date().toISOString(),
    }
    try {
      await chrome.storage.local.set({ [PREFIX + p.id]: posting })
      return true
    } catch {
      observer.disconnect()
      clearInterval(poll)
      return false
    }
  }

  // -- the shortcut: capture the job on screen now, and show that it was added ------------------------
  let shortcut = DEFAULT_SHORTCUT

  // What the page looked like, for a bug report: counts and headings, not the posting itself.
  function diagnose(p, stage, why) {
    const count = sel => document.querySelectorAll(sel).length
    return {
      stage, why, path: location.pathname, id: p?.id, via: p?.via, title: !!p?.title, textLength: p?.text?.length,
      notes: p?.notes, jobDetails: count('#job-details'), descriptionClasses: count('.jobs-description__content, .jobs-description-content__text'),
      topCard: count('[class*="unified-top-card"]'), main: count('main'),
      shadowHosts: [...document.querySelectorAll('*')].filter(e => e.shadowRoot).map(e => e.id || e.tagName.toLowerCase()).slice(0, 10),
      headings: [...document.querySelectorAll('h1,h2,h3')].map(h => h.innerText.trim().slice(0, 40)).filter(Boolean).slice(0, 15),
      frames: window.frames.length, at: new Date().toISOString(),
    }
  }

  async function captureNow() {
    const p = read()
    const bad = problem(p, 50)
    if (bad) {
      const diag = diagnose(p, ...bad)
      // console.warn: shown at the default console levels (console.debug isn't). Also kept for the popup,
      // which shows it under the captured count.
      console.warn(`[kiasume] nothing captured (step: ${bad[0]}): ${bad[1]}`, diag)
      try { await chrome.storage.local.set({ lastMiss: diag }) } catch { /* orphaned script */ }
      return toast('Not added', false, bad[1])
    }
    if (!await store(p)) return toast('Reload the page: the extension was updated', false)
    last = { id: p.id, text: p.text }
    let n = 0
    try {
      await chrome.storage.local.remove('lastMiss')
      const keys = chrome.storage.local.getKeys
        ? await chrome.storage.local.getKeys() : Object.keys(await chrome.storage.local.get(null))
      n = keys.filter(k => k.startsWith(PREFIX)).length
    } catch { /* the count is only a nicety */ }
    toast(`Added: ${p.title}`, true, n ? `${n} captured` : '')
  }

  const CSS = `
    .t{display:flex;align-items:center;gap:12px;max-width:340px;padding:12px 16px;border-radius:12px;
       background:#fbf7f0;color:#2b2620;font:600 13px/1.3 system-ui,sans-serif;border:2px solid var(--c);
       box-shadow:0 8px 24px rgba(0,0,0,.22);animation:in .28s cubic-bezier(.2,1.4,.4,1) both,out .3s ease 2s forwards}
    small{display:block;margin-top:2px;font-weight:400;color:#7a7064}
    .b{flex:none;width:30px;height:30px;border-radius:50%;background:var(--c);display:grid;place-items:center;
       animation:pop .45s cubic-bezier(.2,1.6,.4,1) .1s both}
    svg{width:18px;height:18px;fill:none;stroke:#fff;stroke-width:3;stroke-linecap:round;stroke-linejoin:round}
    path{stroke-dasharray:30;stroke-dashoffset:30;animation:draw .35s ease .3s forwards}
    @keyframes in{from{opacity:0;transform:translateY(16px) scale(.92)}to{opacity:1;transform:none}}
    @keyframes out{to{opacity:0;transform:translateY(8px)}}
    @keyframes pop{from{transform:scale(0)}to{transform:scale(1)}}
    @keyframes draw{to{stroke-dashoffset:0}}
    @media (prefers-reduced-motion:reduce){.t,.b,path{animation-duration:.01s}.t{animation-delay:0s,2s}}`

  // Built with DOM calls and a constructed stylesheet, not innerHTML / an inline <style>: LinkedIn's
  // page policies (Trusted Types, CSP) can refuse those, and then nothing would show.
  function toast(title, ok, sub = '') {
    try { chrome.runtime.sendMessage({ type: 'flash', ok }) } catch { /* orphaned script */ }
    try {
      document.getElementById('kiasume-toast')?.remove()
      const host = document.createElement('div')
      host.id = 'kiasume-toast'
      host.style.cssText = 'all:initial;position:fixed;right:24px;bottom:24px;z-index:2147483647;pointer-events:none'
      const root = host.attachShadow({ mode: 'closed' })
      const sheet = new CSSStyleSheet()
      sheet.replaceSync(CSS)
      root.adoptedStyleSheets = [sheet]
      const el = (tag, cls, parent, ns) => {
        const n = ns ? document.createElementNS(ns, tag) : document.createElement(tag)
        if (cls) n.setAttribute('class', cls)
        parent?.append(n)
        return n
      }
      const t = el('div', 't', root)
      t.style.setProperty('--c', ok ? '#2f5d50' : '#a33a2a')
      const badge = el('div', 'b', t)
      const SVG = 'http://www.w3.org/2000/svg'
      const svg = el('svg', '', badge, SVG)
      svg.setAttribute('viewBox', '0 0 24 24')
      el('path', '', svg, SVG).setAttribute('d', ok ? 'M5 12.5l4.5 4.5L19 7.5' : 'M6 6l12 12M18 6L6 18')
      const text = el('div', '', t)
      el('span', '', text).textContent = title
      if (sub) el('small', '', text).textContent = sub
      document.documentElement.append(host)
      setTimeout(() => host.remove(), 2400)
    } catch (e) {
      console.warn('[kiasume] could not show the toast:', e)
    }
  }

  // Alt+Shift+K by default; Settings in the popup changes it (stored as e.g. "Alt+Shift+KeyK").
  function combo(e) {
    return [e.ctrlKey && 'Ctrl', e.altKey && 'Alt', e.shiftKey && 'Shift', e.metaKey && 'Meta', e.code]
      .filter(Boolean).join('+')
  }
  window.addEventListener('keydown', e => {
    if (e.repeat || !onJobs() || combo(e) !== shortcut) return
    e.preventDefault()
    e.stopPropagation()
    captureNow()
  }, true)
  chrome.storage.local.get('shortcut').then(r => { shortcut = r.shortcut || DEFAULT_SHORTCUT }, () => {})
  chrome.storage.onChanged.addListener((c, area) => {
    if (area === 'local' && c.shortcut) shortcut = c.shortcut.newValue || DEFAULT_SHORTCUT
  })

  const observer = new MutationObserver(schedule)
  observer.observe(document.documentElement, { childList: true, subtree: true, characterData: true })
  let href = location.href
  const poll = setInterval(() => { if (location.href !== href) { href = location.href; schedule() } }, 1000)
  schedule()
})()
