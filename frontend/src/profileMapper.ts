// 조건 칸의 값(Form)과 서버 프로필을 서로 바꾸는 일 (#19, #232). 화면과 떨어져 있어 따로 시험한다.
import { SHORT, sidoOf } from './places.ts'
import type { Gender, StudentStatus, UserProfile, WelfareStatus } from './types'

export type YesNo = '' | 'yes' | 'no'
export type Marital = '' | 'single' | 'planned' | 'married'

const yesNo = (v?: boolean | null): YesNo => (v == null ? '' : v ? 'yes' : 'no')
const known = (v: YesNo): boolean | null => (v === '' ? null : v === 'yes')

function maritalOf(p: UserProfile): Marital {
  if (p.marriage_planned) return 'planned'
  return p.is_married == null ? '' : p.is_married ? 'married' : 'single'
}

// 날짜를 정확히 모를 때 가능한 첫날과 마지막 날
export interface Span {
  from: string
  until: string
}

// 금액은 만원 단위로 입력받는다 (520 → 5,200,000원)
// 고르지 않은 칸은 ''이나 null로 두고 확정값으로 바꾸지 않는다 (#232)
export interface Form {
  // 생일(정확) 또는 태어난 해. 둘 다 모르면 한 줄 입력에서 받은 출생일 범위(span)
  birth_date: string
  birth_year: string
  // 생일 월·일 (#148). 태어난 해와 셋이 다 있어야 birth_date가 된다
  birth_month: string
  birth_day: string
  birth_span: { from: string; until: string } | null
  marital: Marital
  wed: Span | null
  kids: string
  kid: Span | null
  pregnant: boolean
  dual: YesNo
  housing_benefit: boolean
  is_homeless: YesNo
  household_size: string
  income: string
  assets: string
  car: string
  welfare_status: WelfareStatus
  student_status: '' | StudentStatus
  gender: '' | Gender
  account: number | null
  parents: boolean
  p_size: string
  p_income: string
  p_assets: string
  p_car: string
  p_homeless: YesNo
  current_region: string
  current_place: string
  wanted: string[]
  places: string[]
  rent: string
  deposit: string
}

