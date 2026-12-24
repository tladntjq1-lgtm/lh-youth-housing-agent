// 대화형 찾기 (#126). 말하면 에이전트가 알아들은 것을 말하고, 진행 단계를 보여 주고,
// 빠진 정보를 되묻고, 답하면 결과를 갈아 끼운다. 대화는 화면에만 있고 저장하지 않는다.
import { useEffect, useRef, useState, useSyncExternalStore } from 'react'
import { mailChat, sendChat } from './api'
import ChatResults from './ChatResults'
import ConditionForm from './ConditionForm'
import { BASE_FIELDS, canShow, type Values } from './conditions'
import MailBox from './MailBox'
import { seoulToday } from './format'
import type { ChatEvent, ChatExtra, ChatOther, ChatResult, ChatTopic } from './types'

type Item =
  | { kind: 'user' | 'agent'; text: string }
  // 흘려받는 중인 답. 다른 이벤트가 오면 지우고, 최종 답(message)으로 바꿔 끼운다
  | { kind: 'typing'; text: string }
  | { kind: 'steps'; steps: string[] }
  | { kind: 'ask'; question: string; fields: string[]; examples: string[]; more: string[] }
  | { kind: 'results'; items: ChatResult[]; others: ChatOther[]; total: number; today: string }
  | { kind: 'error'; text: string }

const EXAMPLES = [
  '99년생이고 서울 살아, 월 250 벌어',
  '05년생 대학생이야, 경기 공고 알려 줘',
  '결혼 2년 차 맞벌이야, 충북 공고 알려 줘',
  '종로구에 월세 60만 원 이하 공고 있어?',
]

// 비서 말의 주소(캘린더 받기 등)를 누를 수 있게 한다 (#148)
function Linked({ text }: { text: string }) {
  return (
    <>
      {text.split(/(https?:\/\/[^\s)]+)/).map((part, i) =>
        /^https?:\/\//.test(part) ? (
          <a key={i} href={part} target="_blank" rel="noopener">
            {part.includes('/api/outbox/')
              ? '캘린더 파일 받기'
              : /lh\.or\.kr|i-sh\.co\.kr|myhome\.go\.kr/.test(part)
                ? '공고 보기'
                : part}
          </a>
        ) : (
          part
        ),
      )}
    </>
  )
}

// 넓은 화면에서는 찾은 공고를 대화 옆에 따로 보여 준다 (#227)
const WIDE = '(min-width: 1080px)'
const watchWide = (cb: () => void) => {
  const m = window.matchMedia(WIDE)
  m.addEventListener('change', cb)
  return () => m.removeEventListener('change', cb)
}

