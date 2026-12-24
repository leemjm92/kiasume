// The popup: read the posting in the active tab, let the user check it, then hand it to kiasume's
// Add posting (POST /api/postings/manual with fetch=false: the server stores the link but never
// fetches it, since the browser already has the page) and follow the job until it is ranked.
// Above that: the LinkedIn jobs captured as you browse (capture.js), exported as one zip for
// Add posting → Import. extractPosting comes from extract.js, loaded as a classic script.
import { makeZip } from './zip.js'

const DEFAULT_SERVER = 'http://127.0.0.1:18780'
const STEP = { start: 'Starting…', parsing: 'Claude is reading the posting…', added: 'Saved', ranking: 'Ranking it for you…' }
const $ = id => document.getElementById(id)
let server = DEFAULT_SERVER
let token = ''

function say(text, error = false) {
  $('message').textContent = text
  $('message').className = error ? 'error' : ''
}

async function api(path, body) {
  const headers = body ? { 'content-type': 'application/json' } : {}
  if (token) headers.authorization = `Bearer ${token}`
  let resp
  try {
    resp = await fetch(server + path, { method: body ? 'POST' : 'GET', headers, credentials: 'include',
                                        body: body && JSON.stringify(body) })
  } catch {
    throw new Error(`Can't reach Kiasumé at ${server}. Is it running? (uv run kiasume schedule install --only ui)`)
  }
  const data = await resp.json().catch(() => ({}))
  if (!resp.ok) throw Object.assign(new Error(data.detail || `HTTP ${resp.status}`), { status: resp.status })
  return data
}

function openApp(path = '/') {
  chrome.tabs.create({ url: server + path })
  window.close()
}

async function follow(jobId) {
  $('form').hidden = true
  let start = 0, added = null, ranked = null, rankError = null
  for (;;) {
    let snap
    try {
      snap = await api(`/api/jobs/${jobId}?start=${start}`)
    } catch (e) {
      await chrome.storage.session.remove('job')
      return say(e.status === 404 ? 'Lost track of it (Kiasumé restarted?). Try again.' : e.message, true)
    }
    for (const item of snap.items) {
      start++
      if (STEP[item.type]) say(STEP[item.type] + (item.type === 'parsing' ? ' You can close this, it keeps going.' : ''))
      if (item.type === 'added') added = item
      if (item.type === 'ranked') ranked = item
      if (item.type === 'rank_failed') rankError = item.error
    }
    if (snap.status !== 'running') {
      await chrome.storage.session.remove('job')
      if (snap.status !== 'done' || !added?.id) return say(snap.error || `It ${snap.status}.`, true)
      say(added.existing ? `Already in Kiasumé: ${added.title}`
        : rankError ? `Added, but ranking failed (${rankError}). Rank picks it up later.`
        : ranked?.fit ? `Added: ${ranked.fit} fit, score ${ranked.score}.` : 'Added.')
      $('done').hidden = false
      $('open').onclick = () => openApp(`/?posting=${encodeURIComponent(added.id)}`)
      return
    }
    await new Promise(r => setTimeout(r, 1000))
  }
}

async function readTab() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true })
  try {
    const [{ result }] = await chrome.scripting.executeScript({ target: { tabId: tab.id }, func: extractPosting })
    return result
  } catch {
    return null  // chrome:// pages, the Web Store, PDFs: nothing to read
  }
}

async function addPosting(e) {
  e.preventDefault()
  const title = $('title').value.trim(), company = $('company').value.trim()
  const head = [`Title: ${title}`, company && `Company: ${company}`, $('form').dataset.details].filter(Boolean)
  const text = `${head.join('\n')}\n\n${$('text').value.trim()}`
  $('add').disabled = true
  say('Sending…')
  try {
    const snap = await api('/api/postings/manual', { url: $('url').value.trim(), text, fetch: false })
    await chrome.storage.session.set({ job: { id: snap.id, server } })
    await follow(snap.id)
  } catch (err) {
    say(err.message, true)
    $('add').disabled = false
  }
}

async function saveSettings() {
  const value = ($('server').value.trim() || DEFAULT_SERVER).replace(/\/+$/, '')
  let origin
  try { origin = new URL(value).origin } catch { return say('That address is not a URL.', true) }
  // Anything beyond 127.0.0.1:18780 (a Tailscale name, another port) needs the user's say-so once.
  if (!await chrome.permissions.request({ origins: [`${origin}/*`] })) return say(`No access to ${origin}.`, true)
  await chrome.storage.local.set({ server: value, token: $('token').value.trim() })
  location.reload()
}

// -- the capture shortcut (capture.js listens for it on LinkedIn) -------------------------------------
const DEFAULT_SHORTCUT = 'Alt+Shift+KeyK'
const MAC = /Mac/i.test(navigator.platform)

function showShortcut(combo) {
  const name = { Ctrl: MAC ? 'Control' : 'Ctrl', Alt: MAC ? 'Option' : 'Alt', Meta: MAC ? 'Cmd' : 'Win' }
  $('shortcut').value = combo.split('+').map(k => name[k] || k.replace(/^(Key|Digit)/, '')).join(' + ')
}

