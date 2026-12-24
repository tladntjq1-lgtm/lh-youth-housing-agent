"""공통 약속(docs/contracts.md)의 파이썬 모델. 두 사람 모두 여기서 가져다 쓴다.

문서와 이 파일은 같은 PR에서 함께 바꾼다.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from .places import canon_sido

Action = Literal["ACTION", "SILENT", "HOLD"]
Result = Literal["pass", "fail", "unknown"]
Approval = Literal["none", "pending", "approved", "rejected", "invalidated"]


class Attachment(BaseModel):
    file_id: str
    name: str
    kind: Literal["notice_pdf", "correction_pdf", "house_list", "other"]
    url: str


class NoticeEvent(BaseModel):
    """1절. 새 공고나 정정이 들어왔을 때 그래프 입력."""

    event_id: str
    event_type: Literal["new", "correction", "duplicate"]
    pan_id: str
    title: str
    agency: str = "LH"
    region_code: str | None = None
    region: str
    upp_type_code: str | None = None
    type_code: str | None = None
    supply_type: str
    target_group: str | None = None
    status: str | None = None
    published_at: str
    apply_start: str | None = None
    apply_end: str | None = None
    version: int = 1
    previous_version: int | None = None
    content_hash: str
    detail_url: str | None = None
    attachments: list[Attachment] = Field(default_factory=list)
    received_at: str | None = None

    @model_validator(mode="after")
    def _agency_from_pan_id(self) -> NoticeEvent:
        """LH가 아닌 공고 번호는 'SH-...', 'GH-...'로 시작한다 (#113). 기관 칸이 없으면 번호로 정한다."""
        prefix = self.pan_id.split("-", 1)[0]
        if self.agency == "LH" and prefix in ("SH", "GH"):
            self.agency = prefix
        return self


class ParentsInfo(BaseModel):
    """2순위 판정용 부모 정보. household_size는 본인을 뺀 부모 쪽 가구원 수다."""

    included: bool = False
    household_size: int | None = None
    monthly_income: int | None = None
    total_assets: int | None = None
    car_value: int | None = None
    is_homeless: bool | None = None


class UserProfile(BaseModel):
    """3절. 예제 프로필은 가짜 데이터만 쓴다."""

    user_id: str
    birth_date: str | None = None
    birth_until: str | None = Field(
        default=None,
        description="생일을 정확히 모를 때('00년생', '만 27세') 가능한 가장 늦은 출생일. 이때 birth_date는 가장 이른 출생일",
    )
    is_married: bool | None = None
    marriage_date: str | None = Field(
        default=None,
        description="혼인신고일 (#166). 정확히 모르면 가능한 가장 이른 날이고 marriage_date_until이 가장 늦은 날",
    )
    marriage_date_until: str | None = None
    marriage_planned: bool = Field(
        default=False, description="예비신혼부부 (입주 전까지 혼인신고 예정)"
    )
    is_dual_income: bool | None = Field(
        default=None, description="맞벌이. 부부 모두 소득이 있으면 소득 기준이 올라간다"
    )
    children_count: int | None = Field(default=None, description="미성년 자녀 수")
    youngest_child_birth: str | None = Field(
        default=None, description="막내 자녀 출생일. 범위는 혼인신고일과 같은 방식"
    )
    youngest_child_birth_until: str | None = None
    pregnant: bool = False
    housing_benefit: bool | None = Field(
        default=None, description="주거급여를 받는지 (행복주택 주거급여수급자 계층)"
    )
    is_homeless: bool | None = None
    household_size: int = 1
    monthly_income: int | None = None
    total_assets: int | None = None
    car_value: int | None = None
    welfare_status: Literal[
        "none", "basic_livelihood", "near_poverty", "single_parent"
    ] = "none"
    student_status: Literal["none", "university", "job_seeker"] | None = Field(
        default=None,
        description="none은 학생도 취업준비생도 아니라고 답한 것. 말하지 않았으면 None (#186)",
    )
    gender: Literal["male", "female"] | None = Field(
        default=None,
        description="성별. 공급주택목록의 남성전용·여성전용 집을 가른다. 모르면 None",
    )
    parents: ParentsInfo = Field(default_factory=ParentsInfo)
    current_region: str | None = None
    current_place: str | None = Field(
        default=None, description="사는 구·시 (행복주택 순위는 사는 곳으로 정한다)"
    )
    wanted_regions: list[str] = Field(default_factory=list)
    wanted_places: list[str] = Field(
        default_factory=list,
        description="희망 구·시 (예: 구로구, 수원시). 구·시를 고른 시·도는 그 구·시의 집만 본다 (#19)",
    )
    max_monthly_rent: int | None = None
    max_deposit: int | None = None
    subscription_count: int | None = Field(
        default=None,
        description="청약통장 납입 횟수. 없으면 0, 있는데 횟수를 모르면 1, 말하지 않았으면 None",
    )
    applied_pan_ids: list[str] = Field(default_factory=list)

    @field_validator("wanted_regions")
    @classmethod
    def _wanted_now(cls, v: list[str]) -> list[str]:
        """옛 이름(광주광역시, 전라남도)으로 저장한 조건도 지금 이름으로 읽는다 (#166)."""
        return list(dict.fromkeys(canon_sido(x) for x in v))

    @field_validator("current_region")
    @classmethod
    def _home_now(cls, v: str | None) -> str | None:
        return canon_sido(v) if v else v


class Citation(BaseModel):
    pan_id: str
    version: int
    page: int
    quote: str
    chunk_id: str | None = None


class Criterion(BaseModel):
    criterion: Literal[
        "나이",
        "혼인",
        "무주택",
        "대상",
        "소득",
        "자산",
        "자동차",
        "지역",
        "신청이력",
        "사는 곳",
        "성별",
    ]
    result: Result
    user_value: str
    rule: str
    citation: Citation | None = None


class RankCheck(BaseModel):
    """순위 하나의 결과 (#19). 화면이 '왜 이 순위인지, 다른 순위는 왜 안 되는지'를 보여 준다."""

    rank: int = Field(description="순위. 행복주택은 사는 곳 순위(모르면 0)")
    group: str | None = Field(default=None, description="행복주택 계층 (예: 청년 계층)")
    result: Result
    title: str = Field(description="예: '2순위 본인+부모 3인 가구 합산'")
    page: int | None = Field(default=None, description="이 순위 기준이 있는 공고문 쪽")
    criteria: list[Criterion] = Field(default_factory=list)
    note: str | None = Field(default=None, description="더 알려 주면 볼 수 있는 것 등")


class DocumentItem(BaseModel):
    name: str
    citation: Citation | None = None


class ScheduleItem(BaseModel):
    name: str
    start: str | None = None
    end: str | None = None
    citation: Citation | None = None


class Caution(BaseModel):
    """공고문 첫머리의 신청 유의 사항. 어기면 무효가 되는 것 (#205)."""

    name: str
    text: str
    citation: Citation | None = None


class ProposedAction(BaseModel):
    type: Literal["calendar_ics"] = "calendar_ics"
    status: Literal["pending_approval", "approved", "rejected", "invalidated"] = (
        "pending_approval"
    )


class ExplanationCheck(BaseModel):
    """모델이 쓴 설명(제안)과 서버가 확정한 설명(최종), 바꾼 이유 (#91).

    판정(action·순위·항목)은 코드가 정하고 모델은 설명 문장만 쓴다. 서버는 그 문장을 검사해
    판정에 없는 숫자가 있거나 판정과 다른 행동을 말하면 버리고 코드가 쓴 기본 문장을 쓴다.
    overrides가 비어 있으면 모델 문장을 그대로 쓴 것이다.
    """

    proposal: str | None = Field(
        default=None, description="모델이 쓴 문장. 모델을 안 불렀으면 None"
    )
    final: str = Field(description="사용자에게 보인 문장")
    overrides: list[str] = Field(
        default_factory=list,
        description="바꾼 이유 코드: NO_MODEL, MODEL_ERROR, EMPTY_PROPOSAL, "
        "WRONG_ACTION:<말한 행동>, UNKNOWN_NUMBERS:<숫자들>",
    )
    model: str | None = None


class Decision(BaseModel):
    """4절. 화면, 평가, 모의 발송함이 모두 이 형식을 읽는다."""

    decision_id: str
    event_id: str
    pan_id: str
    version: int
    user_id: str
    action: Action
    reason: str
    eligible_rank: int | None = None
    eligibility: list[Criterion] = Field(default_factory=list)
    documents: list[DocumentItem] = Field(default_factory=list)
    schedule: list[ScheduleItem] = Field(default_factory=list)
    cautions: list[Caution] = Field(
        default_factory=list, description="중복 신청 금지 같은 유의 사항 (#205)"
    )
    missing_info: list[str] = Field(default_factory=list)
    proposed_action: ProposedAction | None = None
    decided_at: str
    model: str | None = None
    trace_id: str | None = None
    rank_checks: list[RankCheck] = Field(
        default_factory=list, description="1·2·3순위마다 결과와 이유 (#19)"
    )
    changed_pages: list[int] = Field(
        default_factory=list, description="정정으로 글이 바뀐 공고문 쪽 (#17)"
    )
    explanation_check: ExplanationCheck | None = Field(
        default=None, description="설명 검증 기록 (#91)"
    )


class OutboxItem(BaseModel):
    """6절. 실제로 보내지 않고 파일로 쌓는다."""

    id: str
    event_id: str
    decision_id: str
    user_id: str
    type: Literal["calendar_ics", "checklist_md"] = "calendar_ics"
    created_at: str
    payload_path: str


class RetrievedChunk(BaseModel):
    """2절 청크 메타데이터 + 본문과 점수."""

    chunk_id: str
    pan_id: str
    version: int
    page: int
    section: str
    region: str | None = None
    supply_type: str | None = None
    target_group: str | None = None
    is_table: bool = False
    source: str = "manual"
    text: str
    score: float = 0.0


class HistoryItem(BaseModel):
    version: int
    decision_id: str | None = None
    action: Action | None = None
    approval: Approval = "none"
    outbox_ids: list[str] = Field(default_factory=list)
    at: str