export const EMPTY: Form = {
  birth_date: '',
  birth_year: '',
  birth_month: '',
  birth_day: '',
  birth_span: null,
  marital: '',
  wed: null,
  kids: '',
  kid: null,
  pregnant: false,
  dual: '',
  housing_benefit: false,
  is_homeless: '',
  household_size: '1',
  income: '',
  assets: '',
  car: '',
  welfare_status: 'none',
  student_status: '',
  gender: '',
  account: null,
  parents: false,
  p_size: '',
  p_income: '',
  p_assets: '',
  p_car: '',
  p_homeless: '',
  current_region: '',
  current_place: '',
  wanted: [],
  places: [],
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

// '2000년생'은 태어난 해 칸으로, '만 27세'처럼 해가 걸치는 범위는 span으로 둔다
function birthFields(
  p: UserProfile,
): Pick<Form, 'birth_date' | 'birth_year' | 'birth_month' | 'birth_day' | 'birth_span'> {
  const a = p.birth_date ?? ''
  const b = p.birth_until ?? ''
  const none = { birth_month: '', birth_day: '' }
  if (!b || a === b)
    return {
      birth_date: a,
      birth_year: a.slice(0, 4),
      birth_month: a.slice(5, 7),
      birth_day: a.slice(8, 10),
      birth_span: null,
    }
  const wholeYear =
    a.slice(4) === '-01-01' && b.slice(4) === '-12-31' && a.slice(0, 4) === b.slice(0, 4)
  if (wholeYear) return { ...none, birth_date: '', birth_year: a.slice(0, 4), birth_span: null }
  return { ...none, birth_date: '', birth_year: '', birth_span: { from: a, until: b } }
}

// 태어난 해 + 월 + 일이 모두 있고 있는 날짜면 정확한 생일로 쓴다
export function withBirth(
  f: Form,
  patch: Partial<Pick<Form, 'birth_year' | 'birth_month' | 'birth_day'>>,
): Form {
  const n = { ...f, ...patch, birth_span: null }
  let date = ''
  if (/^\d{4}$/.test(n.birth_year) && n.birth_month && n.birth_day) {
    date = `${n.birth_year}-${n.birth_month}-${n.birth_day}`
    const d = new Date(`${date}T00:00:00Z`)
    if (Number.isNaN(d.getTime()) || d.getUTCDate() !== Number(n.birth_day)) date = ''
  }
  return { ...n, birth_date: date }
}

export const MONTHS = Array.from({ length: 12 }, (_, i) => String(i + 1).padStart(2, '0'))
export const DAYS = Array.from({ length: 31 }, (_, i) => String(i + 1).padStart(2, '0'))

function birthOf(f: Form): Pick<UserProfile, 'birth_date' | 'birth_until'> {
  if (f.birth_date) return { birth_date: f.birth_date, birth_until: null }
  if (/^\d{4}$/.test(f.birth_year.trim())) {
    const y = f.birth_year.trim()
    return { birth_date: `${y}-01-01`, birth_until: `${y}-12-31` }
  }
  if (f.birth_span) return { birth_date: f.birth_span.from, birth_until: f.birth_span.until }
  return { birth_date: null, birth_until: null }
}

function spanOf(from?: string | null, until?: string | null): Span | null {
  return from ? { from, until: until ?? from } : null
}

// 한 달 안이면 월 입력칸에 보여 준다 ('결혼 3년차'처럼 해가 걸치면 빈칸 + 아래 글)
export function monthOf(s: Span | null): string {
  return s && s.from.slice(0, 7) === s.until.slice(0, 7) ? s.from.slice(0, 7) : ''
}

export function monthSpan(v: string): Span | null {
  if (!/^\d{4}-\d{2}$/.test(v)) return null
  const [y, m] = v.split('-').map(Number)
  const last = new Date(Date.UTC(y, m, 0)).getUTCDate()
  return { from: `${v}-01`, until: `${v}-${last}` }
}

export function fromProfile(p: UserProfile): Form {
  return {
    ...birthFields(p),
    marital: maritalOf(p),
    wed: spanOf(p.marriage_date, p.marriage_date_until),
    kids: p.children_count == null ? '' : String(p.children_count),
    kid: spanOf(p.youngest_child_birth, p.youngest_child_birth_until),
    pregnant: !!p.pregnant,
    dual: yesNo(p.is_dual_income),
    housing_benefit: !!p.housing_benefit,
    is_homeless: yesNo(p.is_homeless),
    household_size: String(p.household_size),
    income: man(p.monthly_income),
    assets: man(p.total_assets),
    car: man(p.car_value),
    welfare_status: p.welfare_status ?? 'none',
    student_status: p.student_status ?? '',
    gender: p.gender ?? '',
    account: p.subscription_count ?? null,
    parents: p.parents.included,
    p_size: p.parents.household_size == null ? '' : String(p.parents.household_size),
    p_income: man(p.parents.monthly_income),
    p_assets: man(p.parents.total_assets),
    p_car: man(p.parents.car_value),
    p_homeless: yesNo(p.parents.is_homeless),
    current_region: p.current_region ?? '',
    current_place: p.current_place ?? '',
    wanted: [...p.wanted_regions],
    places: [...(p.wanted_places ?? [])],
    rent: man(p.max_monthly_rent),
    deposit: man(p.max_deposit),
  }
}

export function toProfile(f: Form): Omit<UserProfile, 'user_id'> {
  const married = f.marital === 'married'
  return {
    ...birthOf(f),
    is_married: f.marital === '' ? null : married,
    marriage_planned: f.marital === 'planned',
    marriage_date: married ? (f.wed?.from ?? null) : null,
    marriage_date_until: married ? (f.wed?.until ?? null) : null,
    is_dual_income: known(f.dual),
    children_count: count(f.kids),
    youngest_child_birth: Number(f.kids) > 0 ? (f.kid?.from ?? null) : null,
    youngest_child_birth_until: Number(f.kids) > 0 ? (f.kid?.until ?? null) : null,
    pregnant: f.pregnant,
    housing_benefit: f.housing_benefit || null,
    is_homeless: known(f.is_homeless),
    household_size: count(f.household_size) ?? 1,
    monthly_income: won(f.income),
    total_assets: won(f.assets),
    car_value: won(f.car),
    welfare_status: f.welfare_status,
    student_status: f.student_status || null,
    gender: f.gender || null,
    subscription_count: f.account,
    parents: f.parents
      ? {
          included: true,
          household_size: count(f.p_size),
          monthly_income: won(f.p_income),
          total_assets: won(f.p_assets),
          car_value: won(f.p_car),
          is_homeless: known(f.p_homeless),
        }
      : { included: false },
    current_region: f.current_region || null,
    current_place: f.current_place || null,
    wanted_regions: f.wanted,
    wanted_places: f.places,
    max_monthly_rent: won(f.rent),
    max_deposit: won(f.deposit),
  }
}

// '2023년 5월'. 해가 걸치면 첫 해만 쓴다
function spanText(s: Span): string {
  const [y, m] = s.from.split('-')
  return monthOf(s) ? `${y}년 ${Number(m)}월` : `${y}년`
}

// 카카오톡 챗봇이 읽는 한 줄 (#48). 서버의 한 줄 읽기(kakao.parse)와 같은 낱말을 쓴다.
// 금액은 만 원 단위. 기준일이 오늘이 아니면 '기준 M/D'를 붙인다.
export function kakaoLine(f: Form, day: string, today: string): string {
  const out: string[] = []
  if (f.birth_date) out.push(f.birth_date.replaceAll('-', '.'))
  else if (/^\d{4}$/.test(f.birth_year.trim())) out.push(`${f.birth_year.trim()}년생`)
  if (f.student_status === 'university') out.push('대학생')
  if (f.student_status === 'job_seeker') out.push('취준생')
  if (f.student_status === 'none') out.push('대학생 아님')
  if (f.gender) out.push(f.gender === 'male' ? '남성' : '여성')
  if (f.account != null) out.push(f.account > 0 ? '청약통장 있음' : '청약통장 없음')
  if (f.marital) out.push({ single: '미혼', planned: '예비신혼부부', married: '기혼' }[f.marital])
  if (f.marital === 'married' && f.wed) out.push(`${spanText(f.wed)} 혼인신고`)
  if (f.kids.trim()) out.push(Number(f.kids) > 0 ? `자녀 ${f.kids.trim()}명` : '자녀 없음')
  if (Number(f.kids) > 0 && f.kid) out.push(`막내 ${spanText(f.kid)}생`)
  if (f.pregnant) out.push('임신 중')
  if (f.dual) out.push(f.dual === 'yes' ? '맞벌이' : '외벌이')
  if (f.housing_benefit) out.push('주거급여')
  if (f.is_homeless) out.push(f.is_homeless === 'yes' ? '무주택' : '유주택')
  if (Number(f.household_size) > 1) out.push(`${f.household_size}인 가구`)
  if (f.income.trim()) out.push(`월소득 ${f.income.trim()}`)
  if (f.assets.trim()) out.push(`자산 ${f.assets.trim()}`)
  if (f.car.trim()) out.push(Number(f.car) ? `차 ${f.car.trim()}` : '차 없음')
  const welfare = { basic_livelihood: '수급자', near_poverty: '차상위', single_parent: '한부모' }
  if (f.welfare_status !== 'none') out.push(welfare[f.welfare_status])
  if (f.parents) {
    if (f.p_size.trim()) out.push(`부모 ${f.p_size.trim()}인`)
    if (f.p_income.trim()) out.push(`부모 소득 ${f.p_income.trim()}`)
    if (f.p_assets.trim()) out.push(`부모 자산 ${f.p_assets.trim()}`)
    if (f.p_car.trim()) out.push(Number(f.p_car) ? `부모 차 ${f.p_car.trim()}` : '부모 차 없음')
  }
  const home = f.current_place || (f.current_region ? SHORT(f.current_region) : '')
  if (home) out.push(`${home} 거주`)
  const wantedShort = f.wanted
    .filter((r) => !f.places.some((p) => sidoOf(p) === r))
    .map((r) => SHORT(r))
  out.push(...f.places, ...wantedShort)
  if (f.rent.trim()) out.push(`월세 ${f.rent.trim()}`)
  if (f.deposit.trim()) out.push(`보증금 ${f.deposit.trim()}`)
  if (day !== today) {
    const [, m, d] = day.split('-').map(Number)
    out.push(`기준 ${m}/${d}`)
  }
  return out.join(' ')
}
