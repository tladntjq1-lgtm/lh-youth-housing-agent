// 판정한 공고 카드. 판정 값은 서버가 준 그대로 보여 준다.
import type { mailSearch } from '../api'
import { dday } from '../format'
import MailBox from '../MailBox'
import { SHORT } from '../places'
import type { OpenNotice, RankCheck } from '../types'
import CriterionRow from './CriterionRow'
import Fold from './Fold'
import { BADGE } from './labels'
import RankChecks from './RankChecks'

function wonText(n: number) {
  return `${n.toLocaleString('ko-KR')}원`
}

function checksTitle(checks: RankCheck[]) {
  if (checks.some((c) => c.title.startsWith('자격요건'))) return '자격 확인'
  return checks.some((c) => c.group) ? '계층별 확인' : '순위별 확인'
}

function rankLabel(n: OpenNotice): string | null {
  const d = n.decision
  const group = d.rank_checks?.find((c) => c.group && c.result === 'pass')?.group
  if (group)
    return d.eligible_rank ? `${group} ${d.eligible_rank}순위` : `${group} · 순위는 사는 곳 따라`
  return d.eligible_rank ? `${d.eligible_rank}순위` : null
}

export default function NoticeCard({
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
          <Fold title={checksTitle(d.rank_checks ?? [])}>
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
