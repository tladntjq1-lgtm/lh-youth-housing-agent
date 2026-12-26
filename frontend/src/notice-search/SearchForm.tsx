// 조건 입력: 한 줄로 말하기와 칸에 직접 넣기. 고르지 않은 칸은 '모름'이다 (#232).
import { homePlaces, PLACES, REGIONS, SHORT } from '../places'
import {
  DAYS,
  monthOf,
  MONTHS,
  monthSpan,
  withBirth,
  type Form,
  type Marital,
  type YesNo,
} from '../profileMapper'
import type { Example, Gender, StudentStatus, UserProfile, WelfareStatus } from '../types'
import Fold from './Fold'
import type { NoticeSearchState } from './useNoticeSearch'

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

const GENDER: Record<'' | Gender, string> = { '': '안 밝힘', male: '남성', female: '여성' }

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

export default function SearchForm({
  s,
  profiles,
}: {
  s: NoticeSearchState
  profiles: Example<UserProfile>[]
}) {
  const { form, setForm, set, toggle, line, setLine, heard, today, setToday, busy } = s
  const { search, understand, loadExample } = s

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

  return (
    <>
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
                    <strong>빠진 조건</strong> {heard.missing.join(', ')} → 아래 칸에서 채워 주세요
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
                    setForm((f) => withBirth(f, { birth_year: e.target.value.replace(/\D/g, '') }))
                  }
                />
              </label>
              <div className="field">
                <span>생일 (월·일, 선택)</span>
                <div className="md">
                  <select
                    aria-label="생일 월"
                    value={form.birth_month}
                    onChange={(e) => setForm((f) => withBirth(f, { birth_month: e.target.value }))}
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
                  {form.wed &&
                    !monthOf(form.wed) &&
                    `혼인신고 ${form.wed.from} ~ ${form.wed.until}. `}
                  {form.kid &&
                    !monthOf(form.kid) &&
                    `막내 ${form.kid.from} ~ ${form.kid.until} 출생. `}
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
    </>
  )
}
