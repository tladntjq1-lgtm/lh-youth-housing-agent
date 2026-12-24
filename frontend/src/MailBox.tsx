// 메일로 바로 받기 (#150). 대화 비서와 '내 조건으로 찾기'가 함께 쓴다.
// 로그인했으면 내 메일로 한 번에, 아니면 주소를 넣는다. 주소는 서버가 저장하지 않는다.
import { useState } from 'react'
import type { MailResult } from './api'
import { useUser } from './auth'

export default function MailBox({
  send,
  note = '캘린더 파일(.ics)과 판정 보고서를 첨부해 보내요. 주소는 저장하지 않아요.',
}: {
  send: (to: string) => Promise<MailResult>
  note?: string
}) {
  const { user } = useUser()
  const [to, setTo] = useState('')
  const [other, setOther] = useState(false)
  const [busy, setBusy] = useState(false)
  const [done, setDone] = useState<{ ok: boolean; text: string; r?: MailResult } | null>(null)

  function go(address: string) {
    setBusy(true)
    setDone(null)
    send(address)
      .then((r) =>
        setDone({
          ok: true,
          r,
          text: r.mock
            ? '시연용 모의 발송이에요. 실제 메일은 보내지 않았어요.'
            : `${r.to}로 캘린더 파일과 판정 보고서를 보냈어요.`,
        }),
      )
      .catch((e: Error) => setDone({ ok: false, text: e.message }))
      .finally(() => setBusy(false))
  }

  const useMine = user && !other
  return (
    <div className="mailbox">
      {useMine ? (
        <div className="mail-row">
          <button type="button" disabled={busy} onClick={() => go('')}>
            {busy ? '보내는 중…' : `내 메일(${user.email})로 받기`}
          </button>
          <button type="button" className="secondary small-btn" onClick={() => setOther(true)}>
            다른 주소로
          </button>
        </div>
      ) : (
        <form
          className="mail-row"
          onSubmit={(e) => {
            e.preventDefault()
            go(to.trim())
          }}
        >
          <input
            type="email"
            required
            placeholder="받을 메일 주소"
            aria-label="받을 메일 주소"
            value={to}
            onChange={(e) => setTo(e.target.value)}
            autoComplete="email"
          />
          <button type="submit" className="secondary" disabled={busy}>
            {busy ? '보내는 중…' : '메일로 받기'}
          </button>
        </form>
      )}
      <p className={done && !done.ok ? 'small error-text' : 'muted small'}>
        {done ? done.text : note}
      </p>
      {done?.r?.mock && done.r.preview && (
        <div className="mail-preview">
          <p>
            <span className="badge hold">시연용 모의 발송</span> <strong>보낼 메일 미리보기</strong>
          </p>
          <dl>
            <dt>받는 사람</dt>
            <dd>{done.r.preview.to}</dd>
            <dt>제목</dt>
            <dd>{done.r.preview.subject}</dd>
            <dt>첨부</dt>
            <dd>{done.r.preview.attachments.join(', ')}</dd>
          </dl>
        </div>
      )}
    </div>
  )
}
