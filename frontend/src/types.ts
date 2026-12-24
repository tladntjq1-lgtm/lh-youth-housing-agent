// docs/contracts.md 와 backend/app/contracts.py 를 따른다

export type Action = 'ACTION' | 'SILENT' | 'HOLD'
export type Result = 'pass' | 'fail' | 'unknown'

export interface Citation {
  pan_id: string
  version: number
  page: number
  quote: string
  chunk_id?: string | null
}

export interface Criterion {
  criterion: string
  result: Result
  user_value: string
  rule: string
  citation?: Citation | null
}

// 순위 하나의 결과 (#19): 왜 이 순위인지, 다른 순위는 왜 안 되는지
export interface RankCheck {
  rank: number
  group?: string | null // 행복주택 계층 (예: 청년 계층)
  result: Result
  title: string
  page?: number | null
  criteria: Criterion[]
  note?: string | null
}

export interface ParsedConditions {
  profile: UserProfile
  said: string[]
  missing: string[]
  today: string
}

// 모델이 쓴 설명(제안)과 서버가 확정한 설명, 바꾼 이유 (#91)
export interface ExplanationCheck {
  proposal?: string | null
  final: string
  overrides: string[]
  model?: string | null
}

export interface Decision {
  decision_id: string
  event_id: string
  pan_id: string
  version: number
  user_id: string
  action: Action
  reason: string
  eligible_rank?: number | null
  eligibility: Criterion[]
  documents: { name: string; citation?: Citation | null }[]
  schedule: {
    name: string
    start?: string | null
    end?: string | null
    citation?: Citation | null
  }[]
  // 중복 신청 금지 같은 유의 사항 (#205)
  cautions?: { name: string; text: string; citation?: Citation | null }[]
  missing_info: string[]
  proposed_action?: { type: string; status: string } | null
  decided_at: string
  model?: string | null
  trace_id?: string | null
  // 정정으로 글이 바뀐 공고문 쪽 (#17)
  changed_pages?: number[]
  rank_checks?: RankCheck[]
  explanation_check?: ExplanationCheck | null
}

export interface OutboxItem {
  id: string
  event_id: string
  decision_id: string
  user_id: string
  type: string
  created_at: string
  payload_path: string
}

export type StreamEvent =
  | { type: 'step'; node: string; message: string }
  | { type: 'decision'; decision: Decision }
  | { type: 'approval_required'; thread_id: string; proposed_action: { type: string } }
  | { type: 'done'; action: Action | null; approval: string; outbox: OutboxItem[] }
  | { type: 'error'; message: string }

export interface Example<T> {
  id: string
  note: string | null
  data: T
}

export interface NoticeEvent {
  event_id: string
  event_type: 'new' | 'correction' | 'duplicate'
  pan_id: string
  title: string
  region: string
  supply_type: string
  apply_start?: string | null
  apply_end?: string | null
  version: number
  detail_url?: string | null
}

export interface ParentsInfo {
  included: boolean
  household_size?: number | null
  monthly_income?: number | null
  total_assets?: number | null
  car_value?: number | null
  is_homeless?: boolean | null
}

export type WelfareStatus = 'none' | 'basic_livelihood' | 'near_poverty' | 'single_parent'
export type StudentStatus = 'none' | 'university' | 'job_seeker'
export type Gender = 'male' | 'female'

export interface UserProfile {
  user_id: string
  birth_date?: string | null
  // 생일을 정확히 모를 때 가장 늦은 출생일 (birth_date는 가장 이른 출생일)
  birth_until?: string | null
  is_married?: boolean | null
  // 가족 조건 (#166). 날짜를 정확히 모르면 가장 이른 날과 가장 늦은 날(_until)
  marriage_date?: string | null
  marriage_date_until?: string | null
  marriage_planned?: boolean
  is_dual_income?: boolean | null
  children_count?: number | null
  youngest_child_birth?: string | null
  youngest_child_birth_until?: string | null
  pregnant?: boolean
  housing_benefit?: boolean | null
  is_homeless?: boolean | null
  household_size: number
  monthly_income?: number | null
  total_assets?: number | null
  car_value?: number | null
  welfare_status?: WelfareStatus
  student_status?: StudentStatus
  // 남성전용·여성전용 집을 가른다. 모르면 null
  gender?: Gender | null
  // 청약통장 납입 횟수. 없으면 0, 있으면 1 이상, 모르면 null (#174)
  subscription_count?: number | null
  parents: ParentsInfo
  current_region?: string | null
  current_place?: string | null
  wanted_regions: string[]
  wanted_places?: string[]
  max_monthly_rent?: number | null
  max_deposit?: number | null
}

