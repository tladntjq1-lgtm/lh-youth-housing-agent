// 대화로 찾은 공고 카드 (#227). 공고로 바로 가고, 신청 준비·임대료·이유를 카드에서 바로 묻는다.
import { useState } from 'react'
import { dday } from './format'
import type { ChatOther, ChatResult, ChatTopic } from './types'

const FIRST = 4 // 추천 공고를 처음에 보여 주는 수

function Links({ url, children }: { url?: string | null; children?: React.ReactNode }) {
  return (
    <div className="ncard-acts">
      {url && (
        <a className="button-link small-btn" href={url} target="_blank" rel="noopener">
          공고 보기
        </a>
      )}
      {children}
    </div>
  )
}

function ResultCard({
  r,
  today,
  busy,
  onAbout,
  onAsk,
}: {
  r: ChatResult
  today: string
  busy: boolean
  onAbout: (r: ChatResult, topic: ChatTopic) => void
  onAsk: (title: string) => void
}) {
  const tone = r.action === 'ACTION' ? 'action' : r.action === 'HOLD' ? 'hold' : 'silent'
  const badge = r.passed
    ? '넘김'
    : r.action === 'ACTION'
      ? '신청 가능'
      : r.action === 'SILENT'
        ? '대상 아님'
        : r.can_answer
          ? '조건 더 필요'
          : '공고문 확인'
  const button = (topic: ChatTopic, text: string) => (
    <button
      type="button"
      className="secondary small-btn"
      disabled={busy}
      onClick={() => onAbout(r, topic)}
    >
      {text}
    </button>
  )
  return (
    <li className={`ncard ${tone}`}>
      <div className="ncard-head">
        <span className={`badge ${tone}`}>{badge}</span>
        <div>
          <strong className="ncard-title">{r.title}</strong>
          <div className="facts">
            <span>{r.agency}</span>
            {r.region && <span>{r.region}</span>}
            {r.apply_end && <span>{dday(r.apply_end, today)}</span>}
            {r.rank != null && r.action === 'ACTION' && (
              <span className="fact-strong">{r.rank}순위</span>
            )}
            {(r.pages?.length ?? 0) > 0 && <span>근거 공고문 {r.pages?.join('·')}쪽</span>}
          </div>
        </div>
      </div>
      {r.reason && !r.can_answer && <p className="chat-reason">{r.reason}</p>}
      {r.rent && <p className="chat-reason">{r.rent}</p>}
      {(r.missing_info?.length ?? 0) > 0 && (
        <p className="need">
          {r.can_answer ? '더 알려 주세요' : '공고문에서 확인할 것'}: {r.missing_info?.join(', ')}
        </p>
      )}
      <Links url={r.url}>
        {r.action === 'ACTION' && button('plan', '신청 준비')}
        {button('rent', '임대료')}
        {r.action === 'ACTION' && r.rank != null && button('why', `왜 ${r.rank}순위?`)}
        <button
          type="button"
          className="secondary small-btn"
          disabled={busy}
          onClick={() => onAsk(r.title)}
        >
          이 공고에 묻기
        </button>
      </Links>
    </li>
  )
}

export default function ChatResults({
  items,
  others,
  total,
  today,
  busy,
  onAbout,
  onAsk,
}: {
  items: ChatResult[]
  others: ChatOther[]
  total: number
  today: string
  busy: boolean
  onAbout: (r: ChatResult, topic: ChatTopic) => void
  onAsk: (title: string) => void
}) {
  const [all, setAll] = useState(false)
  const groups: [string, ChatResult[]][] = [
    ['신청할 수 있는 공고', items.filter((r) => r.action === 'ACTION')],
    ['조건을 더 알면 판정되는 공고', items.filter((r) => r.action === 'HOLD' && r.can_answer)],
    ['공고문을 직접 볼 공고', items.filter((r) => r.action === 'HOLD' && !r.can_answer)],
  ]
  const no = items.filter((r) => r.action === 'SILENT')
  const cards = (rows: ChatResult[]) => (
    <ul className="ncards">
      {rows.map((r) => (
        <ResultCard key={r.pan_id} {...{ r, today, busy, onAbout, onAsk }} />
      ))}
    </ul>
  )
  if (!items.length && !others.length)
    return <div className="bubble agent">조건에 맞는 공고가 없어요.</div>
  return (
    <div className="chat-results">
      {groups.map(
        ([name, rows]) =>
          rows.length > 0 && (
            <section key={name}>
              <h4>
                {name} {rows.length}건
              </h4>
              {cards(rows)}
            </section>
          ),
      )}
      {others.length > 0 && (
        <section>
          <h4>이런 공고도 있어요 {total}건</h4>
          <p className="muted small">자격은 아직 판정하지 않았어요. 공고문에서 확인해 주세요.</p>
          <ul className="ncards">
            {(all ? others : others.slice(0, FIRST)).map((o) => (
              <li key={o.pan_id} className="ncard other">
                <strong className="ncard-title">{o.title}</strong>
                <div className="facts">
                  <span>{o.agency}</span>
                  <span>{o.region}</span>
                  {o.apply_end && <span>{dday(o.apply_end, today)}</span>}
                </div>
                {o.who && <p className="chat-reason">{o.who}</p>}
                {(o.check?.length ?? 0) > 0 && (
                  <details className="fold">
                    <summary>공고문에서 볼 곳</summary>
                    <ul>
                      {o.check?.map((c) => (
                        <li key={c}>{c}</li>
                      ))}
                    </ul>
                  </details>
                )}
                <Links url={o.url} />
              </li>
            ))}
          </ul>
          {!all && others.length > FIRST && (
            <button type="button" className="secondary small-btn" onClick={() => setAll(true)}>
              {others.length - FIRST}건 더 보기
            </button>
          )}
        </section>
      )}
      {no.length > 0 && (
        <details className="fold">
          <summary>맞지 않는 공고 {no.length}건과 이유</summary>
          {cards(no)}
        </details>
      )}
    </div>
  )
}
