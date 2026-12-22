// 왼쪽 메뉴 아래 로그인 (#150). 이메일로 인증번호를 받아 넣는다. 카카오 로그인은 나중에.
import { useEffect, useState } from 'react'
import { loadMe, logout, startLogin, useUser, verifyLogin } from './auth'

const PERSON = 'M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8Zm-7 8a7 7 0 0 1 14 0'

// 메뉴가 접혀 있으면 사람 아이콘만 보인다. 누르면 메뉴를 펼치고 로그인 칸을 연다 (#156).
export default function Login({
  folded = false,
  onUnfold,
}: {
  folded?: boolean
  onUnfold?: () => void
}) {
  const { user } = useUser()
  const [open, setOpen] = useState(false)
  const [email, setEmail] = useState('')
  const [code, setCode] = useState('')
  const [sent, setSent] = useState<{ to: string; code?: string } | null>(null)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)

  useEffect(() => {
    void loadMe()
  }, [])

  if (folded)
    return (
      <div className="login login-folded">
        <button
          type="button"
          className="side-icon"
          title={user ? user.email : '로그인'}
          aria-label={user ? '로그인 정보 보기' : '로그인'}
          onClick={() => {
            if (!user) setOpen(true)
            onUnfold?.()
          }}
        >
          <svg className="icon" viewBox="0 0 24 24" aria-hidden="true">
            <path d={PERSON} />
          </svg>
        </button>
      </div>
    )

  if (user)
    return (
      <div className="login">
        <p className="small">
          <b>{user.email}</b>
          <br />
          로그인했어요. 메일을 주소 없이 받을 수 있어요.
        </p>
        <button type="button" className="secondary small-btn" onClick={() => void logout()}>
          로그아웃
        </button>
      </div>
    )

  if (!open)
    return (
      <div className="login">
        <button type="button" className="secondary small-btn" onClick={() => setOpen(true)}>
          로그인
        </button>
      </div>
    )

  async function run(f: () => Promise<void>) {
    setBusy(true)
    setErr(null)
    try {
      await f()
    } catch (e) {
      setErr((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="login">
      {!sent ? (
        <form
          onSubmit={(e) => {
            e.preventDefault()
            void run(async () => setSent(await startLogin(email.trim())))
          }}
        >
          <label className="small">
            메일로 인증번호를 받아 로그인해요
            <input
              type="email"
              required
              placeholder="메일 주소"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              autoComplete="email"
            />
          </label>
          <button type="submit" className="small-btn" disabled={busy}>
            {busy ? '보내는 중…' : '인증번호 받기'}
          </button>
        </form>
      ) : (
        <form
          onSubmit={(e) => {
            e.preventDefault()
            void run(() => verifyLogin(email.trim(), code))
          }}
        >
          <p className="small">
            {sent.to}로 보낸 6자리 인증번호를 넣어 주세요.
            {sent.code && (
              <>
                <br />
                <span className="badge hold">시연용</span> 인증번호 {sent.code}
              </>
            )}
          </p>
          <input
            inputMode="numeric"
            pattern="\d{6}"
            maxLength={6}
            required
            placeholder="인증번호 6자리"
            aria-label="인증번호"
            value={code}
            onChange={(e) => setCode(e.target.value)}
            autoComplete="one-time-code"
          />
          <button type="submit" className="small-btn" disabled={busy}>
            {busy ? '확인 중…' : '로그인'}
          </button>
        </form>
      )}
      {err && <p className="small error-text">{err}</p>}
      <p className="muted small">카카오 로그인은 곧 붙여요. 조건은 저장하지 않아요.</p>
      <button
        type="button"
        className="link-btn small"
        onClick={() => {
          setOpen(false)
          setSent(null)
          setCode('')
          setErr(null)
        }}
      >
        닫기
      </button>
    </div>
  )
}