// 조건 검색 (#19). backend/app/open_notices.py NoticeResult
export interface House {
  address: string
  unit: string
  house_type: string
  gender: string
  area?: number | null
  deposit: number
  monthly_rent: number
}

export interface OpenNotice {
  // 공고 기관 (#113). 없으면 LH
  agency?: string
  pan_id: string
  version: number
  title: string
  region: string
  supply_type: string
  apply_end?: string | null
  detail_url?: string | null
  rules_source: 'agent' | 'manual' | 'none'
  action: Action
  shown: boolean
  filtered_reason?: string | null
  decision: Decision
  rent: {
    known: boolean
    total: number
    affordable: number
    cheapest: House[]
    by_place?: Record<string, number>
    places?: string[]
    in_places?: number | null
    note?: string | null
  }
}

// 판정하지 않는 공고와 '공고문 어디를 확인하라' 안내 (#19). backend/app/other_notices.py
export type Fit = '가능' | '확인' | '어려움'
export interface OtherNotice {
  // 공고 기관 (#113, #114). 없으면 LH
  agency?: string
  pan_id: string
  title: string
  region: string
  supply_type: string
  apply_end?: string | null
  detail_url?: string | null
  places: string[]
  guide: { who: string; youth: Fit; student: Fit; couple: Fit; senior: Fit; check: string[] }
}

export interface SearchResult {
  today: string
  notices: OpenNotice[]
  others?: OtherNotice[]
}

export interface HistoryItem {
  version: number
  decision_id?: string | null
  action?: Action | null
  approval: string
  outbox_ids: string[]
  at: string
}

// 예제 재생 (#22). data/manual/scenarios.json
export interface Expect {
  action?: Action
  waiting?: boolean
  searched?: boolean
  outbox?: number
  invalidated?: number
}

export type ScenarioStep =
  | { type: 'run'; event_id: string; profile_id: string; expect?: Expect }
  | { type: 'approval'; value: 'approved' | 'rejected'; expect?: Expect }

export interface Scenario {
  id: string
  name: string
  summary: string
  say: string
  steps: ScenarioStep[]
}

// 자격 질문 (#26). backend/app/ask.py AskAnswer
export interface AskAnswer {
  kind: 'eligibility' | 'notice'
  question: string
  text: string
  citations: Citation[]
  action?: Action | null
  eligible_rank?: number | null
  model?: string | null
}

// 대화형 찾기 (#126). POST /api/chat 의 SSE 한 줄
export interface ChatResult {
  pan_id: string
  title: string
  agency: string
  action: Action
  rank?: number | null
  pages?: number[]
  apply_end?: string | null
  missing_info?: string[]
  reason?: string | null
  // 자격이 아니라 희망 지역·월세 때문에 넘긴 공고 (#186)
  passed?: boolean
  region?: string
  rent?: string | null
  url?: string | null
  // 확인 필요(HOLD)인데 사용자가 답하면 풀리는가. 아니면 공고문을 봐야 한다 (#226)
  can_answer?: boolean
}

// 자격을 판정하지 않는 '직접 확인' 공고 추천 (#227)
export interface ChatOther {
  pan_id: string
  title: string
  agency: string
  region: string
  apply_end?: string | null
  url?: string | null
  // 대체로 누가 신청하는지, 공고문 어디를 볼지
  who?: string
  check?: string[]
}

// 공고 카드의 단추: 신청 준비, 임대료, 판정 이유
export type ChatTopic = 'plan' | 'rent' | 'why'

export interface ChatExtra {
  // 칸이나 버튼으로 보낸 답이면 화면에 있던 항목 (#226)
  form?: string[]
  about?: { pan_id: string; topic: ChatTopic }
}

export type ChatEvent =
  | { type: 'start'; conversation_id: string }
  | { type: 'step'; text: string }
  | { type: 'message'; text: string }
  // 마지막 답의 글 조각 (#146). 검사를 거친 최종 답은 뒤따르는 message로 온다
  | { type: 'delta'; text: string }
  // more: 승인을 물으면서 함께 받을 조건 (#226)
  | { type: 'ask'; question: string; fields?: string[]; examples?: string[]; more?: string[] }
  | {
      type: 'results'
      items: ChatResult[]
      others?: ChatOther[]
      others_total?: number
      // 판정 기준일. 'N월 N일 기준'이라고 하면 오늘이 아니다
      today?: string
    }
  // 화면이 들고 있다가 다음 메시지에 돌려주는 대화 조건. 서버가 바뀌어도 이어진다 (#224)
  | { type: 'memory'; data: Record<string, unknown> }
  | { type: 'done' }
  | { type: 'error'; message: string }
