// Open/closed state of a collapsible, remembered in localStorage across postings and reloads.
import { useState } from 'react'

export function usePersistedOpen(key: string, fallback: boolean) {
  const [open, setOpen] = useState(() => {
    const saved = localStorage.getItem(key)
    return saved === null ? fallback : saved === '1'
  })
  function set(next: boolean) {
    localStorage.setItem(key, next ? '1' : '0')
    setOpen(next)
  }
  return [open, set] as const
}
