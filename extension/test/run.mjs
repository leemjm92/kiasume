// Runs the extension's page scripts (extract.js, capture.js) against the made-up LinkedIn pages in
// fixtures/, in headless Google Chrome, and checks what they capture.
//
//   node extension/test/run.mjs [--ext <extension dir>] [--only name,name] [--chrome <binary>]
//
// Nothing leaves this machine: Chrome resolves www.linkedin.com to a local HTTPS server (a throwaway
// self-signed certificate, since linkedin.com is HSTS-preloaded) and every other host to nothing.
// The scripts run in the page with a stub `chrome` API (storage.local, onChanged, runtime.sendMessage),
// the way Chrome runs them as a content script. --ext lets you run an older copy of the extension.
// Needs node 22+ (global WebSocket) and openssl. Exits 0 when every check passes, 1 if any fails,
// 2 if Chrome isn't found (the pytest wrapper skips then).
import { spawn, execFileSync } from 'node:child_process'
import fs from 'node:fs'
import https from 'node:https'
import os from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const HERE = path.dirname(fileURLToPath(import.meta.url))
const arg = name => { const i = process.argv.indexOf(name); return i > 0 ? process.argv[i + 1] : null }
const EXT = path.resolve(arg('--ext') || path.join(HERE, '..'))
const ONLY = arg('--only')?.split(',')
const CHROME = arg('--chrome') || process.env.CHROME_BIN || [
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/usr/bin/google-chrome', '/usr/bin/google-chrome-stable', '/usr/bin/chromium', '/usr/bin/chromium-browser',
].find(p => fs.existsSync(p))
if (!CHROME || !fs.existsSync(CHROME)) { console.log('Google Chrome not found'); process.exit(2) }
if (typeof WebSocket === 'undefined') { console.log('needs node 22 or later (global WebSocket)'); process.exit(2) }

const EXTRACT = fs.readFileSync(path.join(EXT, 'extract.js'), 'utf8')
const CAPTURE = fs.readFileSync(path.join(EXT, 'capture.js'), 'utf8')
const HAS_SHORTCUT = CAPTURE.includes('keydown')
// What the popup injects: chrome.scripting.executeScript({ func: extractPosting }) sends only the
// function's source, so it must not lean on anything else in extract.js.
const EXTRACT_FN = new Function(`${EXTRACT}; return extractPosting`)().toString()

// Each fixture: where it is served, and what must come out of it.
const CASES = [
  { name: 'classic', url: '/jobs/search/?currentJobId=4000000001&fx=classic', id: '4000000001',
    title: 'Backend Engineer (Data)', company: 'Northwind Analytics', has: ['Own the event pipeline', 'Comfort with SQL'],
    more: ['SGD 7,000 - 9,500', 'Dana Example', 'pretend freight dashboards'] },
  { name: 'clamped', url: '/jobs/collections/recommended/?currentJobId=4000000001&fx=clamped', id: '4000000001',
    title: 'Backend Engineer (Data)', company: 'Northwind Analytics', has: ['Own the event pipeline'], more: ['CLAMPED-TAIL'] },
  { name: 'jobview', url: '/jobs/view/4000000005/?fx=jobview', id: '4000000005',
    title: 'Backend Engineer (Data)', company: 'Northwind Analytics', has: ['Own the event pipeline'] },
  { name: 'live', url: '/jobs/search/?currentJobId=4000000001&fx=live', id: '4000000001',
    title: 'Backend Engineer (Data)', company: 'Northwind Analytics', has: ['Own the event pipeline'] },
  { name: 'sdui', url: '/jobs/search-results/?currentJobId=4000000003&fx=sdui', id: '4000000003',
    title: 'Platform Reliability Lead', company: 'Lumen Widgets', has: ['Run the incident review process'] },
  { name: 'shadow', url: '/jobs/search-results/?currentJobId=4000000004&fx=shadow', id: '4000000004',
    title: 'Product Designer, Payments', company: 'Quill & Co', has: ["design system's payment components"] },
  // URL changes to job 4000000007 at 2.5 s; its text replaces the old one 0.7 s later.
  { name: 'spa', url: '/jobs/search/?currentJobId=4000000006&fx=spa', id: '4000000006',
    title: 'Backend Engineer (Data)', company: 'Northwind Analytics', has: ['Own the event pipeline'],
    later: { id: '4000000007', title: 'Data Quality Analyst', has: ['SECOND-JOB'], hasnt: ['Own the event pipeline'] } },
  // The page breaks DOM methods the optional steps use (only possible in the main world, but it stands
  // for any exception there): the base result must still be captured.
  { name: 'hostile', url: '/jobs/search/?currentJobId=4000000001&fx=hostile', id: '4000000001',
    title: 'Backend Engineer (Data)', company: 'Northwind Analytics', has: ['Own the event pipeline'], notes: true },
  // No description on the page: nothing is captured, and the shortcut says which step failed.
  { name: 'empty', url: '/jobs/search/?currentJobId=4000000008&fx=empty', id: '4000000008', miss: 'description' },
].filter(c => !ONLY || ONLY.includes(c.name))

