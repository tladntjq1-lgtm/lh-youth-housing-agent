import type { Example, NoticeEvent, StreamEvent, UserProfile } from './types'

export async function getExamples(): Promise<{
  events: Example<NoticeEvent>[]
  profiles: Example<UserProfile>[]
}> {
  const res = await fetch('/api/examples')
  if (!res.ok) throw new Error(`예제를 못 불러왔어요 (${res.status})`)
  return res.json()
}

export async function resetThread(threadId: string): Promise<void> {
  await fetch(`/api/threads/${encodeURIComponent(threadId)}`, { method: 'DELETE' })
}

// POST 응답의 SSE(data: ...) 줄을 하나씩 읽어 onEvent로 넘긴다
async function stream(url: string, body: unknown, onEvent: (e: StreamEvent) => void) {
  const res = await fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  if (!res.ok || !res.body) {
    const text = await res.text().catch(() => '')
    throw new Error(`요청 실패 (${res.status}) ${text}`)
  }
  const reader = res.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  for (;;) {
    const { done, value } = await reader.read()
    if (done) break
    buffer += decoder.decode(value, { stream: true })
    const parts = buffer.split('\n\n')
    buffer = parts.pop() ?? ''
    for (const part of parts) {
      const line = part.split('\n').find((l) => l.startsWith('data: '))
      if (line) onEvent(JSON.parse(line.slice(6)) as StreamEvent)
    }
  }
}

export function runEvent(eventId: string, profileId: string, onEvent: (e: StreamEvent) => void) {
  return stream('/api/runs', { event_id: eventId, profile_id: profileId }, onEvent)
}

export function sendApproval(
  threadId: string,
  approval: 'approved' | 'rejected',
  onEvent: (e: StreamEvent) => void,
) {
  return stream(`/api/threads/${encodeURIComponent(threadId)}/approval`, { approval }, onEvent)
}
