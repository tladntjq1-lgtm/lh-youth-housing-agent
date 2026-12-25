// 내 조건으로 찾기 (#19). 조건을 한 줄로 말하거나 입력칸에 넣으면 열린 공고를 모두 판정해
// 신청 가능 / 확인 필요 / 넘긴 공고 / 직접 확인할 공고(판정하지 않는 유형)로 나눠 보여 준다.
// 넘긴 공고도 이유와 함께 보여 줘서, 틀린 판정을 사용자가 알아챌 수 있게 한다 (fix-later 4).
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { getConfig, mailSearch, parseConditions, searchNotices } from './api'
import MailBox from './MailBox'
import Chat from './Chat'
import { dday, seoulToday } from './format'
import { homePlaces, PLACES, REGIONS, SHORT, sidoOf } from './places'
import {
  DAYS,
  EMPTY,
  fromProfile,
  kakaoLine,
  monthOf,
  MONTHS,
  monthSpan,
  toProfile,
  withBirth,
  type Form,
  type Marital,
  type YesNo,
} from './profileMapper'
import type {
  Criterion,
  Example,
  Fit,
  OpenNotice,
  OtherNotice,
  RankCheck,
  SearchResult,
  StudentStatus,
  Gender,
  UserProfile,
  WelfareStatus,
} from './types'

const WELFARE: Record<WelfareStatus, string> = {
  none: '해당 없음',
  basic_livelihood: '생계·의료·주거급여 수급자',
  near_poverty: '차상위계층',
  single_parent: '한부모가족',
}
const STUDENT: Record<'' | StudentStatus, string> = {
  '': '모름',
  none: '해당 없음',
  university: '대학생',
  job_seeker: '취업준비생',
}

const GENDER: Record<'' | Gender, string> = {
  '': '안 밝힘',
  male: '남성',
  female: '여성',
}

function wonText(n: number) {
  return `${n.toLocaleString('ko-KR')}원`
}

const MARK = { pass: '✓', fail: '✗', unknown: '?' } as const
const BADGE = { ACTION: '신청 가능', HOLD: '확인 필요', SILENT: '넘김' } as const
const FIT_TONE: Record<Fit, string> = { 가능: 'pass', 확인: 'unknown', 어려움: 'fail' }

// ---------- 작은 조각 ----------

function Fold({
  title,
  badge,
  open = false,
  children,
  className = '',
}: {
  title: ReactNode
  badge?: ReactNode
  open?: boolean
  children: ReactNode
  className?: string
}) {
  return (
    <details className={`fold ${className}`} open={open}>
      <summary>
        <span className="fold-title">{title}</span>
        {badge != null && <span className="fold-badge">{badge}</span>}
      </summary>
      <div className="fold-body">{children}</div>
    </details>
  )
}

function CriterionRow({ c }: { c: Criterion }) {
  return (
    <li className="crit">
      <span className={`chip ${c.result}`}>
        {MARK[c.result]} {c.criterion}
      </span>
      <span>
        {c.user_value} <span className="muted">· 기준 {c.rule}</span>
        {c.citation && <span className="pg">{c.citation.page}쪽</span>}
      </span>
    </li>
  )
}

// 순위(또는 행복주택 계층)마다 결과와 이유. 고른 것을 표시하고, 다른 것은 왜 안 되는지 보여 준다.
function RankChecks({ checks, chosen }: { checks: RankCheck[]; chosen?: number | null }) {
  const happy = checks.some((c) => c.group)
  const family = checks.some((c) => c.title.includes('신생아'))
  const picked = (c: RankCheck) =>
    happy ? c.result === 'pass' && checks.find((x) => x.result === 'pass') === c : c.rank === chosen
  return (
    <>
      <p className="muted small">
        {family
          ? '신혼·신생아 매입임대는 가족 상황으로 순위를 정해요. 소득·자산 기준은 모든 순위가 같아요.'
          : happy
          ? '행복주택은 계층(대학생·청년)별로 소득·자산 기준이 달라요. 순위는 사는 곳으로 정해요.'
          : '2순위는 본인과 부모 가구원 수를 합친 가구 기준, 3순위는 본인 소득·자산만 봐요.'}
      </p>
      <ul className="rank-list">
        {checks.map((c) => (
          <li key={c.group ?? c.rank} className={`rank ${c.result}${picked(c) ? ' chosen' : ''}`}>
            <div className="rank-head">
              <strong>
                {MARK[c.result]} {c.title}
              </strong>
              {picked(c) && <span className="chip pass">이걸로 신청</span>}
              {c.page != null && <span className="pg">{c.page}쪽</span>}
            </div>
            <ul>
              {c.criteria.map((x) => (
                <CriterionRow key={x.criterion} c={x} />
              ))}
            </ul>
            {c.note && <p className="note">{c.note}</p>}
          </li>
        ))}
      </ul>
    </>
  )
}

