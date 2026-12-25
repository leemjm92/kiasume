// What must hold on every screen, whatever is clicked, typed, resized, reloaded or gone back to.
// Run by run.sh against serve.py's made-up data; report.py prints each distinct violation once, so an
// extractor returns what a person needs to find the culprit (never a bare count), and `reached` says
// what a run got to. Not named .spec.ts: it isn't a Playwright file.
import { always, eventually, now } from "@antithesishq/bombadil"
import { weighted } from "@antithesishq/bombadil/actions"
import { actions, extract, registerCustomAction } from "@antithesishq/bombadil/browser"
import { defaultActions } from "@antithesishq/bombadil/browser/defaults"
export { noConsoleErrors, noUncaughtExceptions, noUnhandledPromiseRejections } from "@antithesishq/bombadil/browser/defaults/properties"

// Extractors run in the page, one by one, but may call these.
const squash = (s: string | null | undefined, n = 60) => (s ?? "").replace(/\s+/g, " ").trim().slice(0, n)
/** An element as a person would look for it in the source: its tag and attributes, and the words around it. */
function describe(el: Element): string {
  const attrs = ["id", "type", "role", "name", "autocomplete", "href", "placeholder"].flatMap(a =>
    el.getAttribute(a) ? [`${a}=${squash(el.getAttribute(a), 40)}`] : [])
  const own = squash((el as HTMLElement).innerText)
  let box = el.parentElement
  while (box && squash(box.innerText) === own) box = box.parentElement
  return `<${[el.tagName.toLowerCase(), ...attrs].join(" ")}>${own && ` "${own}"`} near "${squash(box?.innerText)}"`
}
/** The name a screen reader has for a control (the parts of the accname rules this app can meet). */
function nameOf(el: HTMLElement): string {
  const ids = (el.getAttribute("aria-labelledby") ?? "").split(/\s+/).filter(Boolean)
  const labels = Array.from((el as HTMLInputElement).labels ?? [])
  // A field's own text is its value, not its name. innerText: words hidden on a phone don't count.
  const field = el.matches("input, textarea, select, [role='combobox'], [role='textbox']")
  return [
    ...ids.map(id => el.ownerDocument.getElementById(id)?.textContent), el.getAttribute("aria-label"),
    ...labels.map(l => l.innerText), field ? "" : el.innerText,
    ...(field ? [] : Array.from(el.querySelectorAll("img[alt], [aria-label]")).map(x => x.getAttribute("alt") ?? x.getAttribute("aria-label"))),
    el.getAttribute("title"), el.getAttribute("placeholder"),
  ].map(x => (x ?? "").trim()).join("")
}

const text = extract(s => squash(s.document.body?.innerText, 300))
const loading = extract(s => s.document.querySelector("[data-slot='skeleton']") !== null)
/** What sticks out to the right when the page scrolls sideways: the innermost culprits. */
const stickingOut = extract(s => {
  const root = s.document.documentElement, width = s.window.innerWidth, left = root.getBoundingClientRect().left
  if (root.scrollWidth - width <= 1) return []
  const out = Array.from(s.document.body.querySelectorAll("*")).filter(el => {
    const at = el.getBoundingClientRect()
    // scrollWidth: a long word sticks out of a box that is itself narrow enough.
    const spills = !el.matches("input, textarea, select") && s.window.getComputedStyle(el).overflowX === "visible" ? at.left + el.scrollWidth : -Infinity
    if (!at.width || Math.max(at.right, spills) - left <= width + 1) return false
    for (let p: Element | null = el; p && p !== s.document.body; p = p.parentElement) {
      const style = s.window.getComputedStyle(p)
      if (style.position === "fixed" || (p !== el && style.overflowX !== "visible")) return false
    }
    return true
  })
  const inner = out.filter(el => !out.some(x => x !== el && el.contains(x)))
  // None: something absolutely positioned got out of a clipping parent, so name whatever reaches furthest.
  const furthest = () => Array.from(s.document.body.querySelectorAll("*")).filter(el => s.window.getComputedStyle(el).position === "absolute")
    .sort((a, b) => b.getBoundingClientRect().right - a.getBoundingClientRect().right).slice(0, 1)
  const named = (inner.length ? inner.slice(0, 3) : furthest()).map(el => `${describe(el)} [${width < 640 ? "phone" : "wide"}]`)
  return named.length ? named : ["(nothing found that sticks out)"]
})
const serverErrors = extract(s => s.window.performance.getEntriesByType("resource")
  .filter(e => Number(Reflect.get(e, "responseStatus")) >= 500)
  .map(e => `${Reflect.get(e, "responseStatus")} ${new URL(e.name).pathname}`))
