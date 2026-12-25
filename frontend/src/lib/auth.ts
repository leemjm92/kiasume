// Who is logged in. `useMe` is null when nobody is (then the home page asks for a profile and password).
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect } from 'react'
import { api, ApiError, LOGGED_OUT } from './api'
import { unsavedNotes } from './mark'

export type Me = { id: string; name: string; is_admin: boolean; onboarded: boolean }
export type Profile = { id: string; name: string; is_admin: boolean; has_password: boolean }

export function useMe() {
  const qc = useQueryClient()
  const q = useQuery({
    queryKey: ['me'], staleTime: Infinity, retry: false,
    queryFn: async () => {
      try { return await api<Me>('/api/auth/me', undefined, { quiet: true, retries: 1 }) } catch (e) {
        if (e instanceof ApiError && e.status === 401) return null
        throw e
      }
    },
  })
  useEffect(() => {
    const out = () => switchTo(qc, null)
    window.addEventListener(LOGGED_OUT, out)
    return () => window.removeEventListener(LOGGED_OUT, out)
  }, [qc])
  return q
}

// Switching profile: keep the `me` query (the root screen watches it), drop everyone else's data.
function switchTo(qc: ReturnType<typeof useQueryClient>, me: Me | null) {
  unsavedNotes.clear()
  qc.removeQueries({ predicate: q => q.queryKey[0] !== 'me' })
  qc.setQueryData(['me'], me)
}

export function useSignedIn() {
  const qc = useQueryClient()
  return (me: Me) => switchTo(qc, me)
}

export async function logout(qc: ReturnType<typeof useQueryClient>) {
  await api('/api/auth/logout', {})
  switchTo(qc, null)
}
