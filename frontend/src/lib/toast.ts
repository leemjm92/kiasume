// Thin wrapper so lib code can raise toasts without importing UI; rendered by <Toaster/> (sonner).
import { toast as sonner } from 'sonner'

export function toast(msg: string, kind: 'error' | 'info' | 'success' = 'error') {
  if (kind === 'error') sonner.error(msg, { duration: 7000 })
  else if (kind === 'success') sonner.success(msg)
  else sonner(msg)
}