// -- a local "www.linkedin.com" ------------------------------------------------------------------
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'jf-ext-test-'))
execFileSync('openssl', ['req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '1', '-subj', '/CN=www.linkedin.com',
  '-keyout', path.join(tmp, 'key.pem'), '-out', path.join(tmp, 'cert.pem')], { stdio: 'ignore' })
const server = https.createServer({ key: fs.readFileSync(path.join(tmp, 'key.pem')), cert: fs.readFileSync(path.join(tmp, 'cert.pem')) },
  (req, res) => {
    const fx = new URL(req.url, 'https://x').searchParams.get('fx')
    const file = fx && /^[a-z]+$/.test(fx) && path.join(HERE, 'fixtures', `${fx}.html`)
    if (!file || !fs.existsSync(file)) { res.writeHead(404); return res.end() }
    res.writeHead(200, { 'content-type': 'text/html; charset=utf-8' })
    res.end(fs.readFileSync(file))
  })
await new Promise(r => server.listen(0, '127.0.0.1', r))
const PORT = server.address().port

// -- Chrome over the DevTools protocol -------------------------------------------------------------
const chrome = spawn(CHROME, ['--headless=new', '--remote-debugging-port=0', `--user-data-dir=${path.join(tmp, 'profile')}`,
  '--no-first-run', '--no-default-browser-check', '--disable-background-networking', '--disable-component-update',
  '--disable-sync', '--ignore-certificate-errors', `--host-resolver-rules=MAP www.linkedin.com 127.0.0.1:${PORT}, MAP * ~NOTFOUND`,
  'about:blank'], { stdio: ['ignore', 'ignore', 'pipe'] })
const wsUrl = await new Promise((resolve, reject) => {
  let err = ''
  chrome.stderr.on('data', d => { err += d; const m = err.match(/DevTools listening on (ws:\S+)/); if (m) resolve(m[1]) })
  chrome.on('exit', () => reject(new Error('Chrome exited: ' + err.slice(-500))))
  setTimeout(() => reject(new Error('Chrome did not start')), 20000)
})
const ws = new WebSocket(wsUrl)
await new Promise(r => ws.addEventListener('open', r))
let seq = 0
const pending = new Map()
const listeners = []
ws.addEventListener('message', e => {
  const m = JSON.parse(e.data)
  if (m.id && pending.has(m.id)) {
    const { resolve, reject } = pending.get(m.id); pending.delete(m.id)
    m.error ? reject(new Error(m.error.message)) : resolve(m.result)
  } else for (const l of listeners) l(m)
})
const send = (method, params = {}, sessionId) => new Promise((resolve, reject) => {
  const id = ++seq
  pending.set(id, { resolve, reject })
  ws.send(JSON.stringify({ id, method, params, sessionId }))
})
const sleep = ms => new Promise(r => setTimeout(r, ms))

