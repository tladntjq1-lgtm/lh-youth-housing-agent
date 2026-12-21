import type {
  AskAnswer,
  Example,
  HistoryItem,
  NoticeEvent,
  ParsedConditions,
  Scenario,
  SearchResult,
  StreamEvent,
  UserProfile,
} from './types'

// 브라우저마다 게스트 ID를 하나 만들어 둔다 (#12). 새로고침해도 승인 대기를 이어 갈 수 있게 저장한다.
// 서버는 이 ID로 스레드를 나눠서, 같은 예제 프로필을 여러 브라우저에서 써도 결과가 섞이지 않는다.
const GUEST_KEY = 'lh-guest-id'

function makeGuestId(): string {
  const raw = globalThis.crypto?.randomUUID?.() ?? `${Date.now()}${Math.random()}`
  return `g${raw.replace(/[^A-Za-z0-9]/g, '').slice(0, 15)}`
}

export const guestId: string = (() => {
  try {
    const saved = localStorage.getItem(GUEST_KEY)
    if (saved && /^[A-Za-z0-9_-]{6,40}$/.test(saved)) return saved
    const id = makeGuestId()
    localStorage.setItem(GUEST_KEY, id)
    return id
  } catch {
    return makeGuestId()
  }
})()

const GUEST_HEADER = { 'X-Guest-Id': guestId }

// 서버와 같은 규칙: "{게스트}~{프로필 user_id}:{pan_id}"
export function threadIdFor(profileUserId: string, panId: string): string {
  return `${guestId}~${profileUserId}:${panId}`
}

export async function getExamples(): Promise<{
  events: Example<NoticeEvent>[]
  profiles: Example<UserProfile>[]
  questions?: string[]
}> {
  const res = await fetch('/api/examples')
  if (!res.ok) throw new Error(`예제를 못 불러왔어요 (${res.status})`)
  return res.json()
}

export async function getScenarios(): Promise<Scenario[]> {
  const res = await fetch('/api/scenarios')
  if (!res.ok) throw new Error(`시나리오를 못 불러왔어요 (${res.status})`)
  return (await res.json()).scenarios
}

// 판정 기록 (정정으로 무효가 된 승인 등). 횟수 제한에 세지 않는다.
export async function getHistory(threadId: string): Promise<HistoryItem[]> {
  const res = await fetch(`/api/threads/${encodeURIComponent(threadId)}`, { headers: GUEST_HEADER })
  if (!res.ok) return []
  return (await res.json()).history ?? []
}

export async function resetThread(threadId: string): Promise<void> {
  await fetch(`/api/threads/${encodeURIComponent(threadId)}`, {
    method: 'DELETE',
    headers: GUEST_HEADER,
  })
}

// 판정 보고서 (#91). 손님 헤더가 필요해 링크 대신 받아서 파일로 저장한다.
export async function downloadReport(threadId: string, panId: string): Promise<void> {
  const res = await fetch(`/api/threads/${encodeURIComponent(threadId)}/report`, {
    headers: GUEST_HEADER,
  })
  if (!res.ok) throw new Error(await failMessage(res))
  const url = URL.createObjectURL(await res.blob())
  const a = document.createElement('a')
  a.href = url
  a.download = `lh-report-${panId}.md`
  a.click()
  URL.revokeObjectURL(url)
}

async function failMessage(res: Response): Promise<string> {
  const text = await res.text().catch(() => '')
  let detail = text
  try {
    const body = JSON.parse(text) as { detail?: unknown }
    if (typeof body.detail === 'string') detail = body.detail
  } catch {
    // JSON이 아니면 본문 그대로
  }
  // 횟수 제한(429)은 안내 문장만 보여 준다 (#22)
  return res.status === 429 ? detail : `요청 실패 (${res.status}) ${detail}`
}

// 자격 질문 (#26). 판정 기록은 남기지 않고 답만 받는다.
export async function askQuestion(
  eventId: string,
  profileId: string,
  question: string,
  profile?: UserProfile | null,
): Promise<AskAnswer> {
  const res = await fetch('/api/ask', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', ...GUEST_HEADER },
    body: JSON.stringify({
      event_id: eventId,
      profile_id: profileId,
      question,
      profile: profile ?? null,
    }),
  })
  if (!res.ok) throw new Error(await failMessage(res))
  return res.json()
}

// POST 응답의 SSE(data: ...) 줄을 하나씩 읽어 onEvent로 넘긴다
async function stream(url: string, body: unknown, onEvent: (e: StreamEvent) => void) {
  const res = await fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', ...GUEST_HEADER },
    body: JSON.stringify(body),
  })
  if (!res.ok || !res.body) throw new Error(await failMessage(res))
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

// profile을 주면 예제 대신 직접 넣은 조건으로 판정한다 (#19)
export function runEvent(
  eventId: string,
  profileId: string,
  onEvent: (e: StreamEvent) => void,
  profile?: UserProfile | null,
) {
  return stream(
    '/api/runs',
    { event_id: eventId, profile_id: profileId, profile: profile ?? null },
    onEvent,
  )
}

export function sendApproval(
  threadId: string,
  approval: 'approved' | 'rejected',
  onEvent: (e: StreamEvent) => void,
) {
  return stream(`/api/threads/${encodeURIComponent(threadId)}/approval`, { approval }, onEvent)
}

// 조건 검색 (#19). 모델을 부르지 않아 횟수 제한에 세지 않는다. 숨긴 공고도 이유와 함께 온다.
export async function searchNotices(
  profile: Omit<UserProfile, 'user_id'>,
  today: string,
): Promise<SearchResult> {
  const res = await fetch('/api/open-notices', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ profile, today: today || null, include_hidden: true }),
  })
  if (!res.ok) throw new Error(await failMessage(res))
  return res.json()
}

// 화면이 쓰는 공개 설정 (#48): 카카오톡 채널 채팅방 주소, 메일 보내기가 켜져 있는지 (#112)
export async function getConfig(): Promise<{
  kakao_channel_url: string | null
  mail_enabled?: boolean
}> {
  const res = await fetch('/api/config')
  if (!res.ok) return { kakao_channel_url: null, mail_enabled: false }
  return res.json()
}

// 승인한 공고의 캘린더 파일과 판정 보고서를 메일로 받기 (#112). 주소는 서버가 저장하지 않는다.
export async function sendMail(threadId: string, to: string): Promise<{ to: string }> {
  const res = await fetch(`/api/threads/${encodeURIComponent(threadId)}/mail`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', ...GUEST_HEADER },
    body: JSON.stringify({ to }),
  })
  if (!res.ok) throw new Error(await failMessage(res))
  return res.json()
}

// 한 줄 조건 읽기 (#19). 카카오와 같은 규칙으로 읽어 프로필로 돌려준다. 저장하지 않는다.
export async function parseConditions(text: string): Promise<ParsedConditions> {
  const res = await fetch('/api/parse-conditions', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ text }),
  })
  if (!res.ok) throw new Error(await failMessage(res))
  return res.json()
}
