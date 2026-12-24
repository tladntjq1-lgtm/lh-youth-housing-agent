// 로그인 (#150): 이메일 인증번호. 세션은 HttpOnly 쿠키라 화면은 /api/auth/me로 상태만 안다.
// 카카오 로그인은 나중에 providers.kakao가 켜지면 붙인다.
import { useSyncExternalStore } from 'react'

export type User = { user_id: string; email: string; provider: string }

let current: User | null = null
let loaded = false
const listeners = new Set<() => void>()

function set(u: User | null) {
  current = u
  loaded = true
  listeners.forEach((f) => f())
}

async function fail(res: Response): Promise<string> {
  try {
    const body = await res.json()
    if (typeof body.detail === 'string') return body.detail
  } catch {
    // 본문이 JSON이 아니면 아래 문장
  }
  return `요청이 실패했어요 (${res.status})`
}

export async function loadMe(): Promise<void> {
  try {
    const res = await fetch('/api/auth/me')
    set(res.ok ? (await res.json()).user : null)
  } catch {
    set(null)
  }
}

export async function startLogin(
  email: string,
): Promise<{ to: string; mock?: boolean; code?: string }> {
  const res = await fetch('/api/auth/email/start', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ email }),
  })
  if (!res.ok) throw new Error(await fail(res))
  return res.json()
}

export async function verifyLogin(email: string, code: string): Promise<void> {
  const res = await fetch('/api/auth/email/verify', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ email, code }),
  })
  if (!res.ok) throw new Error(await fail(res))
  set((await res.json()).user)
}

export async function logout(): Promise<void> {
  await fetch('/api/auth/logout', { method: 'POST' })
  set(null)
}

export function useUser(): { user: User | null; loaded: boolean } {
  const user = useSyncExternalStore(
    (f) => {
      listeners.add(f)
      return () => listeners.delete(f)
    },
    () => current,
  )
  return { user, loaded }
}