// A stub of the parts of the extension API capture.js uses, kept on window.__jf for the checks.
const STUB = `(() => {
  const store = {}, changed = [], flashes = [], warns = []
  const fire = changes => changed.forEach(f => f(changes, 'local'))
  window.__jf = { store, flashes, warns }
  const local = {
    async get(keys) {
      if (keys == null) return { ...store }
      return Object.fromEntries([].concat(keys).filter(k => k in store).map(k => [k, store[k]]))
    },
    async set(o) { const c = {}; for (const [k, v] of Object.entries(o)) { c[k] = { newValue: v }; store[k] = v }; fire(c) },
    async remove(keys) { const c = {}; for (const k of [].concat(keys)) { c[k] = { oldValue: store[k] }; delete store[k] }; fire(c) },
    async getKeys() { return Object.keys(store) },
  }
  Object.defineProperty(window, 'chrome', { configurable: true, value: {
    storage: { local, onChanged: { addListener: f => changed.push(f) } },
    runtime: { sendMessage: m => { flashes.push(m) } },
  } })
  const warn = console.warn
  console.warn = (...a) => { warns.push(a.map(x => typeof x === 'string' ? x : JSON.stringify(x)).join(' ')); warn(...a) }
})()`

async function openPage(url) {
  const { targetId } = await send('Target.createTarget', { url: 'about:blank' })
  const { sessionId } = await send('Target.attachToTarget', { targetId, flatten: true })
  await send('Page.enable', {}, sessionId)
  await send('Runtime.enable', {}, sessionId)
  const loaded = new Promise(r => listeners.push(m => { if (m.sessionId === sessionId && m.method === 'Page.loadEventFired') r() }))
  await send('Page.navigate', { url: `https://www.linkedin.com${url}` }, sessionId)
  await loaded
  const evaluate = async expr => {
    const r = await send('Runtime.evaluate', { expression: expr, awaitPromise: true, returnByValue: true }, sessionId)
    if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || r.exceptionDetails.text)
    return r.result.value
  }
  return { evaluate, sessionId, close: () => send('Target.closeTarget', { targetId }) }
}

// -- the checks ---------------------------------------------------------------------------------------
const results = []
const check = (c, what, ok, detail = '') => {
  results.push({ name: c.name, what, ok })
  console.log(`${ok ? 'ok  ' : 'FAIL'} ${c.name.padEnd(8)} ${what}${detail ? `: ${detail}` : ''}`)
}
const summary = p => p ? `id=${p.id} described=${p.described} title=${JSON.stringify(p.title)} company=${JSON.stringify(p.company)} text=${p.text?.length}` : 'nothing'
function matches(p, want) {
  const bad = []
  if (!p) return ['nothing returned']
  if (p.id !== want.id) bad.push(`id ${p.id}`)
  if (want.title && p.title !== want.title) bad.push(`title ${JSON.stringify(p.title)}`)
  if (want.company && p.company !== want.company) bad.push(`company ${JSON.stringify(p.company)}`)
  const text = p.text ?? p.description ?? ''
  for (const s of want.has || []) if (!text.includes(s)) bad.push(`text lacks "${s}"`)
  for (const s of want.hasnt || []) if (text.includes(s)) bad.push(`text has "${s}"`)
  return bad
}

async function waitFor(page, expr, ms) {
  for (const end = Date.now() + ms; Date.now() < end; await sleep(200)) if (await page.evaluate(expr)) return true
  return false
}

