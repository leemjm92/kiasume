// Light / dark theme stored in localStorage, applied as `.dark` on <html>.
import { useSyncExternalStore } from 'react'

export type Theme = 'light' | 'dark'
const KEY = 'jf-theme'
const listeners = new Set<() => void>()

function current(): Theme {
  return document.documentElement.classList.contains('dark') ? 'dark' : 'light'
}

export function initTheme() {
  const saved = localStorage.getItem(KEY) as Theme | null
  const theme = saved ?? (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light')
  document.documentElement.classList.toggle('dark', theme === 'dark')
}

export function setTheme(theme: Theme) {
  localStorage.setItem(KEY, theme)
  document.documentElement.classList.toggle('dark', theme === 'dark')
  listeners.forEach(l => l())
}

export function useTheme() {
  const theme = useSyncExternalStore(l => { listeners.add(l); return () => listeners.delete(l) }, current)
  return { theme, setTheme, toggle: () => setTheme(theme === 'dark' ? 'light' : 'dark') }
}