export default function Chat({
  kakaoUrl,
  onForm,
}: {
  kakaoUrl: string | null
  // 입력칸 화면으로 바꾼다. 문장을 주면 '한 줄로 말하기' 칸에 채운다
  onForm: (line?: string) => void
}) {
  const [items, setItems] = useState<Item[]>([])
  const [draft, setDraft] = useState('')
  const [busy, setBusy] = useState(false)
  const conversation = useRef<string | null>(null)
  // 대화 조건. 서버가 새 버전으로 바뀌어 잊어도 돌려줘서 이어 간다 (#224). 화면 메모리에만 둔다
  const memory = useRef<Record<string, unknown> | null>(null)
  // 화면에 쓰는 대화 id (메일 받기). ref는 렌더 중에 읽지 않는다
  const [cid, setCid] = useState<string | null>(null)
  // '새 대화'를 누른 뒤에 도착한 이전 대화의 이벤트는 버린다
  const generation = useRef(0)
  const lastText = useRef('')
  const end = useRef<HTMLDivElement>(null)
  const typed = useRef<HTMLInputElement>(null)
  // 조건 칸에 넣은 값. 다시 열면 그대로 있어 바꿀 것만 바꾼다 (#226)
  const [cond, setCond] = useState<Values>({})
  const [edit, setEdit] = useState(false)
  const wide = useSyncExternalStore(watchWide, () => window.matchMedia(WIDE).matches)

  useEffect(() => {
    // 답이 길어도 처음부터 읽게 방금 보낸 말을 대화 칸 맨 위에 둔다. 페이지는 움직이지 않는다 (#227)
    const log = end.current?.parentElement
    const sent = log?.querySelectorAll('.bubble.user')
    const last = sent?.[sent.length - 1]
    if (log && last)
      log.scrollTop += last.getBoundingClientRect().top - log.getBoundingClientRect().top - 8
  }, [items])

  function apply(e: ChatEvent) {
    if (e.type === 'delta') {
      setItems((list) => {
        const last = list[list.length - 1]
        return last?.kind === 'typing'
          ? [...list.slice(0, -1), { kind: 'typing', text: last.text + e.text }]
          : [...list, { kind: 'typing', text: e.text }]
      })
      return
    }
    // 흘려받던 답은 임시다. 검사 뒤의 최종 답이 message로 오므로 여기서 지운다
    setItems((list) =>
      list.some((x) => x.kind === 'typing') ? list.filter((x) => x.kind !== 'typing') : list,
    )
    if (e.type === 'start') {
      conversation.current = e.conversation_id
      setCid(e.conversation_id)
    } else if (e.type === 'memory') memory.current = e.data
    else if (e.type === 'step')
      setItems((list) => {
        const last = list[list.length - 1]
        return last?.kind === 'steps'
          ? [...list.slice(0, -1), { kind: 'steps', steps: [...last.steps, e.text] }]
          : [...list, { kind: 'steps', steps: [e.text] }]
      })
    else if (e.type === 'message') setItems((l) => [...l, { kind: 'agent', text: e.text }])
    else if (e.type === 'ask')
      setItems((l) => [
        ...l,
        {
          kind: 'ask',
          question: e.question,
          fields: e.fields ?? [],
          examples: e.examples ?? [],
          more: e.more ?? [],
        },
      ])
    else if (e.type === 'results')
      // 결과는 늘 한 벌만 둔다
      setItems((l) => [
        ...l.filter((x) => x.kind !== 'results'),
        {
          kind: 'results',
          items: e.items,
          others: e.others ?? [],
          total: e.others_total ?? e.others?.length ?? 0,
          today: e.today ?? seoulToday(),
        },
      ])
    else if (e.type === 'error') setItems((l) => [...l, { kind: 'error', text: e.message }])
  }

  async function send(text: string, extra: ChatExtra = {}) {
    const message = text.trim()
    if (!message || busy) return
    const mine = generation.current
    lastText.current = message
    setDraft('')
    setEdit(false)
    setBusy(true)
    setItems((l) => [...l, { kind: 'user', text: message }])
    let finished = false
    try {
      await sendChat(
        conversation.current,
        message,
        (e) => {
          if (generation.current !== mine) return
          if (e.type === 'done' || e.type === 'error') finished = true
          apply(e)
        },
        memory.current,
        extra,
      )
      if (!finished && generation.current === mine)
        apply({ type: 'error', message: '답이 중간에 끊겼어요.' })
    } catch (err) {
      if (generation.current === mine) apply({ type: 'error', message: (err as Error).message })
    } finally {
      if (generation.current === mine) setBusy(false)
    }
  }

  function reset() {
    generation.current += 1
    conversation.current = null
    memory.current = null
    setCid(null)
    setItems([])
    setCond({})
    setEdit(false)
    setDraft('')
    setBusy(false)
  }

  const lastAsk = items.map((x) => x.kind).lastIndexOf('ask')
  const found = items.find((x) => x.kind === 'results')

  const about = (r: ChatResult, topic: ChatTopic) => {
    const what = { plan: '신청 준비', rent: '임대료', why: '순위 이유' }[topic]
    void send(`${r.title.slice(0, 200)} ${what} 알려 줘`, { about: { pan_id: r.pan_id, topic } })
  }
  const askAbout = (title: string) => {
    setDraft(`${title.replace(/^\s*\[[^\]]*\]\s*/, '').slice(0, 120)} `)
    typed.current?.focus()
  }
  const results = (r: Item & { kind: 'results' }) => (
    <ChatResults
      items={r.items}
      others={r.others}
      total={r.total}
      today={r.today}
      busy={busy}
      onAbout={about}
      onAsk={askAbout}
    />
  )
  const conditions = (fields: string[], disabled: boolean, button?: string) => (
    <ConditionForm
      fields={fields}
      values={cond}
      onChange={setCond}
      disabled={disabled}
      button={button}
      onSend={(line, shown) => void send(line, { form: shown })}
    />
  )

  return (
    <div className={wide && found ? 'chat-cols' : undefined}>
      <section className="card chat">
        <div className="card-head">
          <h3>말로 찾기</h3>
          <div className="buttons">
            {items.length > 0 && (
              <>
                <button
                  type="button"
                  className="secondary small-btn"
                  aria-expanded={edit}
                  onClick={() => setEdit(!edit)}
                >
                  조건 고치기
                </button>
                <button type="button" className="secondary small-btn" onClick={reset}>
                  새 대화
                </button>
              </>
            )}
            <button type="button" className="secondary small-btn" onClick={() => onForm()}>
              칸에 직접 넣기
            </button>
          </div>
        </div>

        {edit && conditions(BASE_FIELDS, busy, '이 조건으로 다시 찾기')}

        <div className={items.length ? 'chat-log' : 'chat-log first'} aria-live="polite">
          <div className="bubble agent">
            아는 것만 골라 한 번에 보내 주세요. 전국의 열린 공고에서 맞는 공고를 바로 찾아 드려요.
          </div>
          {items.length === 0 && conditions(BASE_FIELDS, busy, '맞는 공고 찾기')}
          {items.length === 0 && (
            <div className="chat-examples">
              <span className="muted small">말로 해도 돼요</span>
              {EXAMPLES.map((x) => (
                <button
                  key={x}
                  type="button"
                  className="secondary small-btn"
                  onClick={() => void send(x)}
                >
                  {x}
                </button>
              ))}
            </div>
          )}
          {items.map((it, i) => {
            if (it.kind === 'user' || it.kind === 'agent') {
              // 승인해 캘린더 파일을 만들었으면 바로 아래에서 메일로 받는다 (#150)
              const calendar = it.kind === 'agent' && it.text.includes('/api/outbox/')
              return (
                <div key={i}>
                  <div className={`bubble ${it.kind}`}>
                    {it.kind === 'agent' ? <Linked text={it.text} /> : it.text}
                  </div>
                  {calendar && cid && <MailBox send={(to) => mailChat(cid, to)} />}
                </div>
              )
            }
            if (it.kind === 'typing')
              return (
                <div key={i} className="bubble agent typing">
                  {it.text.replace(/\*\*/g, '')}
                </div>
              )
            if (it.kind === 'steps')
              return (
                <ul key={i} className="chat-steps">
                  {it.steps.map((s, k) => (
                    <li key={k}>✓ {s}</li>
                  ))}
                </ul>
              )
            if (it.kind === 'ask')
              return (
                <div key={i} className="chat-ask">
                  <div className="bubble agent">{it.question}</div>
                  {canShow(it.fields) && i === lastAsk && conditions(it.fields, busy)}
                  <div className="chat-examples" hidden={canShow(it.fields)}>
                    {it.examples.map((x) => (
                      <button
                        key={x}
                        type="button"
                        className="secondary small-btn"
                        // 이미 답한 질문의 버튼은 누를 수 없다 (#150 B4)
                        disabled={busy || i !== lastAsk}
                        onClick={() => void send(x, { form: [] })}
                      >
                        {x}
                      </button>
                    ))}
                  </div>
                  {it.more.length > 0 && i === lastAsk && (
                    <>
                      <div className="muted small">조건을 더 알려 주면 더 정확히 찾아요</div>
                      {conditions(it.more, busy)}
                    </>
                  )}
                </div>
              )
            if (it.kind === 'results') return wide ? null : <div key={i}>{results(it)}</div>
            return (
              <div key={i} className="chat-error">
                <p className="error-text">{it.text}</p>
                <button
                  type="button"
                  className="secondary"
                  onClick={() => onForm(lastText.current)}
                >
                  한 줄로 찾기로 돌아가기
                </button>
              </div>
            )
          })}
          {busy && items[items.length - 1]?.kind !== 'typing' && (
            <div className="chat-wait muted small">
              비서가 답을 준비하고 있어요
              <span className="dots" aria-hidden="true">
                <i />
                <i />
                <i />
              </span>
            </div>
          )}
          <div ref={end} />
        </div>

        <form
          className="chat-form"
          onSubmit={(e) => {
            e.preventDefault()
            void send(draft)
          }}
        >
          <input
            ref={typed}
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            maxLength={300}
            placeholder="예: 99년생이고 서울 살아, 월 250 벌어"
            aria-label="메시지"
            autoComplete="off"
          />
          <button type="submit" disabled={busy || !draft.trim()}>
            보내기
          </button>
        </form>
        <p className="muted small chat-foot">
          대화는 저장하지 않아요. 새로고침하면 사라져요.
          {kakaoUrl && (
            <a href={kakaoUrl} target="_blank" rel="noopener">
              카카오톡 채널에서 물어보기 ↗
            </a>
          )}
        </p>
      </section>
      {wide && found && (
        <aside className="card chat-side" aria-label="찾은 공고">
          {results(found)}
        </aside>
      )}
    </div>
  )
}
