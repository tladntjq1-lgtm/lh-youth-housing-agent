// 판정 결과: 신청 가능 / 확인 필요 / 직접 확인 / 넘긴 공고. 넘긴 공고도 이유와 함께 보여 준다 (fix-later 4).
import { useState } from 'react'
import { mailSearch } from '../api'
import { seoulToday } from '../format'
import { kakaoLine } from '../profileMapper'
import NoticeCard from './NoticeCard'
import OtherNoticeCard from './OtherNoticeCard'
import Section from './Section'
import type { NoticeSearchState } from './useNoticeSearch'

export default function SearchResults({
  s,
  kakaoUrl,
}: {
  s: NoticeSearchState
  kakaoUrl: string | null
}) {
  const { form, result, error, asked } = s
  const [copied, setCopied] = useState<string | null>(null)

  const notices = result?.notices ?? []
  const others = result?.others ?? []
  const yes = notices.filter((n) => n.shown && n.action === 'ACTION')
  const check = notices.filter((n) => n.shown && n.action !== 'ACTION')
  // 매입임대는 한 곳만 신청해야 한다. 서버의 cautions.ONE_ONLY와 같은 이름 (#205)
  const onlyOne = yes.filter((n) => n.decision.cautions?.some((c) => c.name === '한 곳만 신청'))
  const skipped = notices.filter((n) => !n.shown)
  const day = result?.today ?? s.today

  // 카톡으로 이어서 물어보기 (#48): 지금 조건을 한 줄로 복사하고 우리 채널 채팅방을 연다.
  // 챗봇은 사용자가 먼저 말을 걸어야 답할 수 있어서, 결과를 보내는 대신 같은 조건을 붙여 넣게 한다.
  async function continueOnKakao() {
    const text = kakaoLine(form, day, seoulToday())
    try {
      await navigator.clipboard.writeText(text)
      setCopied(text)
    } catch {
      setCopied(text) // 복사가 막힌 브라우저는 화면의 문장을 직접 복사한다
    }
    if (kakaoUrl) window.open(kakaoUrl, '_blank', 'noopener')
  }

  return (
    <>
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
                  mail={(to) => mailSearch(s.used(), n.pan_id, to, day)}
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
                <OtherNoticeCard key={o.pan_id} o={o} today={day} profile={asked} />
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
    </>
  )
}
