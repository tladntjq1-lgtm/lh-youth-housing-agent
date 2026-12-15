import { useEffect, useState } from 'react'
import { getExamples, resetThread, runEvent, sendApproval, threadIdFor } from './api'
import type {
  Decision,
  Example,
  NoticeEvent,
  OutboxItem,
  Result,
  StreamEvent,
  UserProfile,
} from './types'

const ACTION_LABEL = {
  ACTION: { text: '알림: 신청할 수 있어요', tone: 'action' },
  SILENT: { text: '조용히 넘김: 알릴 일 없음', tone: 'silent' },
  HOLD: { text: '보류: 정보가 더 필요해요', tone: 'hold' },
} as const

const RESULT_LABEL: Record<Result, string> = { pass: '충족', fail: '미충족', unknown: '확인 필요' }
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
      <dt>희망 지역</dt>
      <dd>{p.wanted_regions.join(', ')}</dd>
    </dl>
  )
}

function DecisionCard({ d }: { d: Decision }) {
  const label = ACTION_LABEL[d.action]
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
                <td>{c.criterion}</td>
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
                  {doc.citation && <span className="muted"> · {doc.citation.page}쪽</span>}
                </li>
              ))}
            </ul>
          </div>
          <div>
            <h3>일정</h3>
            <ul className="schedule">
              {d.schedule.map((s) => (
                <li key={s.name}>
                  <strong>{s.name}</strong>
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
      <p className="meta">
        판정 {d.decision_id}
        {d.model ? ` · 설명 모델 ${d.model}` : ''}
      </p>
    </section>
  )
}

export default function App() {
  const [events, setEvents] = useState<Example<NoticeEvent>[]>([])
  const [profiles, setProfiles] = useState<Example<UserProfile>[]>([])
  const [eventId, setEventId] = useState('')
  const [profileId, setProfileId] = useState('guest-a')
  const [steps, setSteps] = useState<{ node: string; message: string }[]>([])
  const [decision, setDecision] = useState<Decision | null>(null)
  const [waiting, setWaiting] = useState<string | null>(null)
  const [approval, setApproval] = useState<string | null>(null)
  const [outbox, setOutbox] = useState<OutboxItem[]>([])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    getExamples()
      .then((x) => {
        setEvents(x.events)
        setProfiles(x.profiles)
        if (x.events[0]) setEventId(x.events[0].id)
      })
      .catch((e: Error) => setError(e.message))
  }, [])

  const event = events.find((e) => e.id === eventId)?.data
  const profile = profiles.find((p) => p.id === profileId)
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

  async function send(fresh: boolean) {
    if (!eventId || busy) return
    setBusy(true)
    setError(null)
    setSteps([])
    setDecision(null)
    setWaiting(null)
    setApproval(null)
    setOutbox([])
    try {
      if (fresh) await resetThread(threadId)
      await runEvent(eventId, profileId, onEvent)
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
      await sendApproval(waiting, a, onEvent)
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="page">
      <header>
        <h1>LH 청년 임대 공고 알림 비서</h1>
        <p>
          새 공고가 오면 공고문 근거를 인용해 내 자격을 판정하고, 할 일이 있을 때만 알려요.
          판정은 예제 데이터와 가짜 프로필로 돌아가요.
        </p>
      </header>

      <main>
        <aside>
          <section className="card">
            <h3>1. 공고</h3>
            {event ? (
              <>
                <p className="title">{event.title}</p>
                <p className="muted">
                  {event.region} · {event.supply_type} · 접수 {event.apply_start} ~ {event.apply_end}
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
            <h3>2. 내 조건 (가짜 프로필)</h3>
            <select value={profileId} onChange={(e) => setProfileId(e.target.value)} disabled={busy}>
              {profiles.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.id}
                </option>
              ))}
            </select>
            {profile?.note && <p className="muted small">{profile.note}</p>}
            {profile && <ProfileSummary p={profile.data} />}
          </section>

          <section className="card">
            <h3>3. 공고 도착</h3>
            <div className="buttons">
              <button onClick={() => send(true)} disabled={busy || !event}>
                새 공고로 보내기
              </button>
              <button className="secondary" onClick={() => send(false)} disabled={busy || !event}>
                같은 공고 다시 보내기
              </button>
            </div>
            <p className="muted small">"다시 보내기"는 이미 본 공고라 조용히 넘어가는지(중복) 보여줘요.</p>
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

          {waiting && (
            <section className="card approval">
              <h3>승인이 필요해요</h3>
              <p>접수 일정 캘린더(.ics) 초안을 발송함에 넣을까요? 승인하기 전에는 아무것도 보내지 않아요.</p>
              <div className="buttons">
                <button onClick={() => answer('approved')} disabled={busy}>
                  승인
                </button>
                <button className="secondary" onClick={() => answer('rejected')} disabled={busy}>
                  거절
                </button>
              </div>
            </section>
          )}

          {approval && approval !== 'none' && (
            <section className="card">
              <h3>모의 발송함</h3>
              {outbox.length === 0 ? (
                <p className="muted">
                  {approval === 'rejected' ? '거절해서 보낸 것이 없어요.' : '보낸 것이 없어요.'}
                </p>
              ) : (
                <ul>
                  {outbox.map((o) => (
                    <li key={o.id}>
                      캘린더 일정 {o.id} ·{' '}
                      <a href={`/api/outbox/${o.id}`} download>
                        .ics 받기
                      </a>
                    </li>
                  ))}
                </ul>
              )}
            </section>
          )}
        </div>
      </main>
    </div>
  )
}