try {
  for (const c of CASES) {
    const page = await openPage(c.url)
    try {
      // 1. The popup's way: the function's source alone, nothing else loaded.
      let p = await page.evaluate(`(${EXTRACT_FN})(true)`).catch(e => ({ error: e.message }))
      let bad = p.error ? [p.error] : c.miss ? (p.described ? ['described=true'] : [])
        : [...matches(p, c), ...(p.described ? [] : ['described=false'])]
      check(c, 'popup extract', !bad.length, bad.join('; ') || summary(p))
      if (c.notes) check(c, 'optional steps failed, noted', p.notes?.length > 0, JSON.stringify(p.notes))
      if (!p.error && c.more) {
        const lack = c.more.filter(s => !`${p.text}\n\n${p.more ?? ''}`.includes(s))
        check(c, 'more details', !lack.length, lack.length ? `lacks ${lack.map(s => `"${s}"`).join(', ')}` : '')
      }

      // 2. The content script, as Chrome runs it at document_idle.
      await page.evaluate(STUB)
      await page.evaluate(`${EXTRACT}\n;${CAPTURE}\n;true`)
      const cap = id => `window.__jf.store['cap:${id}']`
      if (c.miss) {
        await sleep(3000)
        check(c, 'nothing captured as you browse', !await page.evaluate(`Object.keys(window.__jf.store).some(k => k.startsWith('cap:'))`))
      }
      const got = !c.miss && await waitFor(page, `!!${cap(c.id)}`, 6000)
      let stored = await page.evaluate(cap(c.id))
      if (!c.miss) {
        bad = got ? matches(stored, c) : ['nothing stored within 6 s']
        check(c, 'captured as you browse', !bad.length, bad.join('; ') || `${stored.description.length} chars`)
      }
      if (got && c.more) {
        const lack = c.more.filter(s => !stored.description.includes(s))
        check(c, 'more details stored', !lack.length, lack.length ? `lacks ${lack.map(s => `"${s}"`).join(', ')}` : '')
      }
      if (c.later) {
        const got2 = await waitFor(page, `!!${cap(c.later.id)}`, 8000)
        stored = await page.evaluate(cap(c.later.id))
        bad = got2 ? matches(stored, c.later) : ['nothing stored within 8 s']
        check(c, 'next job captured', !bad.length, bad.join('; '))
        const first = await page.evaluate(cap(c.id))
        bad = matches(first, c)
        check(c, 'first job kept its own text', !bad.length, bad.join('; '))
      }
      // A still page must not be stored again and again.
      if (!c.later && !c.miss) {
        const before = JSON.stringify(await page.evaluate(cap(c.id)))
        await sleep(3000)
        check(c, 'not re-stored while idle', JSON.stringify(await page.evaluate(cap(c.id))) === before)
      }

      // 3. The shortcut (Alt+Shift+K), on an empty store.
      if (HAS_SHORTCUT) {
        await page.evaluate(`(async () => { await chrome.storage.local.remove(Object.keys(window.__jf.store)); window.__jf.flashes.length = 0; window.__jf.warns.length = 0 })()`)
        const id = c.later?.id || c.id
        for (const type of ['rawKeyDown', 'keyUp']) {
          await send('Input.dispatchKeyEvent', { type, modifiers: 1 | 8, code: 'KeyK', key: 'K', windowsVirtualKeyCode: 75 }, page.sessionId)
        }
        await waitFor(page, 'window.__jf.flashes.length > 0', 2000)
        const st = await page.evaluate(`({ stored: ${cap(id)}, flashes: window.__jf.flashes, warns: window.__jf.warns,
          toast: !!document.getElementById('kiasume-toast') })`)
        check(c, 'toast shown', st.toast)
        if (c.miss) {
          const miss = await page.evaluate('window.__jf.store.lastMiss')
          bad = st.stored ? ['stored'] : []
          if (!st.flashes.length || st.flashes.some(f => f.ok)) bad.push(`flash ${JSON.stringify(st.flashes)}`)
          if (!st.warns.some(w => w.startsWith(`[kiasume] nothing captured (step: ${c.miss})`))) bad.push(`warning ${JSON.stringify(st.warns)}`)
          if (miss?.stage !== c.miss) bad.push(`lastMiss ${JSON.stringify(miss)}`)
          check(c, 'shortcut says why', !bad.length, bad.join('; ') || st.warns[0])
        } else {
          bad = st.stored ? matches(st.stored, c.later || c) : [`not stored (${st.warns.join(' | ') || 'no warning'})`]
          if (!st.flashes.some(f => f.ok)) bad.push(`flash ${JSON.stringify(st.flashes)}`)
          check(c, 'shortcut', !bad.length, bad.join('; '))
        }
      }
    } finally {
      await page.close().catch(() => {})
    }
  }
} finally {
  ws.close()
  chrome.kill()
  server.close()
  await new Promise(r => chrome.once('exit', r)).catch(() => {})
  // Chrome's helper processes can still be writing to the profile for a moment after it exits: retry, and
  // never let a leftover temp folder fail a run whose checks passed.
  try {
    fs.rmSync(tmp, { recursive: true, force: true, maxRetries: 10, retryDelay: 200 })
  } catch (e) {
    console.log(`left ${tmp} behind: ${e.message}`)
  }
}

const failed = results.filter(r => !r.ok)
console.log(`\n${results.length - failed.length}/${results.length} checks passed (${EXT})`)
process.exit(failed.length ? 1 : 0)