const unnamed = extract(s => Array.from(s.document.querySelectorAll<HTMLElement>(
  "button, a[href], input:not([type='hidden']), textarea, select, [role='combobox'], [role='switch'], [role='slider'], [role='menuitem'], [role='tab']"))
  .filter(el => el.checkVisibility({ visibilityProperty: true }) && !el.closest("[aria-hidden='true'], [inert]") && !nameOf(el)).map(describe))
/** Bad values that reached the page, with the words around them. */
const nonsense = extract(s => squash((s.document.body?.innerText ?? "")
  .match(/.{0,30}(\b(undefined|NaN|Invalid Date)\b|\[object Object\]|(^|\s)-\d+ d\b).{0,20}/m)?.[0]) || null)
/** A selected tab that is disabled: its panel can't be what the person asked for. */
const deadTab = extract(s => squash(s.document.querySelector("[role='tab'][aria-selected='true'][disabled]")?.textContent) || null)
/** The list's "12 postings" and the rows below it (none are listed for 0). */
const queueCount = extract(s => {
  const said = Array.from(s.document.querySelectorAll("section span.tabular")).find(e => /^\d+ postings$/.test(e.textContent ?? ""))
  if (!said) return null
  return { said: parseInt(said.textContent!), rows: said.closest("section")!.querySelectorAll("ul.divide-y > li").length }
})

export const neverBlank = always(now(() => text.current === "").implies(eventually(() => text.current !== "").within(8, "seconds")))
export const loadingEnds = always(now(() => loading.current).implies(eventually(() => !loading.current).within(20, "seconds")))
export const noServerErrors = always(() => serverErrors.current.length === 0)
export const noSidewaysScroll = always(() => stickingOut.current.length === 0)
export const everyControlHasAName = always(() => unnamed.current.length === 0)
export const noNonsense = always(() => nonsense.current === null)
export const selectedTabWorks = always(() => deadTab.current === null)
export const queueCountMatches = always(() => queueCount.current === null || queueCount.current.said === queueCount.current.rows)

// Not a property: report.py lists these, so a screen or state nothing reached is noticed. `now` keeps it in the trace.
const reached = extract(s => {
  const all = (sel: string) => Array.from(s.document.querySelectorAll<HTMLElement>(sel)).map(e => squash(e.innerText, 50)).filter(Boolean)
  const rows = queueCountShown(s.document) ? [/\b0 postings/.test(s.document.body.innerText) ? "an empty list" : "a list of postings"] : []
  return [
    ...all("ol > li.bg-primary").map(t => `onboarding step ${t}`), ...all("[role='dialog'] h2").map(t => `dialog ${t}`),
    ...all("[role='tab'][aria-selected='true']").map(t => `tab ${t}`), ...all("[data-sonner-toast]").map(t => `toast ${t}`),
    ...all("[role='menu']").map(() => "a menu"), ...(s.document.querySelector("[data-slot='skeleton']") ? ["a skeleton"] : []),
    ...(s.document.querySelector("[role='progressbar']") ? ["a running job"] : []), ...rows,
    ...(s.document.body?.innerText.trim() ? [] : ["a blank page"]),
  ]
})
export const reachedIsRecorded = always(() => reached.current.length >= 0)

// Signing in: a profile is picked by clicking; the password is typed for it (random ones only wait).
const asksPassword = extract(s => s.document.querySelector("input[type='password'][autocomplete='current-password'][placeholder='Password']") !== null)
const canSubmit = extract(s => !Array.from(s.document.querySelectorAll("form button[type='submit']")).some(b => (b as HTMLButtonElement).disabled
  && (s.document.querySelector("input[type='password']") as HTMLInputElement | null)?.value))