async function setupShortcut() {
  const { shortcut } = await chrome.storage.local.get('shortcut')
  showShortcut(shortcut || DEFAULT_SHORTCUT)
  $('shortcut').onkeydown = async e => {
    if (['Shift', 'Control', 'Alt', 'Meta'].includes(e.key)) return  // wait for the real key
    e.preventDefault()
    if (e.key === 'Escape') return $('shortcut').blur()
    if (!(e.ctrlKey || e.altKey || e.metaKey)) return say('Add Ctrl, Option/Alt or Cmd to the key.', true)
    const combo = [e.ctrlKey && 'Ctrl', e.altKey && 'Alt', e.shiftKey && 'Shift', e.metaKey && 'Meta', e.code]
      .filter(Boolean).join('+')
    await chrome.storage.local.set({ shortcut: combo })
    showShortcut(combo)
    say('Shortcut saved.')
    $('shortcut').blur()
  }
  $('shortcut-reset').onclick = async () => {
    await chrome.storage.local.remove('shortcut')
    showShortcut(DEFAULT_SHORTCUT)
    say('Shortcut reset.')
  }
}

// -- captured as you browse ---------------------------------------------------------------------
const PREFIX = 'cap:'

async function captured() {
  const all = await chrome.storage.local.get(null)
  return Object.entries(all).filter(([k]) => k.startsWith(PREFIX)).map(([, v]) => v)
}

async function showCaptured() {
  const n = (await captured()).length
  $('capcount').textContent = n
    ? `${n} LinkedIn job${n === 1 ? '' : 's'} captured as you browsed. Import the zip under Add posting in Kiasumé.`
    : 'LinkedIn jobs you open are captured here as you browse, for a zip export.'
  $('export').disabled = !n
  $('clear').hidden = !n
  // The shortcut's last failure (capture.js), with what the page looked like, for a bug report.
  const { lastMiss } = await chrome.storage.local.get('lastMiss')
  $('lastmiss').hidden = !lastMiss
  if (!lastMiss) return
  $('lastmiss-text').textContent = `Last shortcut press (${new Date(lastMiss.at).toLocaleString()}) added nothing: ${lastMiss.why}.`
  $('lastmiss-copy').onclick = async () => {
    await navigator.clipboard.writeText(JSON.stringify({ version: chrome.runtime.getManifest().version, ...lastMiss }, null, 1))
    say('Copied: the failed step, counts and headings from the page, no description text.')
  }
}

const pad = n => String(n).padStart(2, '0')

async function exportZip() {
  const postings = await captured()
  const now = new Date()
  const files = [{ name: 'manifest.json', data: JSON.stringify(
    { format: 'kiasume-capture', version: 1, exported_at: now.toISOString(), count: postings.length }, null, 1) }]
  for (const p of postings) files.push({ name: `postings/${p.id}.json`, data: JSON.stringify(p) })
  const url = URL.createObjectURL(new Blob([makeZip(files, now)], { type: 'application/zip' }))
  const a = Object.assign(document.createElement('a'), { href: url,
    download: `kiasume-${now.getFullYear()}${pad(now.getMonth() + 1)}${pad(now.getDate())}-${pad(now.getHours())}${pad(now.getMinutes())}.zip` })
  a.click()
  setTimeout(() => URL.revokeObjectURL(url), 60_000)
}

async function clearCaptured() {
  const n = (await captured()).length
  if (!confirm(`Forget the ${n} captured job${n === 1 ? '' : 's'}? Export them first if you haven't.`)) return
  await chrome.storage.local.remove(Object.keys(await chrome.storage.local.get(null)).filter(k => k.startsWith(PREFIX)))
  await showCaptured()
}

async function main() {
  $('export').onclick = exportZip
  $('clear').onclick = clearCaptured
  await showCaptured()

  const stored = await chrome.storage.local.get(['server', 'token'])
  server = stored.server || DEFAULT_SERVER
  token = stored.token || ''
  $('server').value = server
  $('token').value = token
  $('gear').onclick = () => { $('settings').hidden = !$('settings').hidden }
  $('save').onclick = saveSettings
  await setupShortcut()
  $('form').onsubmit = addPosting

  const { job } = await chrome.storage.session.get('job')
  if (job?.server === server) return follow(job.id)  // still running from the last time the popup was open

  // Nothing is sent until you ask: the popup opens on what was captured; this reads the current tab.
  $('addtab').hidden = false
  $('addtab').onclick = openAddForm
}

async function openAddForm() {
  $('addtab').hidden = true
  say('')
  try {
    await api('/api/auth/me')
  } catch (e) {
    if (e.status !== 401) return say(e.message, true)
    say(/token/.test(e.message) ? 'Kiasumé wants its token: add it under Settings.' : 'Log in to Kiasumé first.', true)
    $('done').hidden = false
    $('open').textContent = 'Open Kiasumé'
    $('open').onclick = () => openApp()
    return
  }

  const p = await readTab()
  if (!p) return say("Can't read this tab. Open the job posting's page and try again.", true)
  $('title').value = p.title
  $('company').value = p.company
  $('url').value = p.url
  $('text').value = [p.text, p.more].filter(Boolean).join('\n\n')
  $('form').dataset.details = p.details ? `Details: ${p.details}` : ''
  const count = () => { $('count').textContent = `(${$('text').value.length.toLocaleString()} characters)` }
  $('text').oninput = count
  count()
  $('form').hidden = false
  if (p.selected) say('Using the text you selected.')
  else if (p.text.length < 300) say('Not much text found here. Select the posting on the page and try again.', true)
}

main()
