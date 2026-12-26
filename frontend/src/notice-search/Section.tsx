// 결과 묶음 하나 (신청 가능, 확인 필요, 직접 확인, 넘김)
import type { ReactNode } from 'react'

export default function Section({
  title,
  note,
  count: n,
  tone,
  open,
  children,
}: {
  title: string
  note: string
  count: number
  tone: string
  open: boolean
  children: ReactNode
}) {
  return (
    <details className={`section card ${tone}`} open={open}>
      <summary>
        <h3>{title}</h3>
        <span className={`count ${tone}`}>{n}건</span>
      </summary>
      <p className="muted small">{note}</p>
      {n > 0 ? children : <p className="muted small">없음</p>}
    </details>
  )
}
