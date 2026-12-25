// Beside a Save button: the saved copy changed (another device, an accepted proposal) under unsaved edits.
import { Button } from '@/components/ui/button'

export function EditConflict({ show, onReload }: { show: boolean; onReload: () => void }) {
  if (!show) return null
  return (
    <span className="flex flex-wrap items-center gap-1 text-xs text-amber-700 dark:text-amber-400">
      The saved version changed while you were editing; Save replaces it.
      <Button size="sm" variant="ghost" onClick={() => { if (confirm('Drop your unsaved edits and load the saved version?')) onReload() }}>
        Load it instead</Button>
    </span>
  )
}
