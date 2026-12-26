// 기준 하나의 결과: 내 값, 공고 기준, 공고문 쪽
import type { Criterion } from '../types'
import { MARK } from './labels'

export default function CriterionRow({ c }: { c: Criterion }) {
  return (
    <li className="crit">
      <span className={`chip ${c.result}`}>
        {MARK[c.result]} {c.criterion}
      </span>
      <span>
        {c.user_value} <span className="muted">· 기준 {c.rule}</span>
        {c.citation && <span className="pg">{c.citation.page}쪽</span>}
      </span>
    </li>
  )
}
