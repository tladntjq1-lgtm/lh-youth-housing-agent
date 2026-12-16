// 조건 검색 (#19). 내 조건을 넣으면 공고 전체를 판정해 해당 / 확인 필요 / 조용히 넘긴 공고로 나눠 보여 준다.
// 조용히 넘긴 공고(자격 미달, 마감, 월세·보증금 초과)도 이유와 함께 보여 줘서, 틀린 SILENT를 사용자가 알아챌 수 있게 한다 (fix-later 4).
import { useState } from 'react'
import { parseConditions, searchNotices } from './api'
import type {
  Criterion,
  Example,
  OpenNotice,
  RankCheck,
  StudentStatus,
  UserProfile,
  WelfareStatus,
} from './types'

const REGIONS = [
  '서울특별시',
  '부산광역시',
  '대구광역시',
  '인천광역시',
  '광주광역시',
  '대전광역시',
  '울산광역시',
  '세종특별자치시',
  '경기도',
  '강원특별자치도',
  '충청북도',
  '충청남도',
  '전북특별자치도',
  '전라남도',
  '경상북도',
  '경상남도',
  '제주특별자치도',
]

const WELFARE: Record<WelfareStatus, string> = {
  none: '해당 없음',
  basic_livelihood: '생계·의료·주거급여 수급자',
  near_poverty: '차상위계층',
  single_parent: '한부모가족',
}
const STUDENT: Record<StudentStatus, string> = {
  none: '해당 없음',
  university: '대학생',
  job_seeker: '취업준비생',
}

// 금액은 만원 단위로 입력받는다 (520 → 5,200,000원)
interface Form {
  birth_date: string
  is_married: boolean
  is_homeless: boolean
  household_size: string
  income: string
  assets: string
  car: string
  welfare_status: WelfareStatus
  student_status: StudentStatus
  parents: boolean
  p_size: string
  p_income: string
  p_assets: string
  p_car: string
  p_homeless: boolean
  current_region: string
  wanted: string[]
  rent: string
  deposit: string
}

const EMPTY: Form = {
  birth_date: '',
  is_married: false,
  is_homeless: true,
  household_size: '1',
  income: '',
  assets: '',
  car: '',
  welfare_status: 'none',
  student_status: 'none',
  parents: false,
  p_size: '',
  p_income: '',
  p_assets: '',
  p_car: '',
  p_homeless: true,
  current_region: '서울특별시',
  wanted: [],
  rent: '',
  deposit: '',
}

function man(n?: number | null): string {
  return n == null ? '' : String(n / 10000)
}

function won(s: string): number | null {
  if (s.trim() === '') return null
  const n = Number(s)
  return Number.isFinite(n) ? Math.round(n * 10000) : null
}

function count(s: string): number | null {
  return s.trim() === '' ? null : Number(s)
}

function fromProfile(p: UserProfile): Form {
  return {
    birth_date: p.birth_date ?? '',
    is_married: !!p.is_married,
    is_homeless: p.is_homeless !== false,
    household_size: String(p.household_size),
    income: man(p.monthly_income),
    assets: man(p.total_assets),
    car: man(p.car_value),
    welfare_status: p.welfare_status ?? 'none',
    student_status: p.student_status ?? 'none',
    parents: p.parents.included,
    p_size: p.parents.household_size == null ? '' : String(p.parents.household_size),
    p_income: man(p.parents.monthly_income),
    p_assets: man(p.parents.total_assets),
    p_car: man(p.parents.car_value),
    p_homeless: p.parents.is_homeless !== false,
    current_region: p.current_region ?? '서울특별시',
    wanted: [...p.wanted_regions],
    rent: man(p.max_monthly_rent),
    deposit: man(p.max_deposit),
  }
}

function toProfile(f: Form): Omit<UserProfile, 'user_id'> {
  return {
    birth_date: f.birth_date || null,
    is_married: f.is_married,
    is_homeless: f.is_homeless,
    household_size: count(f.household_size) ?? 1,
    monthly_income: won(f.income),
    total_assets: won(f.assets),
    car_value: won(f.car),
    welfare_status: f.welfare_status,
    student_status: f.student_status,
    parents: f.parents
      ? {
          included: true,
          household_size: count(f.p_size),
          monthly_income: won(f.p_income),
          total_assets: won(f.p_assets),
          car_value: won(f.p_car),
          is_homeless: f.p_homeless,
        }
      : { included: false },
    current_region: f.current_region || null,
    wanted_regions: f.wanted,
    max_monthly_rent: won(f.rent),
    max_deposit: won(f.deposit),
  }
}