const forgot = extract(s => s.document.querySelector("input[placeholder='New password']") !== null)
const signIn = registerCustomAction("signIn", async (document: Document) => {
  const input = document.querySelector<HTMLInputElement>("input[type='password']")
  if (!input) return
  Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, "bombadil-pass")
  input.dispatchEvent(new Event("input", { bubbles: true }))
  await new Promise(r => setTimeout(r, 50))
  document.querySelector<HTMLButtonElement>("form button[type='submit']")?.click()
})
const leaveReset = registerCustomAction("leaveReset", async (document: Document) => {
  Array.from(document.querySelectorAll("button")).find(b => b.textContent === "I remember it")?.click()
})
const gate = actions(() => forgot.current ? [leaveReset()] : asksPassword.current ? (canSubmit.current ? [signIn()] : ["Wait" as const]) : [])
const signedOut = () => asksPassword.current || forgot.current

// Files run.sh makes. The real ones reach what comes after an upload, the others the refusals.
const fixtures = "/tmp/kiasume-bombadil-fixtures"
const upload = (selector: string, ...files: string[]) => files.map(f => ({ SetFileInputFiles: { selector, files: [`${fixtures}/${f}`] } }))
const PDF = "input[type='file'][accept='application/pdf']", ZIP = "input[type='file'][accept^='.zip']"
const takesPdf = extract(s => s.document.querySelector("input[type='file'][accept='application/pdf']") !== null)
const takesZip = extract(s => s.document.querySelector("input[type='file'][accept^='.zip']") !== null)
const uploads = actions(() => [
  ...(takesPdf.current ? upload(PDF, "resume.pdf", "resume.pdf", "not-a.pdf") : []),
  ...(takesZip.current ? upload(ZIP, "capture.zip", "not-a.zip") : []),
])

// The triage shortcuts (j k n and the marks), which work without a focused field.
const onJobs = extract(s => s.window.location.pathname === "/" && queueCountShown(s.document))
function queueCountShown(d: Document) { return /\d+ postings/.test(d.body?.innerText ?? "") }
const shortcuts = actions(() => onJobs.current ? [74, 75, 78, 81, 87, 69, 82, 84, 27].map(code => ({ PressKey: { code } })) : [])

// Clicks wander off: back to the screen this run is about now and then.
const path = extract(s => s.window.location.pathname)
let start: string | null = null
const goTo = registerCustomAction("goTo", async (_: Document, window: Window, to: string) => { window.location.assign(to) })
const comeBack = actions(() => { start ??= path.current; return path.current === start ? [] : [goTo(start)] })

// Sam finishes onboarding once and would then only triage: send them back to its last step (Back leads to the others).
const onboarded = extract(s => s.document.querySelector("[aria-label='Signed in as Sam Lim']") !== null)
const onboardAgain = registerCustomAction("onboardAgain", async (_: Document, window: Window) => {
  await window.fetch("/api/me/settings", { method: "POST", headers: { "Content-Type": "application/json" }, body: '{"onboarded":false}' })
  window.location.assign("/")
})
const again = actions(() => onboarded.current ? [onboardAgain()] : [])

// A phone run (run.sh gives those another height) stays a phone: only widths below the `sm` breakpoint.
const phone = extract(s => s.window.innerHeight < 860)
const explore = defaultActions.filter(a => !(phone.current && typeof a === "object" && "SetViewport" in a && Number(a.SetViewport.width) > 640))

// Signing out is one click among few on some screens (onboarding), so it gets a tenth of its share.
const signsOut = (a: unknown) => /"(Log out|Switch profile)"/.test(JSON.stringify(a))
// Onboarding's way forward is one button among the resume's fifty fields, so it gets a share of its own.
const movesOn = (a: unknown) => /"(Looks right|Suggest my setup|Finish)"/.test(JSON.stringify(a))
const wait = actions(() => ["Wait"])  // a run ends when nothing at all is possible, e.g. on a blank page

export const everything = weighted([
  [100, gate], [1, wait],
  [100, weighted([[270, explore.filter(a => !signsOut(a))], [30, explore], [40, explore.filter(movesOn)], [30, shortcuts], [40, uploads], [8, comeBack], [20, again]])
    .when(() => !signedOut())],
])
