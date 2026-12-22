import { useEffect, useState } from 'react'
import Login from './Login'
import {
  askQuestion,
  downloadReport,
  getConfig,
  getExamples,
  getHistory,
  getScenarios,
  parseConditions,
  resetThread,
  runEvent,
  sendApproval,
  sendMail,
  threadIdFor,
} from './api'
import MapHome from './MapHome'
import NoticeSearch from './NoticeSearch'
import type {
  Action,
  AskAnswer,
  Decision,
  Example,
  Expect,
  HistoryItem,
  NoticeEvent,
  OutboxItem,
  Result,
  Scenario,
  ScenarioStep,
  StreamEvent,
  UserProfile,
} from './types'

const MINE = 'me' // 내 조건 (직접 넣기)

const ACTION_LABEL = {
  ACTION: { text: '알림: 신청할 수 있어요', tone: 'action' },
  SILENT: { text: '조용히 넘김: 알릴 일 없음', tone: 'silent' },
  HOLD: { text: '보류: 정보가 더 필요해요', tone: 'hold' },
} as const

const RESULT_LABEL: Record<Result, string> = { pass: '충족', fail: '미충족', unknown: '확인 필요' }
const APPROVAL_LABEL: Record<string, string> = {
  none: '승인 필요 없음',
  pending: '승인 대기',
  approved: '승인해서 캘린더 만듦',
  rejected: '거절해서 캘린더 안 만듦',
  invalidated: '정정으로 무효 (캘린더 안 만듦)',
}
// 재생할 때 단계 사이에 쉬는 시간. 발표에서 화면이 바뀌는 걸 볼 수 있게.
const PAUSE_MS = 1500
const WEEK = ['일', '월', '화', '수', '목', '금', '토']

function won(n?: number | null) {
  return n == null ? '모름' : `${n.toLocaleString('ko-KR')}원`
}

function when(iso?: string | null) {
  if (!iso) return ''
  const d = new Date(iso)
  const hh = String(d.getHours()).padStart(2, '0')
  const mm = String(d.getMinutes()).padStart(2, '0')
  return `${d.getMonth() + 1}/${d.getDate()}(${WEEK[d.getDay()]}) ${hh}:${mm}`
}

// 서울 예제 공고는 접수가 12/16에 끝났고, 12/15에 받은 것으로 판정한다
function isDated(e: NoticeEvent) {
  return e.region.startsWith('서울') && !!e.apply_end?.startsWith('2026-12-16')
}

// 서울 매입임대의 정정 v2는 실제 정정이 아니라 시연용으로 만든 것이다
function isMadeUp(e: NoticeEvent) {
  return e.event_id === 'evt-2015122300021160-v2'
}

function sleep(ms: number) {
  return new Promise((r) => setTimeout(r, ms))
}

// 재생 한 단계에서 실제로 일어난 일. scenarios.json의 expect와 비교한다.
interface Got {
  action: Action | null
  waiting: string | null
  searched: boolean
  outbox: number
  invalidated: number
}

interface ReplayLine {
  text: string
  ok: boolean
  misses: string[]
}

function compare(expect: Expect | undefined, got: Got): string[] {
  const misses: string[] = []
  if (!expect) return misses
  if (expect.action !== undefined && expect.action !== got.action)
    misses.push(`판정 ${expect.action} 기대, 실제 ${got.action ?? '없음'}`)
  if (expect.waiting !== undefined && expect.waiting !== (got.waiting !== null))
    misses.push(expect.waiting ? '승인 대기가 없음' : '승인 대기가 남음')
  if (expect.searched !== undefined && expect.searched !== got.searched)
    misses.push(expect.searched ? '검색을 안 함' : '검색을 함')
  if (expect.outbox !== undefined && expect.outbox !== got.outbox)
    misses.push(`캘린더 ${expect.outbox}건 기대, 실제 ${got.outbox}건`)
  if (expect.invalidated !== undefined && expect.invalidated !== got.invalidated)
    misses.push(`무효 ${expect.invalidated}건 기대, 실제 ${got.invalidated}건`)
  return misses
}

function describe(step: ScenarioStep, got: Got, events: Example<NoticeEvent>[]): string {
  if (step.type === 'approval') {
    const what = step.value === 'approved' ? '승인' : '거절'
    return `${what} → 캘린더 ${got.outbox}건`
  }
  const ev = events.find((e) => e.id === step.event_id)?.data
  const kind = ev?.event_type === 'correction' ? `정정 공고(v${ev.version})` : '공고'
  let text = `${step.profile_id}에게 ${kind} 도착 → ${got.action ?? '판정 없음'}`
  if (!got.searched) text += ', 검색 안 함'
  if (got.invalidated) text += `, 이전 승인 ${got.invalidated}건 무효`
  if (got.waiting) text += ', 승인 대기'
  return text
}

