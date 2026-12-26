// 판정하지 않는 공고 카드: 대상과 공고문에서 볼 곳만 알려 준다.
import { dday } from '../format'
import { SHORT } from '../places'
import type { Fit, OtherNotice, UserProfile } from '../types'
import Fold from './Fold'

const FIT_TONE: Record<Fit, string> = { 가능: 'pass', 확인: 'unknown', 어려움: 'fail' }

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

export default function OtherNoticeCard({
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