function seoulToday(): string {
  // sv-SE 형식이 YYYY-MM-DD다
  return new Date().toLocaleDateString('sv-SE', { timeZone: 'Asia/Seoul' })
}

function wonText(n: number) {
  return `${n.toLocaleString('ko-KR')}원`
}

function CriterionLine({ c }: { c: Criterion }) {
  return (
    <li>
      <span className={`chip ${c.result}`}>{c.criterion}</span> 내 조건 {c.user_value} / 공고 기준{' '}
      {c.rule}
      {c.citation && <span className="muted"> (공고문 {c.citation.page}쪽)</span>}
    </li>
  )
}

const MARK = { pass: '✓', fail: '✗', unknown: '?' } as const

// 순위마다 결과와 이유 (#19). 고른 순위를 표시하고, 다른 순위가 왜 안 되는지 보여 준다.
function RankChecks({ checks, chosen }: { checks: RankCheck[]; chosen?: number | null }) {
  if (checks.length === 0) return null
  return (
    <ul className="rank-list small">
      {checks.map((c) => (
        <li key={c.rank} className={`rank ${c.result}${c.rank === chosen ? ' chosen' : ''}`}>
          <strong>
            {MARK[c.result]} {c.title}
          </strong>
          {c.rank === chosen && <span className="chip pass">이 순위로 신청</span>}
          {c.page != null && <span className="muted"> (공고문 {c.page}쪽)</span>}
          <ul>
            {c.criteria.map((x) => (
              <li key={x.criterion}>
                <span className={`chip ${x.result}`}>{x.criterion}</span> 내 조건 {x.user_value} /
                기준 {x.rule}
              </li>
            ))}
          </ul>
          {c.note && <p className="muted">{c.note}</p>}
        </li>
      ))}
    </ul>
  )
}

function NoticeItem({ n }: { n: OpenNotice }) {
  const d = n.decision
  const tone = n.action === 'ACTION' ? 'action' : n.action === 'HOLD' ? 'hold' : 'silent'
  const failed = d.eligibility.filter((c) => c.result === 'fail')
  return (
    <li className={`notice-item ${tone}`}>
      <div className="notice-head">
        <span className={`badge ${tone}`}>{n.action}</span>
        <strong>{n.title}</strong>
      </div>
      <p className="muted small">
        {n.region} · {n.supply_type}
        {n.apply_end ? ` · ${n.apply_end.slice(0, 10)} 마감` : ''}
        {d.eligible_rank ? ` · ${d.eligible_rank}순위로 신청 가능` : ''}
        {n.rules_source === 'none' ? ' · 공고 조사 전' : ''}
      </p>
      {n.filtered_reason && <p className="hidden-reason">숨긴 이유: {n.filtered_reason}</p>}
      {failed.length > 0 && (
        <ul className="fail-list small">
          {failed.map((c) => (
            <CriterionLine key={c.criterion} c={c} />
          ))}
        </ul>
      )}
      {n.action === 'HOLD' && d.missing_info.length > 0 && (
        <p className="small">더 필요한 정보: {d.missing_info.join(', ')}</p>
      )}
      {(d.rank_checks?.length ?? 0) > 0 && (
        <details className="small" open={n.action !== 'SILENT'}>
          <summary>순위별 확인 (1·2·3순위)</summary>
          <p className="muted">
            2순위는 본인과 부모 가구원 수를 합친 가구 기준, 3순위는 본인 소득·자산만 봐요.
          </p>
          <RankChecks checks={d.rank_checks ?? []} chosen={d.eligible_rank} />
        </details>
      )}
      {n.rent.known ? (
        <details className="small">
          <summary>
            월세·보증금 상한 이하 주택 {n.rent.affordable}곳 / 전체 {n.rent.total}곳
          </summary>
          {n.rent.cheapest.length > 0 ? (
            <ul>
              {n.rent.cheapest.map((h) => (
                <li key={`${h.address}-${h.unit}`}>
                  {h.address} {h.unit} ({h.house_type}
                  {h.area ? `, ${h.area}㎡` : ''}) · 보증금 {wonText(h.deposit)} · 월{' '}
                  {wonText(h.monthly_rent)}
                </li>
              ))}
            </ul>
          ) : (
            <p className="muted">상한 이하인 주택이 없어요.</p>
          )}
        </details>
      ) : (
        <p className="muted small">임대조건(공급주택목록)을 아직 모르는 공고예요.</p>
      )}
    </li>
  )
}