function ProfileSummary({ p }: { p: UserProfile }) {
  return (
    <dl className="profile">
      <dt>생년월일</dt>
      <dd>{p.birth_date ?? '모름'}</dd>
      <dt>혼인·주택</dt>
      <dd>
        {p.is_married ? '기혼' : '미혼'} · {p.is_homeless ? '무주택' : '주택 소유'}
      </dd>
      <dt>월소득</dt>
      <dd>
        {won(p.monthly_income)} ({p.household_size}인 가구)
      </dd>
      <dt>총자산·자동차</dt>
      <dd>
        {won(p.total_assets)} · {won(p.car_value)}
      </dd>
      <dt>부모 정보</dt>
      <dd>
        {p.parents.included
          ? `월 ${won(p.parents.monthly_income)}, ${p.parents.household_size}명`
          : '입력 안 함'}
      </dd>
      <dt>사는 곳</dt>
      <dd>{[p.current_region, p.current_place].filter(Boolean).join(' ') || '모름'}</dd>
      <dt>희망 지역</dt>
      <dd>{[...(p.wanted_places ?? []), ...p.wanted_regions].join(', ') || '전체'}</dd>
    </dl>
  )
}

const OVERRIDE_LABEL: Record<string, string> = {
  NO_MODEL: '설명 모델을 부르지 않아 코드 문장을 썼어요',
  MODEL_ERROR: '설명 모델 호출이 실패해 코드 문장을 썼어요',
  EMPTY_PROPOSAL: '모델이 빈 문장을 줘 코드 문장을 썼어요',
  WRONG_ACTION: '모델 문장이 판정과 다른 결과를 말해 버렸어요',
  UNKNOWN_NUMBERS: '모델 문장에 판정에 없는 숫자가 있어 버렸어요',
}

// 설명 검증 기록 (#91): 판정은 코드가, 설명 문장만 모델이 쓰고 서버가 확인한다
function CheckLine({ c }: { c?: Decision['explanation_check'] }) {
  if (!c) return null
  if (c.overrides.length === 0)
    return (
      <p className="server-check small">
        서버 확인: 모델 설명에 판정과 다른 내용이 없어 그대로 썼어요.
      </p>
    )
  return (
    <details className="server-check small">
      <summary>
        서버 확인:{' '}
        {c.overrides
          .map((o) => {
            const [key, detail] = o.split(':')
            return (OVERRIDE_LABEL[key] ?? key) + (detail ? ` (${detail})` : '')
          })
          .join(', ')}
      </summary>
      {c.proposal && <blockquote>모델 제안(쓰지 않음): {c.proposal}</blockquote>}
    </details>
  )
}

