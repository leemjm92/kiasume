// Keeps the toolbar badge at the number of postings captured (capture.js stores them as "cap:<id>").
const PREFIX = 'cap:'

async function updateBadge() {
  const keys = chrome.storage.local.getKeys
    ? await chrome.storage.local.getKeys()
    : Object.keys(await chrome.storage.local.get(null))
  const n = keys.filter(k => k.startsWith(PREFIX)).length
  await chrome.action.setBadgeBackgroundColor({ color: '#2f5d50' })
  await chrome.action.setBadgeText({ text: n ? (n > 999 ? '999+' : String(n)) : '' })
}

chrome.storage.onChanged.addListener((changes, area) => {
  if (area === 'local' && Object.keys(changes).some(k => k.startsWith(PREFIX))) updateBadge()
})
chrome.runtime.onStartup.addListener(updateBadge)
chrome.runtime.onInstalled.addListener(updateBadge)

// The shortcut was pressed on a LinkedIn tab: flash the badge too, in case the page blocks the toast.
chrome.runtime.onMessage.addListener(msg => {
  if (msg?.type !== 'flash') return
  chrome.action.setBadgeBackgroundColor({ color: msg.ok ? '#2f5d50' : '#a33a2a' })
  chrome.action.setBadgeText({ text: msg.ok ? '✓' : '!' })
  setTimeout(updateBadge, 1500)
})
