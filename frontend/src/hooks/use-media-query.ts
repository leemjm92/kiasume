import { useSyncExternalStore } from 'react'

/** true while the media query matches, e.g. useMediaQuery('(min-width: 1024px)') */
export function useMediaQuery(query: string) {
  return useSyncExternalStore(
    l => { const m = matchMedia(query); m.addEventListener('change', l); return () => m.removeEventListener('change', l) },
    () => matchMedia(query).matches,
  )
}

export const useIsDesktop = () => useMediaQuery('(min-width: 1024px)')