function DecisionCard({ d }: { d: Decision }) {
  const label = ACTION_LABEL[d.action]
  const changed = new Set(d.changed_pages ?? [])
  const fixed = (page?: number) =>
    page != null && changed.has(page) ? <span className="chip unknown">정정</span> : null
  return (
    <section className={`card decision ${label.tone}`}>
      <div className="decision-head">
        <span className={`badge ${label.tone}`}>{d.action}</span>
        <h2>
          {label.text}
          {d.eligible_rank ? ` (${d.eligible_rank}순위)` : ''}
        </h2>
      </div>
      <p className="reason">{d.reason}</p>
      {changed.size > 0 && (
        <p className="changed small">
          정정으로 바뀐 공고문 쪽: {[...changed].map((p) => `${p}쪽`).join(', ')}. 이 쪽을 근거로 한
          항목에 '정정' 표시를 했어요.
        </p>
      )}

      {d.eligibility.length > 0 && (
        <table className="criteria">
          <thead>
            <tr>
              <th>항목</th>
              <th>결과</th>
              <th>내 조건</th>
              <th>공고 기준</th>
              <th>근거</th>
            </tr>
          </thead>
          <tbody>
            {d.eligibility.map((c) => (
              <tr key={c.criterion}>
                <td>
                  {c.criterion} {fixed(c.citation?.page)}
                </td>
                <td>
                  <span className={`chip ${c.result}`}>{RESULT_LABEL[c.result]}</span>
                </td>
                <td>{c.user_value}</td>
                <td>{c.rule}</td>
                <td>
                  {c.citation ? (
                    <details>
                      <summary>공고문 {c.citation.page}쪽</summary>
                      <blockquote>{c.citation.quote}</blockquote>
                    </details>
                  ) : (
                    <span className="muted">근거 없음</span>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      {d.missing_info.length > 0 && (
        <div className="missing">
          <h3>더 필요한 정보</h3>
          <ul>
            {d.missing_info.map((m) => (
              <li key={m}>{m}</li>
            ))}
          </ul>
        </div>
      )}

      {d.action === 'ACTION' && (
        <div className="grid2">
          <div>
            <h3>준비 서류</h3>
            <ul className="checklist">
              {d.documents.map((doc) => (
                <li key={doc.name}>
                  <input type="checkbox" aria-label={doc.name} /> {doc.name}
                  {doc.citation && <span className="muted"> · {doc.citation.page}쪽</span>}{' '}
                  {fixed(doc.citation?.page)}
                </li>
              ))}
            </ul>
          </div>
          <div>
            <h3>일정</h3>
            <ul className="schedule">
              {d.schedule.map((s) => (
                <li key={s.name}>
                  <strong>
                    {s.name} {fixed(s.citation?.page)}
                  </strong>
                  <span>
                    {when(s.start)}
                    {s.end ? ` ~ ${when(s.end)}` : ''}
                  </span>
                </li>
              ))}
            </ul>
          </div>
        </div>
      )}
      <CheckLine c={d.explanation_check} />
      <p className="meta">
        판정 {d.decision_id}
        {d.model ? ` · 설명 모델 ${d.model}` : ''}
      </p>
    </section>
  )
}

type Tab = 'map' | 'search' | 'alert'

// 왼쪽 메뉴 (#148). 접으면 아이콘만, 펼치면 이름과 설명
const NAV: { key: Tab; label: string; sub: string }[] = [
  { key: 'map', label: '지도로 보기', sub: '어디에 공고가 있나' },
  { key: 'search', label: '내 조건으로 찾기', sub: '대화 비서' },
  { key: 'alert', label: '새 공고 알림', sub: '시연' },
]

const HEAD: Record<Tab, { crumb: string; title: string; hero: string }> = {
  map: {
    crumb: '지도로 보기',
    title: '서울·경기 열린 공고 지도',
    hero: '공고가 열린 지역을 한눈에 보고, 관심 지역을 등록하면 새 공고를 알려 드려요.',
  },
  search: {
    crumb: '내 조건으로 찾기',
    title: '내 조건으로 찾기',
    hero: '말로 조건을 알려 주면 비서가 코드로 판정하고, 근거 쪽수와 신청 준비까지 챙겨요. 캘린더는 승인해야 만들어요.',
  },
  alert: {
    crumb: '새 공고 알림',
    title: '새 공고 알림 시연',
    hero: '새 공고가 오면 공고문 근거로 자격을 판정하고, 할 일이 있을 때만 알려요. 예제 데이터와 가짜 프로필로 돌아가요.',
  },
}

const ICONS: Record<Tab | 'menu', string> = {
  map: 'M9 4 3 6v14l6-2 6 2 6-2V4l-6 2-6-2Zm0 0v14m6-12v14',
  search: 'M4 5h16v11H9l-5 4V5ZM8 10h8M8 13h5',
  alert: 'M6 16v-5a6 6 0 1 1 12 0v5l2 2H4l2-2ZM10 20a2 2 0 0 0 4 0',
  menu: 'M4 7h16M4 12h16M4 17h16',
}

function Icon({ d }: { d: string }) {
  return (
    <svg className="icon" viewBox="0 0 24 24" aria-hidden="true">
      <path d={d} />
    </svg>
  )
}

export default function App() {
  const [events, setEvents] = useState<Example<NoticeEvent>[]>([])
  const [profiles, setProfiles] = useState<Example<UserProfile>[]>([])
  const [eventId, setEventId] = useState('')
  const [profileId, setProfileId] = useState(MINE)
  const [steps, setSteps] = useState<{ node: string; message: string }[]>([])
  const [decision, setDecision] = useState<Decision | null>(null)
  const [waiting, setWaiting] = useState<string | null>(null)
  const [approval, setApproval] = useState<string | null>(null)
  const [outbox, setOutbox] = useState<OutboxItem[]>([])
  const [mailEnabled, setMailEnabled] = useState(false)
  const [mailTo, setMailTo] = useState('')
  const [mailing, setMailing] = useState(false)
  const [mailNote, setMailNote] = useState<{ ok: boolean; text: string } | null>(null)
  const [mailPreview, setMailPreview] = useState<{
    to: string
    subject: string
    attachments: string[]
  } | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [history, setHistory] = useState<HistoryItem[]>([])
  const [scenarios, setScenarios] = useState<Scenario[]>([])
  const [replay, setReplay] = useState<{ scenario: Scenario; lines: ReplayLine[] } | null>(null)
  const [questions, setQuestions] = useState<string[]>([])
  const [draft, setDraft] = useState('')
  const [asking, setAsking] = useState(false)
  const [tab, setTab] = useState<Tab>('map')
  const [menuOpen, setMenuOpen] = useState(false)
  const [qa, setQa] = useState<{ profile: string; q: string; a?: AskAnswer; error?: string }[]>([])
  // 내 조건 (#19): 예제 대신 한 줄로 넣은 조건으로 공고를 받아 본다
  const [mine, setMine] = useState<UserProfile | null>(null)
  const [mineLine, setMineLine] = useState(
    '99년생 미혼 무주택 월소득 250 자산 3000 차 0 서울 거주 서울 경기',
  )
  const [mineHeard, setMineHeard] = useState<{ said: string[]; missing: string[] } | null>(null)

  useEffect(() => {
    getExamples()
      .then((x) => {
        setEvents(x.events)
        setProfiles(x.profiles)
        if (x.events[0]) setEventId(x.events[0].id)
        setQuestions(x.questions ?? [])
      })
      .catch((e: Error) => setError(e.message))
    getScenarios()
      .then(setScenarios)
      .catch(() => setScenarios([]))
    getConfig()
      .then((c) => setMailEnabled(Boolean(c.mail_enabled)))
      .catch(() => setMailEnabled(false))
  }, [])

  const event = events.find((e) => e.id === eventId)?.data
  const profile =
    profileId === MINE
      ? mine
        ? { id: MINE, note: '직접 넣은 조건 (이 판정 기록에만 남아요)', data: mine }
        : undefined
      : profiles.find((p) => p.id === profileId)
  const mineProfile = profileId === MINE ? mine : null
  const threadId = event && profile ? threadIdFor(profile.data.user_id, event.pan_id) : ''

  function onEvent(e: StreamEvent) {
    if (e.type === 'step') setSteps((s) => [...s, { node: e.node, message: e.message }])
    if (e.type === 'decision') setDecision(e.decision)
    if (e.type === 'approval_required') setWaiting(e.thread_id)
    if (e.type === 'done') {
      setWaiting(null)
      setApproval(e.approval)
      setOutbox(e.outbox)
    }
    if (e.type === 'error') setError(e.message)
  }

  function clearResult() {
    setSteps([])
    setDecision(null)
    setWaiting(null)
    setApproval(null)
    setOutbox([])
    setMailNote(null)
    setMailPreview(null)
    setHistory([])
  }

  // 화면을 갱신하면서, 이번 실행에서 일어난 일을 모아 돌려준다
  async function tracked(
    call: (cb: (e: StreamEvent) => void) => Promise<void>,
    tid: string,
  ): Promise<Got> {
    const got: Got = { action: null, waiting: null, searched: false, outbox: 0, invalidated: 0 }
    let failed: string | null = null
    await call((e) => {
      onEvent(e)
      if (e.type === 'step' && e.node === 'retrieve') got.searched = true
      if (e.type === 'decision') got.action = e.decision.action
      if (e.type === 'approval_required') got.waiting = e.thread_id
      if (e.type === 'done') got.outbox = e.outbox.length
      if (e.type === 'error') failed = e.message
    })
    if (failed) throw new Error(failed)
    const h = await getHistory(tid)
    setHistory(h)
    got.invalidated = h.filter((x) => x.approval === 'invalidated').length
    return got
  }

  // 공고 보내기: 새 공고인지, 이미 본 공고(중복)인지, 정정인지는 에이전트가 스스로 확인한다
  async function send() {
    if (!eventId || busy || !profile) return
    setBusy(true)
    setError(null)
    setReplay(null)
    clearResult()
    try {
      await tracked((cb) => runEvent(eventId, profileId, cb, mineProfile), threadId)
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  // 이 공고·조건의 판정 기록을 지우고 처음 받는 공고처럼 다시 본다
  async function restart() {
    if (!threadId || busy) return
    setBusy(true)
    setError(null)
    clearResult()
    try {
      await resetThread(threadId)
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  async function understandMine() {
    if (!mineLine.trim() || busy) return
    setBusy(true)
    setError(null)
    try {
      const parsed = await parseConditions(mineLine)
      setMineHeard({ said: parsed.said, missing: parsed.missing })
      if (parsed.said.length > 0) {
        setMine({ ...parsed.profile, user_id: 'me' })
        clearResult()
      }
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  async function answer(a: 'approved' | 'rejected') {
    if (!waiting || busy) return
    setBusy(true)
    try {
      await tracked((cb) => sendApproval(waiting, a, cb), waiting)
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  // 자격 질문 (#26): 고른 공고와 프로필로 묻는다. 새 답이 위로 온다.
  async function ask(q: string) {
    const question = q.trim()
    if (!question || !eventId || asking) return
    setAsking(true)
    setDraft('')
    try {
      const a = await askQuestion(eventId, profileId, question, mineProfile)
      setQa((list) => [{ profile: profileId, q: question, a }, ...list])
    } catch (e) {
      setQa((list) => [{ profile: profileId, q: question, error: (e as Error).message }, ...list])
    } finally {
      setAsking(false)
    }
  }

  function threadOf(step: { event_id: string; profile_id: string }) {
    const ev = events.find((e) => e.id === step.event_id)?.data
    const pr = profiles.find((p) => p.id === step.profile_id)?.data
    if (!ev || !pr) throw new Error(`예제가 없어요: ${step.event_id}, ${step.profile_id}`)
    return threadIdFor(pr.user_id, ev.pan_id)
  }

  // 예제 재생 (#22): 시나리오의 단계를 차례로 실행하고, 단계마다 기대와 맞는지 표시한다
  async function play(sc: Scenario) {
    if (busy) return
    setBusy(true)
    setError(null)
    clearResult()
    const lines: ReplayLine[] = []
    setReplay({ scenario: sc, lines })
    try {
      const runs = sc.steps.filter((s) => s.type === 'run')
      for (const tid of new Set(runs.map(threadOf))) await resetThread(tid)
      let pending: string | null = null
      for (const [i, step] of sc.steps.entries()) {
        if (i > 0) await sleep(PAUSE_MS)
        let got: Got
        if (step.type === 'run') {
          clearResult()
          setEventId(step.event_id)
          setProfileId(step.profile_id)
          const tid = threadOf(step)
          got = await tracked((cb) => runEvent(step.event_id, step.profile_id, cb), tid)
        } else {
          if (!pending) throw new Error('승인을 기다리는 판정이 없어요')
          const tid: string = pending
          got = await tracked((cb) => sendApproval(tid, step.value, cb), tid)
        }
        pending = got.waiting
        const misses = compare(step.expect, got)
        lines.push({ text: describe(step, got, events), ok: misses.length === 0, misses })
        setReplay({ scenario: sc, lines: [...lines] })
      }
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className={menuOpen ? 'shell open' : 'shell'}>
      <aside className="side">
        <div className="logo">
          <span className="mark">LH</span>
          <div>
            <b>청년 임대 공고 비서</b>
            <small>서울·경기 · LH/SH</small>
          </div>
        </div>
        <button
          type="button"
          className="fold"
          aria-label={menuOpen ? '메뉴 접기' : '메뉴 펼치기'}
          aria-expanded={menuOpen}
          onClick={() => setMenuOpen((o) => !o)}
        >
          <Icon d={ICONS.menu} />
        </button>
        <nav className="side-nav" aria-label="화면">
          {NAV.map((n) => (
            <button
              key={n.key}
              type="button"
              className={tab === n.key ? 'on' : ''}
              aria-current={tab === n.key ? 'page' : undefined}
              title={n.label}
              onClick={() => setTab(n.key)}
            >
              <Icon d={ICONS[n.key]} />
              <span className="t">
                {n.label}
                <small>{n.sub}</small>
              </span>
            </button>
          ))}
        </nav>
        <Login folded={!menuOpen} onUnfold={() => setMenuOpen(true)} />
        <p className="side-foot">
          판정은 코드가, 결정은 내가 해요.
          <br />
          입력한 조건은 저장하지 않아요.
        </p>
      </aside>
      <div className={tab === 'map' ? 'page wide-page' : 'page'}>
        <header className="top">
          <p className="crumb">LH 청년 임대 공고 알림 비서 › {HEAD[tab].crumb}</p>
          <h1>{HEAD[tab].title}</h1>
          <p className="hero">{HEAD[tab].hero}</p>
        </header>

        <MapHome
          hidden={tab !== 'map'}
          onShow={() => setTab('map')}
          onCheck={() => setTab('search')}
        />
        <NoticeSearch profiles={profiles} hidden={tab !== 'search'} />
        {/* 탭을 바꿔도 알림 화면의 상태(재생, 승인 대기)가 남도록 숨기기만 한다 */}
        <main hidden={tab !== 'alert'}>
          <aside>
            {scenarios.length > 0 && (
              <section className="card">
                <h3>시연 재생</h3>
                <p className="muted small">
                  버튼을 누르면 시나리오의 단계를 차례로 실행해요. 승인·거절도 재생이 대신 눌러요.
                </p>
                <div className="scenario-buttons">
                  {scenarios.map((s) => (
                    <button
                      key={s.id}
                      className={replay?.scenario.id === s.id ? '' : 'secondary'}
                      onClick={() => play(s)}
                      disabled={busy}
                      title={s.summary}
                    >
                      {s.id} {s.name}
                    </button>
                  ))}
                </div>
                {replay && (
                  <div className="replay">
                    <p>
                      <strong>
                        {replay.scenario.id} {replay.scenario.name}
                      </strong>{' '}
                      {replay.scenario.summary}
                    </p>
                    <p className="say">말할 점: {replay.scenario.say}</p>
                    <ol>
                      {replay.lines.map((l, i) => (
                        <li key={i} className={l.ok ? 'ok' : 'miss'}>
                          {l.ok ? '✓' : '✗'} {l.text}
                          {l.misses.length > 0 && (
                            <span className="small"> ({l.misses.join(', ')})</span>
                          )}
                        </li>
                      ))}
                      {busy && replay.lines.length < replay.scenario.steps.length && (
                        <li className="muted">
                          {replay.lines.length + 1}/{replay.scenario.steps.length} 실행 중
                        </li>
                      )}
                    </ol>
                  </div>
                )}
              </section>
            )}

            <section className="card">
              <h3>1. 공고</h3>
              {events.length > 1 && (
                <select
                  value={eventId}
                  onChange={(e) => setEventId(e.target.value)}
                  disabled={busy}
                >
                  {events.map((e) => (
                    <option key={e.id} value={e.id}>
                      {e.data.region} {e.data.supply_type}
                      {e.data.event_type === 'correction' ? ` · 정정 v${e.data.version}` : ''}
                      {isMadeUp(e.data) ? ' (시연용 가상 정정)' : ''}
                      {isDated(e.data) ? ' · 12/15 기준 예제' : ''}
                    </option>
                  ))}
                </select>
              )}
              {event ? (
                <>
                  <p className="title">
                    {event.event_type === 'correction' && (
                      <span className="badge hold">정정 v{event.version}</span>
                    )}{' '}
                    {event.title}
                  </p>
                  {(isMadeUp(event) || isDated(event)) && (
                    <p className="example-marks">
                      {isDated(event) && <span className="badge silent">12/15 기준 예제</span>}
                      {isMadeUp(event) && <span className="badge hold">시연용 가상 정정</span>}
                    </p>
                  )}
                  <p className="muted">
                    {event.region} · {event.supply_type} · 접수 {event.apply_start} ~{' '}
                    {event.apply_end}
                  </p>
                  {event.detail_url && (
                    <a href={event.detail_url} target="_blank" rel="noreferrer">
                      LH 청약플러스 원문
                    </a>
                  )}
                </>
              ) : (
                <p className="muted">불러오는 중</p>
              )}
            </section>

            <section className="card">
              <h3>2. 내 조건</h3>
              <select
                value={profileId}
                onChange={(e) => setProfileId(e.target.value)}
                disabled={busy}
              >
                <option value={MINE}>내 조건 (한 줄로 넣기)</option>
                {profiles.map((p) => (
                  <option key={p.id} value={p.id}>
                    가짜 프로필 {p.id}
                  </option>
                ))}
              </select>
              {profileId === MINE && (
                <form
                  className="mine"
                  onSubmit={(e) => {
                    e.preventDefault()
                    void understandMine()
                  }}
                >
                  <textarea
                    rows={3}
                    maxLength={300}
                    value={mineLine}
                    onChange={(e) => setMineLine(e.target.value)}
                    placeholder="예: 99년생 미혼 무주택 월소득 250 자산 3000 차 0 서울 거주 서울 경기"
                  />
                  <button type="submit" className="secondary" disabled={busy || !mineLine.trim()}>
                    알아듣기
                  </button>
                  {mineHeard && (
                    <p className="small">
                      {mineHeard.said.length === 0
                        ? '알아들은 조건이 없어요. 나이, 미혼, 무주택, 월소득, 자산, 차, 지역을 넣어 주세요.'
                        : mineHeard.missing.length > 0
                          ? `빠진 조건: ${mineHeard.missing.join(', ')}`
                          : '조건을 모두 알아들었어요.'}
                    </p>
                  )}
                </form>
              )}
              {profile?.note && <p className="muted small">{profile.note}</p>}
              {profile && <ProfileSummary p={profile.data} />}
            </section>

            <section className="card">
              <h3>3. 공고 도착</h3>
              <div className="buttons">
                <button onClick={() => void send()} disabled={busy || !event || !profile}>
                  공고 보내기
                </button>
                <button
                  className="secondary"
                  onClick={() => void restart()}
                  disabled={busy || !event || !profile}
                >
                  기록 지우고 처음부터
                </button>
              </div>
              <p className="muted small">
                {profile
                  ? '같은 공고를 다시 보내면 에이전트가 이미 본 공고인지 스스로 확인해서 조용히 넘겨요(중복). 정정공고면 바뀐 쪽만 다시 봐요.'
                  : '먼저 내 조건을 한 줄로 넣고 알아듣기를 눌러 주세요.'}
              </p>
              <ol className="steps">
                {steps.map((s, i) => (
                  <li key={i} className={i === steps.length - 1 && busy ? 'active' : ''}>
                    {s.message}
                  </li>
                ))}
              </ol>
            </section>
          </aside>

          <div className="result">
            {error && <div className="card error">{error}</div>}
            {!decision && !error && (
              <div className="card empty">공고를 보내면 여기에 판정 결과가 나와요.</div>
            )}
            {decision && <DecisionCard d={decision} />}
            {decision && threadId && (
              <p className="report-row">
                <button
                  type="button"
                  className="secondary"
                  onClick={() =>
                    downloadReport(threadId, decision.pan_id).catch((e: Error) =>
                      setError(e.message),
                    )
                  }
                >
                  판정 보고서 받기 (.md)
                </button>
                <span className="muted small">
                  {' '}
                  항목별 결과, 서류, 일정과 공고문 쪽·원문(출처)을 한 파일로 저장해요.
                </span>
              </p>
            )}

            {waiting && (
              <section className="card approval">
                <h3>승인이 필요해요</h3>
                <p>
                  접수 일정을 내 캘린더에 넣을 수 있게 만들까요? 승인하기 전에는 아무것도 만들거나
                  보내지 않아요.
                </p>
                <div className="buttons">
                  <button onClick={() => answer('approved')} disabled={busy}>
                    승인하고 캘린더 받기
                  </button>
                  <button className="secondary" onClick={() => answer('rejected')} disabled={busy}>
                    거절
                  </button>
                </div>
              </section>
            )}

            {approval && approval !== 'none' && (
              <section className="card">
                <h3>캘린더에 추가</h3>
                {outbox.length === 0 ? (
                  <p className="muted">
                    {approval === 'rejected'
                      ? '거절해서 캘린더를 만들지 않았어요.'
                      : '만든 캘린더가 없어요.'}
                  </p>
                ) : (
                  <>
                    {decision && (
                      <ul className="schedule">
                        {decision.schedule
                          .filter((s) => s.start)
                          .map((s) => (
                            <li key={s.name}>
                              <strong>{s.name}</strong>
                              <span>
                                {when(s.start)}
                                {s.end ? ` ~ ${when(s.end)}` : ''}
                              </span>
                            </li>
                          ))}
                      </ul>
                    )}
                    {outbox.map((o) => (
                      <p key={o.id}>
                        <a className="button-link" href={`/api/outbox/${o.id}`} download>
                          캘린더 파일 받기 (.ics)
                        </a>
                      </p>
                    ))}
                    <p className="muted small">
                      파일을 열면 휴대폰·구글·아웃룩 캘린더에 위 일정이 들어가요.
                      {mailEnabled ? '' : ' 카카오 알림톡·메일로 보내기는 다음 단계예요.'}
                    </p>
                    {mailEnabled && threadId && (
                      <form
                        className="mail-row"
                        onSubmit={(e) => {
                          e.preventDefault()
                          setMailing(true)
                          setMailNote(null)
                          setMailPreview(null)
                          sendMail(threadId, mailTo.trim())
                            .then((r) => {
                              setMailPreview(r.mock ? (r.preview ?? null) : null)
                              setMailNote({
                                ok: true,
                                text: r.mock
                                  ? '시연용 모의 발송이에요. 실제 메일은 보내지 않았어요.'
                                  : `${r.to}로 캘린더 파일과 판정 보고서를 보냈어요.`,
                              })
                            })
                            .catch((err: Error) => setMailNote({ ok: false, text: err.message }))
                            .finally(() => setMailing(false))
                        }}
                      >
                        <input
                          type="email"
                          required
                          placeholder="받을 메일 주소"
                          aria-label="받을 메일 주소"
                          value={mailTo}
                          onChange={(e) => setMailTo(e.target.value)}
                          autoComplete="email"
                        />
                        <button type="submit" className="secondary" disabled={mailing}>
                          {mailing ? '처리 중…' : '메일로 받기'}
                        </button>
                      </form>
                    )}
                    {mailEnabled && (
                      <p className={mailNote && !mailNote.ok ? 'small error-text' : 'muted small'}>
                        {mailNote
                          ? mailNote.text
                          : '캘린더 파일과 판정 보고서를 첨부한 메일이에요. 공개 시연에서는 실제로 보내지 않고 미리보기만 보여 줘요. 주소는 저장하지 않아요.'}
                      </p>
                    )}
                    {mailPreview && (
                      <div className="mail-preview">
                        <p>
                          <span className="badge hold">시연용 모의 발송</span>{' '}
                          <strong>보낼 메일 미리보기</strong>
                        </p>
                        <dl>
                          <dt>받는 사람</dt>
                          <dd>{mailPreview.to}</dd>
                          <dt>제목</dt>
                          <dd>{mailPreview.subject}</dd>
                          <dt>첨부</dt>
                          <dd>{mailPreview.attachments.join(', ')}</dd>
                        </dl>
                      </div>
                    )}
                  </>
                )}
              </section>
            )}

            <section className="card ask">
              <h3>이 공고에 물어보기</h3>
              <p className="muted small">
                고른 공고와 프로필({profileId})로 답해요. "나 해당돼?" 같은 자격 질문은 판정 코드가,
                서류·일정 같은 공고 질문은 공고문 원문을 인용해 답해요. 판정 기록은 남지 않아요.
              </p>
              <div className="buttons">
                {questions.map((q) => (
                  <button
                    key={q}
                    className="secondary small-btn"
                    onClick={() => ask(q)}
                    disabled={asking || busy}
                  >
                    {q}
                  </button>
                ))}
              </div>
              <form
                className="ask-form"
                onSubmit={(e) => {
                  e.preventDefault()
                  ask(draft)
                }}
              >
                <input
                  value={draft}
                  onChange={(e) => setDraft(e.target.value)}
                  maxLength={200}
                  placeholder="예: 나 이 공고 해당돼?"
                  aria-label="질문"
                  disabled={asking}
                />
                <button type="submit" disabled={asking || busy || !draft.trim()}>
                  {asking ? '답 찾는 중' : '묻기'}
                </button>
              </form>
              <ol className="qa">
                {qa.map((item, i) => (
                  <li key={qa.length - i}>
                    <p className="q">
                      <span className="muted small">{item.profile}</span> {item.q}
                    </p>
                    {item.error && <p className="error-text">{item.error}</p>}
                    {item.a && (
                      <>
                        <p className="a">{item.a.text}</p>
                        <p className="muted small">
                          {item.a.kind === 'eligibility'
                            ? `판정 코드로 답함${item.a.action ? ` · ${item.a.action}` : ''}`
                            : `공고문 인용 답변${item.a.model ? ` · ${item.a.model}` : ''}`}
                        </p>
                        {item.a.citations.map((c, k) => (
                          <details key={k}>
                            <summary>
                              {item.a?.kind === 'notice' ? `[${k + 1}] ` : ''}
                              근거: 공고문 {c.page}쪽
                            </summary>
                            <blockquote>{c.quote}</blockquote>
                          </details>
                        ))}
                      </>
                    )}
                  </li>
                ))}
              </ol>
            </section>

            {history.length > 0 && (
              <section className="card">
                <h3>이 공고의 판정 기록</h3>
                <ul className="history">
                  {history.map((h, i) => (
                    <li key={i}>
                      v{h.version} · {h.action ?? '-'} · {APPROVAL_LABEL[h.approval] ?? h.approval}
                      <span className="muted small"> {when(h.at)}</span>
                    </li>
                  ))}
                </ul>
              </section>
            )}
          </div>
        </main>
      </div>
    </div>
  )
}