function rankLabel(n: OpenNotice): string | null {
  const d = n.decision
  const group = d.rank_checks?.find((c) => c.group && c.result === 'pass')?.group
  if (group)
    return d.eligible_rank ? `${group} ${d.eligible_rank}순위` : `${group} · 순위는 사는 곳 따라`
  return d.eligible_rank ? `${d.eligible_rank}순위` : null
}

function NoticeCard({
  n,
  today,
  mail,
}: {
  n: OpenNotice
  today: string
  // 신청할 수 있는 공고면 캘린더 파일과 보고서를 메일로 받는다 (#150)
  mail?: (to: string) => ReturnType<typeof mailSearch>
}) {
  const d = n.decision
  const tone = n.action === 'ACTION' ? 'action' : n.action === 'HOLD' ? 'hold' : 'silent'
  const failed = d.eligibility.filter((c) => c.result === 'fail')
  const rank = rankLabel(n)
  const toTell = d.missing_info.filter((m) => !m.includes('공고문'))
  const places = n.rent.places ?? []
  const byPlace = Object.entries(n.rent.by_place ?? {})
  return (
    <li className={`ncard ${tone}`}>
      <div className="ncard-head">
        <span className={`badge ${tone}`}>{n.shown ? BADGE[n.action] : '넘김'}</span>
        <div>
          <strong className="ncard-title">{n.title}</strong>
          <div className="facts">
            <span className="agency">{n.agency ?? 'LH'}</span>
            <span>{SHORT(n.region)}</span>
            <span>{n.supply_type}</span>
            {n.apply_end && <span>{dday(n.apply_end, today)}</span>}
            {rank && n.action === 'ACTION' && <span className="fact-strong">{rank}</span>}
            {n.rent.known && (
              <span>
                {places.length > 0
                  ? `${places.join('·')} 집 ${n.rent.in_places ?? 0}곳`
                  : `집 ${n.rent.total}곳`}
              </span>
            )}
          </div>
        </div>
      </div>

      {n.filtered_reason && <p className="why-hidden">{n.filtered_reason}</p>}
      {!n.shown && failed.length > 0 && (
        <ul className="crit-list">
          {failed.map((c) => (
            <CriterionRow key={c.criterion} c={c} />
          ))}
        </ul>
      )}
      {n.action === 'HOLD' && d.missing_info.length > 0 && (
        <p className="need">
          {/* 공고문 쪽이 비어서 보류한 것은 사용자에게 묻지 않고 이유를 말한다 (#232) */}
          {toTell.length > 0 ? `더 알려 주세요: ${toTell.join(', ')}` : d.reason}
        </p>
      )}

      <div className="folds">
        {(d.rank_checks?.length ?? 0) > 0 && (
          <Fold
            title={d.rank_checks?.some((c) => c.group) ? '계층별 확인' : '순위별 확인'}
          >
            <RankChecks checks={d.rank_checks ?? []} chosen={d.eligible_rank} />
          </Fold>
        )}
        {d.documents.length > 0 && (
          <Fold title="필요 서류" badge={`${d.documents.length}개`}>
            <ul className="plain">
              {d.documents.map((x) => (
                <li key={x.name}>
                  {x.name}
                  {x.citation && <span className="pg">{x.citation.page}쪽</span>}
                </li>
              ))}
            </ul>
          </Fold>
        )}
        {(d.cautions?.length ?? 0) > 0 && (
          <Fold title="신청 유의" badge={`${d.cautions!.length}개`}>
            <ul className="plain">
              {d.cautions!.map((c) => (
                <li key={c.name}>
                  {c.text}
                  {c.citation && <span className="pg">{c.citation.page}쪽</span>}
                </li>
              ))}
            </ul>
          </Fold>
        )}
        {d.schedule.length > 0 && (
          <Fold title="일정">
            <ul className="plain">
              {d.schedule.map((s) => (
                <li key={s.name}>
                  <strong>{s.name}</strong>{' '}
                  <span className="muted">
                    {s.start?.slice(0, 16).replace('T', ' ')}
                    {s.end ? ` ~ ${s.end.slice(5, 16).replace('T', ' ')}` : ''}
                  </span>
                </li>
              ))}
            </ul>
          </Fold>
        )}
        {n.rent.known && (
          <Fold
            title="집 목록"
            badge={`조건 맞는 집 ${n.rent.affordable}곳 / 전체 ${n.rent.total}곳`}
          >
            {n.rent.note && <p className="muted small">{n.rent.note}</p>}
            {byPlace.length > 0 && (
              <div className="place-chips">
                {byPlace.map(([p, k]) => (
                  <span key={p} className={`pchip${places.includes(p) ? ' on' : ''}`}>
                    {p} {k}
                  </span>
                ))}
              </div>
            )}
            {n.rent.cheapest.length > 0 ? (
              <ul className="plain">
                {n.rent.cheapest.map((h) => (
                  <li key={`${h.address}-${h.unit}`}>
                    {h.address} {h.unit}{' '}
                    <span className="muted">
                      ({h.house_type}
                      {h.area ? `, ${h.area}㎡` : ''}
                      {h.gender && h.gender !== '남여공용' ? `, ${h.gender}` : ''}) · 보증금{' '}
                      {wonText(h.deposit)} · 월 {wonText(h.monthly_rent)}
                    </span>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="muted small">조건에 맞는 집이 없어요.</p>
            )}
          </Fold>
        )}
      </div>
      {mail && n.action === 'ACTION' && (
        <Fold title="메일로 받기" badge="캘린더·보고서">
          <MailBox
            send={mail}
            note="누르면 이 공고의 접수 일정 캘린더 파일(.ics)과 판정 보고서를 보내요. 주소는 저장하지 않아요."
          />
        </Fold>
      )}
      {n.detail_url && (
        <a className="source" href={n.detail_url} target="_blank" rel="noreferrer">
          {n.agency ?? 'LH'} 공고 원문 보기 ↗
        </a>
      )}
    </li>
  )
}

// 이 사람에게 맞는 대상만 보여 준다 (#166)
function fits(o: OtherNotice, p: Omit<UserProfile, 'user_id'> | null): [string, Fit][] {
  const out: [string, Fit][] = []
  if (
    p?.is_married ||
    p?.marriage_planned ||
    p?.children_count ||
    p?.welfare_status === 'single_parent'
  )
    out.push(['신혼부부·한부모', o.guide.couple])
  if (p?.birth_date && Number(p.birth_date.slice(0, 4)) <= new Date().getFullYear() - 65)
    out.push(['고령자', o.guide.senior])
  return out.length > 0
    ? out
    : [
        ['미혼 청년', o.guide.youth],
        ['대학생', o.guide.student],
      ]
}

function OtherCard({
  o,
  today,
  profile,
}: {
  o: OtherNotice
  today: string
  profile: Omit<UserProfile, 'user_id'> | null
}) {
  const agency = o.agency ?? 'LH'
  return (
    <li className="ncard other">
      <div className="ncard-head">
        <span className="badge other">직접 확인</span>
        <div>
          <strong className="ncard-title">{o.title}</strong>
          <div className="facts">
            <span className="agency">{agency}</span>
            <span>{SHORT(o.region)}</span>
            <span>{o.supply_type}</span>
            {o.apply_end && <span>{dday(o.apply_end, today)}</span>}
          </div>
        </div>
      </div>
      <div className="fit">
        {fits(o, profile).map(([who, fit]) => (
          <span key={who} className={`chip ${FIT_TONE[fit]}`}>
            {who} {fit}
          </span>
        ))}
        <span className="muted small">{o.guide.who}</span>
      </div>
      <Fold title="공고문에서 확인할 곳">
        <ol className="plain">
          {o.guide.check.map((c) => (
            <li key={c}>{c}</li>
          ))}
        </ol>
      </Fold>
      {o.detail_url && (
        <a className="source" href={o.detail_url} target="_blank" rel="noreferrer">
          {agency} 공고 원문 보기 ↗
        </a>
      )}
    </li>
  )
}

function Section({
  title,
  note,
  count: n,
  tone,
  open,
  children,
}: {
  title: string
  note: string
  count: number
  tone: string
  open: boolean
  children: ReactNode
}) {
  return (
    <details className={`section card ${tone}`} open={open}>
      <summary>
        <h3>{title}</h3>
        <span className={`count ${tone}`}>{n}건</span>
      </summary>
      <p className="muted small">{note}</p>
      {n > 0 ? children : <p className="muted small">없음</p>}
    </details>
  )
}

const ONE_LINE_EXAMPLES: [string, string][] = [
  ['99년생 청년', '99년생 미혼 무주택 월소득 250 자산 3000 차 없음 서울 거주 서울 경기'],
  [
    '3인 가족 2순위',
    '99년생 미혼 무주택 월소득 650 자산 3000 차 없음 부모 2인 부모 소득 100 부모 자산 0 부모 차 없음 서울 경기',
  ],
  [
    '대학생',
    '05년생 대학생 미혼 무주택 소득 0 자산 300 차 없음 부모 2인 부모 소득 300 부모 자산 5000 부모 차 없음 서울 거주 서울 경기',
  ],
  ['종로구만', '99년생 미혼 무주택 월소득 250 자산 3000 차 없음 종로구 월세 60'],
  ['신혼부부', '2024년 5월 혼인신고 자녀 없음 맞벌이 무주택 월소득 400 자산 10000 차 없음 충북'],
]

// ---------- 화면 ----------

export default function NoticeSearch({
  profiles,
  hidden: off = false,
}: {
  profiles: Example<UserProfile>[]
  hidden?: boolean
}) {
  const [form, setForm] = useState<Form>(EMPTY)
  // 결과를 낸 조건 (메일로 받을 때 서버가 같은 조건으로 다시 판정한다)
  const searched = useRef<ReturnType<typeof toProfile> | null>(null)
  const [asked, setAsked] = useState<Omit<UserProfile, 'user_id'> | null>(null)
  const [line, setLine] = useState('')
  const [heard, setHeard] = useState<{ said: string[]; missing: string[] } | null>(null)
  const [today, setToday] = useState(seoulToday())
  const [result, setResult] = useState<SearchResult | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [kakaoUrl, setKakaoUrl] = useState<string | null>(null)
  const [copied, setCopied] = useState<string | null>(null)
  // 처음에는 대화(#126), '칸에 직접 넣기'나 대화가 안 될 때는 입력칸 화면
  const [mode, setMode] = useState<'chat' | 'form'>('chat')

  useEffect(() => {
    getConfig()
      .then((c) => setKakaoUrl(c.kakao_channel_url))
      .catch(() => setKakaoUrl(null))
  }, [])

  // 카톡으로 이어서 물어보기 (#48): 지금 조건을 한 줄로 복사하고 우리 채널 채팅방을 연다.
  // 챗봇은 사용자가 먼저 말을 걸어야 답할 수 있어서, 결과를 보내는 대신 같은 조건을 붙여 넣게 한다.
  async function continueOnKakao() {
    const text = kakaoLine(form, result?.today ?? today, seoulToday())
    try {
      await navigator.clipboard.writeText(text)
      setCopied(text)
    } catch {
      setCopied(text) // 복사가 막힌 브라우저는 화면의 문장을 직접 복사한다
    }
    if (kakaoUrl) window.open(kakaoUrl, '_blank', 'noopener')
  }

  function set<K extends keyof Form>(key: K, value: Form[K]) {
    setForm((f) => ({ ...f, [key]: value }))
  }

  function toggle(key: 'wanted' | 'places', v: string) {
    setForm((f) => {
      const list = f[key].includes(v) ? f[key].filter((x) => x !== v) : [...f[key], v]
      const next = { ...f, [key]: list }
      // 구·시를 고르면 그 시·도도 희망 지역에 넣는다
      const sido = key === 'places' ? sidoOf(v) : undefined
      if (sido && list.includes(v) && !next.wanted.includes(sido))
        next.wanted = [...next.wanted, sido]
      // 시·도를 빼면 그 안의 구·시도 뺀다
      if (key === 'wanted' && !list.includes(v))
        next.places = f.places.filter((p) => sidoOf(p) !== v)
      return next
    })
  }

  async function search(f: Form = form, day: string = today) {
    setBusy(true)
    setError(null)
    try {
      searched.current = toProfile(f)
      setAsked(searched.current)
      setResult(await searchNotices(searched.current, day))
      // 넓은 입력 화면에서 처음 찾으면 아래쪽에 있을 수 있어 결과 위로 올린다
      if (!result) window.scrollTo({ top: 0 })
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  // 한 줄로 말하기: 서버가 읽은 조건으로 입력칸을 채우고 바로 찾는다
  async function understand(text: string = line) {
    if (!text.trim()) return
    setBusy(true)
    setError(null)
    try {
      const parsed = await parseConditions(text)
      setHeard({ said: parsed.said, missing: parsed.missing })
      if (parsed.said.length === 0) {
        setBusy(false)
        return
      }
      const f = fromProfile(parsed.profile)
      setForm(f)
      setToday(parsed.today)
      await search(f, parsed.today)
    } catch (e) {
      setError((e as Error).message)
      setBusy(false)
    }
  }

  function loadExample(p: UserProfile) {
    const f = fromProfile(p)
    setForm(f)
    setHeard(null)
    void search(f)
  }

  const notices = result?.notices ?? []
  const others = result?.others ?? []
  const yes = notices.filter((n) => n.shown && n.action === 'ACTION')
  const check = notices.filter((n) => n.shown && n.action !== 'ACTION')
  // 매입임대는 한 곳만 신청해야 한다. 서버의 cautions.ONE_ONLY와 같은 이름 (#205)
  const onlyOne = yes.filter((n) => n.decision.cautions?.some((c) => c.name === '한 곳만 신청'))
  const skipped = notices.filter((n) => !n.shown)
  const day = result?.today ?? today

  const num = (key: keyof Form, label: string, unit: string, hint?: string) => (
    <label className="field">
      <span>{label}</span>
      <span className="with-unit">
        <input
          type="number"
          min={0}
          inputMode="decimal"
          value={form[key] as string}
          onChange={(e) => set(key, e.target.value as never)}
          placeholder={hint}
        />
        <em>{unit}</em>
      </span>
    </label>
  )

  const placeSido = form.wanted.filter((r) => PLACES[r]?.length)
  const couple = form.marital === 'married' || form.marital === 'planned'
  const family = couple || Number(form.kids) > 0 || form.pregnant || form.housing_benefit

  const formClass = result || error ? 'search' : 'search before'

  return (
    <main hidden={off} className={mode === 'chat' ? 'chat-main' : formClass}>
      {/* 입력칸 화면에 다녀와도 대화가 남도록 숨기기만 한다 */}
      <div className="chat-wrap" hidden={mode !== 'chat'}>
        <Chat
          kakaoUrl={kakaoUrl}
          onForm={(text) => {
            if (text) setLine(text)
            setMode('form')
          }}
        />
      </div>
      <aside hidden={mode !== 'form'}>
        <button type="button" className="secondary" onClick={() => setMode('chat')}>
          ← 대화로 찾기
        </button>
        <section className="card one-line">
          <h3>한 줄로 말하기</h3>
          <form
            onSubmit={(e) => {
              e.preventDefault()
              void understand()
            }}
          >
            <textarea
              rows={3}
              maxLength={300}
              value={line}
              onChange={(e) => setLine(e.target.value)}
              placeholder="예: 99년생 미혼 무주택 월소득 250 자산 3000 차 없음 서울 거주 구로구 경기"
            />
            <button type="submit" className="wide" disabled={busy || !line.trim()}>
              {busy ? '찾는 중…' : '알아듣고 찾기'}
            </button>
          </form>
          <div className="examples">
            {ONE_LINE_EXAMPLES.map(([label, ex]) => (
              <button
                key={label}
                type="button"
                className="secondary small-btn"
                title={ex}
                disabled={busy}
                onClick={() => {
                  setLine(ex)
                  void understand(ex)
                }}
              >
                {label}
              </button>
            ))}
          </div>
          <p className="muted small">
            금액은 만 원 단위예요. 나이는 '99년생'처럼, '무주택x', '서울 거주', '구로구'처럼 써도
            돼요. 저장하지 않아요.
          </p>
          {heard && (
            <div className="heard small">
              {heard.said.length === 0 ? (
                <p>
                  알아들은 조건이 없어요. 나이, 미혼, 무주택, 월소득, 자산, 차, 지역을 넣어 주세요.
                </p>
              ) : (
                <>
                  <p>
                    <strong>알아들은 조건</strong> {heard.said.join(', ')}
                  </p>
                  {heard.missing.length > 0 && (
                    <p className="need">
                      <strong>빠진 조건</strong> {heard.missing.join(', ')} → 아래 칸에서 채워
                      주세요
                    </p>
                  )}
                </>
              )}
            </div>
          )}
        </section>

        <section className="card conditions">
          <div className="card-head">
            <h3>내 조건</h3>
            <select
              className="example-select"
              value=""
              onChange={(e) => {
                const p = profiles.find((x) => x.id === e.target.value)
                if (p) loadExample(p.data)
              }}
              aria-label="예제 프로필 불러오기"
            >
              <option value="">예제 불러오기</option>
              {profiles.map((p) => (
                <option key={p.id} value={p.id} title={p.note ?? ''}>
                  {p.id}
                </option>
              ))}
            </select>
          </div>

          <form
            className="search-form"
            onSubmit={(e) => {
              e.preventDefault()
              void search()
            }}
          >
            <Fold title="기본" open>
              <div className="fgrid">
                <label className="field">
                  <span>태어난 해</span>
                  <input
                    inputMode="numeric"
                    maxLength={4}
                    placeholder="예: 2000"
                    value={form.birth_year}
                    onChange={(e) =>
                      setForm((f) =>
                        withBirth(f, { birth_year: e.target.value.replace(/\D/g, '') }),
                      )
                    }
                  />
                </label>
                <div className="field">
                  <span>생일 (월·일, 선택)</span>
                  <div className="md">
                    <select
                      aria-label="생일 월"
                      value={form.birth_month}
                      onChange={(e) =>
                        setForm((f) => withBirth(f, { birth_month: e.target.value }))
                      }
                    >
                      <option value="">월</option>
                      {MONTHS.map((m) => (
                        <option key={m} value={m}>
                          {Number(m)}월
                        </option>
                      ))}
                    </select>
                    <select
                      aria-label="생일 일"
                      value={form.birth_day}
                      onChange={(e) => setForm((f) => withBirth(f, { birth_day: e.target.value }))}
                    >
                      <option value="">일</option>
                      {DAYS.map((d) => (
                        <option key={d} value={d}>
                          {Number(d)}일
                        </option>
                      ))}
                    </select>
                  </div>
                </div>
                {!form.birth_date && (form.birth_year || form.birth_span) && (
                  <p className="muted small wide">
                    {form.birth_span
                      ? `${form.birth_span.from} ~ ${form.birth_span.until} 출생으로 봐요.`
                      : `${form.birth_year}년생으로 봐요.`}{' '}
                    나이 기준 경계에 걸리면 생일을 넣어 주세요.
                  </p>
                )}
                <label className="field">
                  <span>학생·취준</span>
                  <select
                    value={form.student_status}
                    onChange={(e) => set('student_status', e.target.value as '' | StudentStatus)}
                  >
                    {Object.entries(STUDENT).map(([k, v]) => (
                      <option key={k} value={k}>
                        {v}
                      </option>
                    ))}
                  </select>
                </label>
                <label className="field">
                  <span>성별</span>
                  <select
                    value={form.gender}
                    onChange={(e) => set('gender', e.target.value as '' | Gender)}
                  >
                    {Object.entries(GENDER).map(([k, v]) => (
                      <option key={k} value={k}>
                        {v}
                      </option>
                    ))}
                  </select>
                </label>
                <label className="field">
                  <span>청약통장</span>
                  <select
                    value={form.account == null ? '' : form.account > 0 ? 'yes' : 'no'}
                    onChange={(e) =>
                      set('account', e.target.value === '' ? null : e.target.value === 'yes' ? 1 : 0)
                    }
                  >
                    <option value="">모름</option>
                    <option value="yes">있음</option>
                    <option value="no">없음</option>
                  </select>
                </label>
                {num('household_size', '가구원 수', '명')}
                <label className="field">
                  <span>결혼</span>
                  <select
                    value={form.marital}
                    onChange={(e) => set('marital', e.target.value as Marital)}
                  >
                    <option value="">모름</option>
                    <option value="single">미혼</option>
                    <option value="planned">예비신혼부부</option>
                    <option value="married">기혼</option>
                  </select>
                </label>
                <label className="field">
                  <span>내 이름의 집</span>
                  <select
                    value={form.is_homeless}
                    onChange={(e) => set('is_homeless', e.target.value as YesNo)}
                  >
                    <option value="">모름</option>
                    <option value="yes">없음 (무주택)</option>
                    <option value="no">있음</option>
                  </select>
                </label>
                {num('kids', '미성년 자녀', '명', '없으면 0')}
              </div>
            </Fold>

            <Fold
              title="가족 (신혼부부·예비부부·한부모)"
              badge={family ? '넣음' : '해당하면 펼치기'}
              open={family}
            >
              <div className="fgrid">
                {form.marital === 'married' && (
                  <>
                    <label className="field">
                      <span>혼인신고한 달</span>
                      <input
                        type="month"
                        value={monthOf(form.wed)}
                        onChange={(e) => set('wed', monthSpan(e.target.value))}
                      />
                    </label>
                    <label className="field">
                      <span>맞벌이</span>
                      <select
                        value={form.dual}
                        onChange={(e) => set('dual', e.target.value as YesNo)}
                      >
                        <option value="">모름</option>
                        <option value="yes">부부 모두 소득 있음</option>
                        <option value="no">한 사람만 소득 있음</option>
                      </select>
                    </label>
                  </>
                )}
                {Number(form.kids) > 0 && (
                  <label className="field">
                    <span>막내가 태어난 달</span>
                    <input
                      type="month"
                      value={monthOf(form.kid)}
                      onChange={(e) => set('kid', monthSpan(e.target.value))}
                    />
                  </label>
                )}
                {[form.wed, form.kid].some((s) => s && !monthOf(s)) && (
                  <p className="muted small wide">
                    {form.wed && !monthOf(form.wed) && `혼인신고 ${form.wed.from} ~ ${form.wed.until}. `}
                    {form.kid && !monthOf(form.kid) && `막내 ${form.kid.from} ~ ${form.kid.until} 출생. `}
                    기준 경계에 걸리면 달을 넣어 주세요.
                  </p>
                )}
                <label className="check wide">
                  <input
                    type="checkbox"
                    checked={form.pregnant}
                    onChange={(e) => set('pregnant', e.target.checked)}
                  />
                  임신 중 (태아도 자녀로 봐요)
                </label>
                <label className="check wide">
                  <input
                    type="checkbox"
                    checked={form.housing_benefit}
                    onChange={(e) => set('housing_benefit', e.target.checked)}
                  />
                  주거급여를 받아요
                </label>
              </div>
            </Fold>

            <Fold title="소득·자산" open>
              <div className="fgrid">
                {num('income', couple ? '부부 합산 월소득' : '본인 월소득', '만원', '예: 250')}
                {num('assets', couple ? '부부 합산 총자산' : '총자산', '만원', '예: 3000')}
                {num('car', '자동차', '만원', '없으면 0')}
                <label className="field">
                  <span>수급·차상위</span>
                  <select
                    value={form.welfare_status}
                    onChange={(e) => set('welfare_status', e.target.value as WelfareStatus)}
                  >
                    {Object.entries(WELFARE).map(([k, v]) => (
                      <option key={k} value={k}>
                        {v}
                      </option>
                    ))}
                  </select>
                </label>
              </div>
            </Fold>

            <Fold
              title="부모 정보"
              badge={form.parents ? '넣음' : '2순위·대학생 계층에 필요'}
              open={form.parents}
            >
              <label className="check">
                <input
                  type="checkbox"
                  checked={form.parents}
                  onChange={(e) => set('parents', e.target.checked)}
                />
                부모 정보 넣기
              </label>
              {form.parents && (
                <div className="fgrid">
                  {num('p_size', '부모 쪽 가구원', '명', '본인 제외')}
                  {num('p_income', '부모 월소득', '만원')}
                  {num('p_assets', '부모 총자산', '만원')}
                  {num('p_car', '부모 자동차', '만원')}
                  <label className="field">
                    <span>부모 이름의 집</span>
                    <select
                      value={form.p_homeless}
                      onChange={(e) => set('p_homeless', e.target.value as YesNo)}
                    >
                      <option value="">모름</option>
                      <option value="yes">없음 (무주택)</option>
                      <option value="no">있음</option>
                    </select>
                  </label>
                </div>
              )}
            </Fold>

            <Fold title="지역" open badge={form.places.length ? form.places.join('·') : undefined}>
              <div className="fgrid">
                <label className="field">
                  <span>사는 곳</span>
                  <select
                    value={form.current_region}
                    onChange={(e) => {
                      set('current_region', e.target.value)
                      set('current_place', '')
                    }}
                  >
                    <option value="">모름</option>
                    {REGIONS.map((r) => (
                      <option key={r} value={r}>
                        {r}
                      </option>
                    ))}
                  </select>
                </label>
                <label className="field">
                  <span>사는 구·시</span>
                  <select
                    value={form.current_place}
                    disabled={!homePlaces(form.current_region).length}
                    onChange={(e) => set('current_place', e.target.value)}
                  >
                    <option value="">모름</option>
                    {homePlaces(form.current_region).map((p) => (
                      <option key={p}>{p}</option>
                    ))}
                  </select>
                </label>
              </div>
              <p className="label">
                희망 시·도 <span className="muted">(안 고르면 전국)</span>
              </p>
              <div className="chips">
                {REGIONS.map((r) => (
                  <button
                    key={r}
                    type="button"
                    className={`pchip${form.wanted.includes(r) ? ' on' : ''}`}
                    onClick={() => toggle('wanted', r)}
                  >
                    {SHORT(r)}
                  </button>
                ))}
              </div>
              {placeSido.map((sido) => (
                <div key={sido}>
                  <p className="label">
                    {SHORT(sido)} 안에서 구·시 고르기{' '}
                    <span className="muted">(안 고르면 {SHORT(sido)} 전체)</span>
                  </p>
                  <div className="chips place-grid">
                    {PLACES[sido].map((p) => (
                      <button
                        key={p}
                        type="button"
                        className={`pchip small${form.places.includes(p) ? ' on' : ''}`}
                        onClick={() => toggle('places', p)}
                      >
                        {p}
                      </button>
                    ))}
                  </div>
                </div>
              ))}
            </Fold>

            <Fold title="월세·보증금, 기준 날짜">
              <div className="fgrid">
                {num('rent', '월세 상한', '만원', '예: 30')}
                {num('deposit', '보증금 상한', '만원')}
                <label className="field wide">
                  <span>기준 날짜 (이날 기준으로 마감을 봐요)</span>
                  <input type="date" value={today} onChange={(e) => setToday(e.target.value)} />
                </label>
              </div>
            </Fold>

            <button type="submit" className="wide submit" disabled={busy}>
              {busy ? '판정 중…' : '이 조건으로 공고 찾기'}
            </button>
          </form>
        </section>
      </aside>

      <div className="result" hidden={mode !== 'form'}>
        {error && <div className="card error">{error}</div>}
        {!result && !error && (
          <div className="card empty">
            <h3>내가 신청할 수 있는 공고를 찾아 드려요</h3>
            <p className="muted">
              조건을 한 줄로 쓰거나 칸을 채우면, 열린 공고마다 자격·순위·필요 서류·일정을 공고문
              쪽수와 함께 보여 줘요. 판정은 코드가 해서 빠르고, 모델을 부르지 않아요.
            </p>
            {kakaoUrl && (
              <p className="kakao-channel">
                <a className="button kakao-button" href={kakaoUrl} target="_blank" rel="noopener">
                  카카오톡 채널에서 물어보기
                </a>
                <span className="muted small">
                  채널을 추가하면 휴대폰에서 조건 한 줄로 같은 판정을 받을 수 있어요.
                </span>
              </p>
            )}
          </div>
        )}
        {result && (
          <>
            <div className="summary card">
              <span className="muted small">{day} 기준</span>
              <span className="count action">신청 가능 {yes.length}</span>
              <span className="count hold">확인 필요 {check.length}</span>
              <span className="count silent">넘김 {skipped.length}</span>
              <span className="count other">직접 확인 {others.length}</span>
              <button type="button" className="secondary kakao-go" onClick={continueOnKakao}>
                카톡으로 이어서 물어보기
              </button>
            </div>
            {copied && (
              <p className="card kakao-copied small">
                조건을 복사했어요.{' '}
                {kakaoUrl
                  ? '열린 카카오톡 채팅방에 붙여 넣으면 같은 결과를 답해요.'
                  : '카카오톡 채널 "LH 청년 임대 공고 비서" 채팅방에 붙여 넣으면 같은 결과를 답해요.'}
                <code>{copied}</code>
              </p>
            )}
            <Section
              title="신청할 수 있어요"
              note="자격 기준(과 월세·보증금 상한)을 모두 통과한 공고예요. 순위 근거·서류·일정을 펼쳐 보세요."
              count={yes.length}
              tone="action"
              open
            >
              {onlyOne.length > 1 && (
                <p className="need">
                  매입임대 {onlyOne.length}건 중 한 곳만 골라 신청하세요. 중복 신청하면 전부 무효가 될
                  수 있어요.
                </p>
              )}
              <ul className="ncards">
                {yes.map((n) => (
                  <NoticeCard
                    key={`${n.pan_id}-${n.version}`}
                    n={n}
                    today={day}
                    mail={(to) =>
                      mailSearch(searched.current ?? toProfile(form), n.pan_id, to, day)
                    }
                  />
                ))}
              </ul>
            </Section>
            <Section
              title="확인이 더 필요해요"
              note="정보가 부족해 판단을 미룬 공고예요. 빠진 조건을 넣으면 바로 다시 볼 수 있어요."
              count={check.length}
              tone="hold"
              open={check.length > 0}
            >
              <ul className="ncards">
                {check.map((n) => (
                  <NoticeCard key={`${n.pan_id}-${n.version}`} n={n} today={day} />
                ))}
              </ul>
            </Section>
            <Section
              title="직접 확인할 공고"
              note="장기전세·국민임대처럼 아직 판정하지 않는 유형이에요. 대상과 공고문에서 볼 곳을 정리했어요."
              count={others.length}
              tone="other"
              open={false}
            >
              <ul className="ncards">
                {others.map((o) => (
                  <OtherCard key={o.pan_id} o={o} today={day} profile={asked} />
                ))}
              </ul>
            </Section>
            <Section
              title="넘긴 공고"
              note="자격이 안 되거나, 마감됐거나, 고른 지역에 집이 없는 공고와 그 이유예요."
              count={skipped.length}
              tone="silent"
              open={false}
            >
              <ul className="ncards">
                {skipped.map((n) => (
                  <NoticeCard key={`${n.pan_id}-${n.version}`} n={n} today={day} />
                ))}
              </ul>
            </Section>
          </>
        )}
      </div>
    </main>
  )
}