function Group({ title, note, items }: { title: string; note: string; items: OpenNotice[] }) {
  return (
    <section className="card">
      <h3>
        {title} <span className="muted">{items.length}건</span>
      </h3>
      <p className="muted small">{note}</p>
      {items.length > 0 ? (
        <ul className="notice-list">
          {items.map((n) => (
            <NoticeItem key={`${n.pan_id}-${n.version}`} n={n} />
          ))}
        </ul>
      ) : (
        <p className="muted small">없음</p>
      )}
    </section>
  )
}

const ONE_LINE_EXAMPLES = [
  '27세 미혼 무주택 월소득 250 자산 3000 차 0 서울 경기 월세 30',
  '27세 미혼 무주택 월소득 650 자산 3000 차 0 부모 2인 부모 소득 100 부모 자산 0 부모 차 0 서울',
  '대학생 21살 미혼 무주택 소득 0 자산 300 차 0 서울',
]

export default function NoticeSearch({
  profiles,
  hidden: off = false,
}: {
  profiles: Example<UserProfile>[]
  hidden?: boolean
}) {
  const [form, setForm] = useState<Form>(EMPTY)
  const [line, setLine] = useState('')
  const [heard, setHeard] = useState<{ said: string[]; missing: string[] } | null>(null)
  const [today, setToday] = useState(seoulToday())
  const [result, setResult] = useState<{ today: string; notices: OpenNotice[] } | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  function set<K extends keyof Form>(key: K, value: Form[K]) {
    setForm((f) => ({ ...f, [key]: value }))
  }

  function toggleRegion(r: string) {
    setForm((f) => ({
      ...f,
      wanted: f.wanted.includes(r) ? f.wanted.filter((x) => x !== r) : [...f.wanted, r],
    }))
  }

  async function search(f: Form = form, day: string = today) {
    setBusy(true)
    setError(null)
    try {
      setResult(await searchNotices(toProfile(f), day))
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  // 한 줄로 말하기: 서버가 읽은 조건으로 아래 입력칸을 채우고 바로 찾는다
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
    void search(f)
  }

  const notices = result?.notices ?? []
  const yes = notices.filter((n) => n.shown && n.action === 'ACTION')
  const check = notices.filter((n) => n.shown && n.action !== 'ACTION')
  const hidden = notices.filter((n) => !n.shown)

  const num = (key: keyof Form, label: string, unit: string, hint?: string) => (
    <label>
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

  return (
    <main hidden={off}>
      <aside>
        <section className="card one-line">
          <h3>한 줄로 말하기</h3>
          <p className="muted small">
            내 상황을 한 줄로 쓰면 알아듣고 아래 칸을 채운 뒤 바로 찾아요. 금액은 만 원 단위예요.
            '무주택x', '미혼 아님'처럼 써도 돼요. 저장하지 않아요.
          </p>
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
              placeholder="예: 27세 미혼 무주택 월소득 250 자산 3000 차 0 서울 경기"
            />
            <button type="submit" className="wide" disabled={busy || !line.trim()}>
              {busy ? '찾는 중…' : '알아듣고 찾기'}
            </button>
          </form>
          <div className="buttons">
            {ONE_LINE_EXAMPLES.map((ex, i) => (
              <button
                key={ex}
                type="button"
                className="secondary small-btn"
                title={ex}
                onClick={() => {
                  setLine(ex)
                  void understand(ex)
                }}
              >
                {['기본 예', '3인 가족 2순위', '대학생'][i]}
              </button>
            ))}
          </div>
          {heard && (
            <div className="heard small">
              {heard.said.length === 0 ? (
                <p>
                  알아들은 조건이 없어요. 나이, 미혼, 무주택, 월소득, 자산, 차, 지역을 넣어 주세요.
                </p>
              ) : (
                <>
                  <p>
                    <strong>알아들은 조건:</strong> {heard.said.join(', ')}
                  </p>
                  {heard.missing.length > 0 && (
                    <p>
                      <strong>빠진 조건:</strong> {heard.missing.join(', ')}. 아래 칸에서 채우거나
                      고쳐 주세요 (혼인·무주택은 기본값 미혼·무주택으로 넣었어요).
                    </p>
                  )}
                </>
              )}
            </div>
          )}
        </section>

        <section className="card">
          <h3>내 조건</h3>
          <p className="muted small">예제 프로필을 불러오거나 직접 넣어요. 저장하지 않아요.</p>
          <div className="buttons">
            {profiles.map((p) => (
              <button
                key={p.id}
                type="button"
                className="secondary small-btn"
                title={p.note ?? ''}
                onClick={() => loadExample(p.data)}
              >
                {p.id}
              </button>
            ))}
          </div>

          <form
            className="search-form"
            onSubmit={(e) => {
              e.preventDefault()
              void search()
            }}
          >
            <label>
              <span>생년월일</span>
              <input
                type="date"
                value={form.birth_date}
                onChange={(e) => set('birth_date', e.target.value)}
              />
            </label>
            <div className="checks">
              <label>
                <input
                  type="checkbox"
                  checked={!form.is_married}
                  onChange={(e) => set('is_married', !e.target.checked)}
                />{' '}
                미혼
              </label>
              <label>
                <input
                  type="checkbox"
                  checked={form.is_homeless}
                  onChange={(e) => set('is_homeless', e.target.checked)}
                />{' '}
                무주택
              </label>
            </div>
            {num('household_size', '가구원 수', '명')}
            {num('income', '본인 월소득', '만원', '예: 300')}
            {num('assets', '총자산', '만원')}
            {num('car', '자동차', '만원')}
            <label>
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
            <label>
              <span>학생·취준</span>
              <select
                value={form.student_status}
                onChange={(e) => set('student_status', e.target.value as StudentStatus)}
              >
                {Object.entries(STUDENT).map(([k, v]) => (
                  <option key={k} value={k}>
                    {v}
                  </option>
                ))}
              </select>
            </label>

            <label className="wide">
              <input
                type="checkbox"
                checked={form.parents}
                onChange={(e) => set('parents', e.target.checked)}
              />{' '}
              부모 정보 넣기 (2순위 판정에 필요)
            </label>
            {form.parents && (
              <fieldset>
                {num('p_size', '부모 쪽 가구원', '명', '본인 제외')}
                {num('p_income', '부모 월소득', '만원')}
                {num('p_assets', '부모 총자산', '만원')}
                {num('p_car', '부모 자동차', '만원')}
                <label>
                  <input
                    type="checkbox"
                    checked={form.p_homeless}
                    onChange={(e) => set('p_homeless', e.target.checked)}
                  />{' '}
                  부모도 무주택
                </label>
              </fieldset>
            )}

            <label>
              <span>사는 곳</span>
              <select
                value={form.current_region}
                onChange={(e) => set('current_region', e.target.value)}
              >
                {REGIONS.map((r) => (
                  <option key={r}>{r}</option>
                ))}
              </select>
            </label>
            <div className="wide">
              <span className="muted small">희망 지역 (고르지 않으면 전체)</span>
              <div className="region-grid">
                {REGIONS.map((r) => (
                  <label key={r} className="small">
                    <input
                      type="checkbox"
                      checked={form.wanted.includes(r)}
                      onChange={() => toggleRegion(r)}
                    />{' '}
                    {r.replace(/특별자치도|특별자치시|특별시|광역시|도$/, '')}
                  </label>
                ))}
              </div>
            </div>
            {num('rent', '월세 상한', '만원', '예: 30')}
            {num('deposit', '보증금 상한', '만원')}
            <label>
              <span>기준 날짜</span>
              <input type="date" value={today} onChange={(e) => setToday(e.target.value)} />
            </label>
            <p className="muted small wide">
              기준 날짜에 마감이 지난 공고는 '조용히 넘긴 공고'에 마감으로 나와요. 시연할 때는
              날짜를 공고 기간 안으로 바꿔요.
            </p>
            <button type="submit" className="wide" disabled={busy}>
              {busy ? '판정 중…' : '공고 찾기'}
            </button>
          </form>
        </section>
      </aside>

      <div className="result">
        {error && <div className="card error">{error}</div>}
        {!result && !error && (
          <div className="card empty">
            조건을 넣고 '공고 찾기'를 누르면 공고마다 판정 결과가 나와요. 모델을 부르지 않아 빨라요.
          </div>
        )}
        {result && (
          <>
            <p className="muted small">
              {result.today} 기준 공고 {notices.length}건 판정 (판정은 코드가 하고 근거는 공고문
              쪽수로 보여요)
            </p>
            <Group
              title="신청할 수 있어요"
              note="자격 기준과 월세·보증금 상한을 모두 통과한 공고예요."
              items={yes}
            />
            <Group
              title="확인이 더 필요해요"
              note="정보가 부족하거나 공고 조사 전이라 판단을 보류한 공고예요."
              items={check}
            />
            <Group
              title="조용히 넘긴 공고"
              note="알림을 보내지 않은 공고와 그 이유예요. 이유가 이상하면 조건을 다시 확인해 보세요."
              items={hidden}
            />
          </>
        )}
      </div>
    </main>
  )
}
