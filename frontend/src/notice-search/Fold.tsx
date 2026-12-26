// 접었다 펴는 칸
import type { ReactNode } from 'react'

export default function Fold({
  title,
  badge,
  open = false,
  children,
  className = '',
}: {
  title: ReactNode
  badge?: ReactNode
  open?: boolean
  children: ReactNode
  className?: string
}) {
  return (
    <details className={`fold ${className}`} open={open}>
      <summary>
        <span className="fold-title">{title}</span>
        {badge != null && <span className="fold-badge">{badge}</span>}
      </summary>
      <div className="fold-body">{children}</div>
    </details>
  )
}
