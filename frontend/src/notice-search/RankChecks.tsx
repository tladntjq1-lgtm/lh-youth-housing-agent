// 순위(또는 행복주택 계층)마다 결과와 이유. 고른 것을 표시하고, 다른 것은 왜 안 되는지 보여 준다.
import type { RankCheck } from '../types'
import CriterionRow from './CriterionRow'
import { MARK } from './labels'

export default function RankChecks({
  checks,
  chosen,
}: {
  checks: RankCheck[]
  chosen?: number | null
}) {
  const happy = checks.some((c) => c.group)
  // SH 특화형은 순위도 계층도 없이 조건을 모두 본다 (#239)
  const flat = checks.some((c) => c.title.startsWith('자격요건'))
  const family = checks.some((c) => c.title.includes('신생아'))
  const picked = (c: RankCheck) =>
    happy ? c.result === 'pass' && checks.find((x) => x.result === 'pass') === c : c.rank === chosen
  return (
    <>
      <p className="muted small">
        {flat
          ? '순위 없이 아래 조건을 모두 봐요. 소득·자산·자동차는 세대 전체 기준이에요.'
          : family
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
