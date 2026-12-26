"""대화 상태와 한도 값. 상태를 바꾸는 코드는 turn, approval, answers에 있다."""

from __future__ import annotations

import datetime as dt
import threading
from dataclasses import dataclass, field

TTL_SEC = 30 * 60
MAX_SEARCHES = 2  # 메시지 하나에서 공고문 원문 검색 횟수
MAX_PASSAGE_CHARS = 4500  # 검색 한 번에 모델로 넘기는 글자 수
MAX_TURNS_KEPT = 6  # 모델에 다시 넘기는 지난 대화 (사용자·비서 한 쌍이 1)
ACTIONS = ("ACTION", "HOLD", "SILENT")
KO_ACTION = {"ACTION": "신청할 수 있음", "HOLD": "확인 필요", "SILENT": "해당 없음"}


@dataclass
class Conversation:
    id: str
    guest: str | None
    profile: dict = field(default_factory=lambda: {"parents": {}})
    said: dict[str, str] = field(default_factory=dict)  # 알아들은 조건 (사람이 읽는 말)
    today: dt.date | None = None  # '기준 12/15'처럼 말했을 때만
    history: list[tuple[str, str]] = field(default_factory=list)
    user_texts: list[str] = field(default_factory=list)
    results: list[dict] = field(default_factory=list)
    pending: list[str] = field(default_factory=list)  # 지난번에 되물은 항목
    last_check: dict | None = None  # 마지막 답의 검증 기록 (모델 제안, 최종, 바꾼 이유)
    touched: float = 0.0
    decisions: dict = field(
        default_factory=dict
    )  # pan_id → (Decision, 제목). 마지막 판정
    draft: dict | None = None  # 승인을 기다리는 캘린더 초안 {pan_id, title, status}
    prepared: list[str] = field(
        default_factory=list
    )  # 준비를 챙긴 공고 (같은 공고를 또 챙기지 않게)
    # '주변 공고' (#184): 사는 시·도로 찾고, 볼 만한 공고가 없으면 이웃 시·도까지 넓힌다
    near: bool = False  # 사는 곳 주변을 찾는 중. 사는 곳을 고쳐 말하면 지역도 따라 바뀐다
    near_place: str | None = None
    region_said: str | None = None
    wide: bool = False  # '지역을 넓혀서', '전국' (#224)
    asked: list[str] = field(default_factory=list)  # 이미 물은 항목. 두 번 묻지 않는다 (#226)
    listed: list[dict] = field(default_factory=list)  # 판정하지 않는 '직접 확인' 공고
    widened: list[str] = field(default_factory=list)
    widened_text: str = ""
    listed_same: bool = False  # 추천이 앞의 답과 같은가
    lows: dict = field(default_factory=dict)  # 공고마다 월세가 가장 낮은 집 (#227)
    told: str = ""  # 마지막에 말한 '무엇을 알려 주면 더 판정해요'
    lock: threading.Lock = field(default_factory=threading.Lock)  # 한 번에 한 메시지 (#240)
    only_one: str = ""  # '한 곳만 골라 신청하세요' 안내 (#205). 같은 글을 되풀이하지 않게 둔다
