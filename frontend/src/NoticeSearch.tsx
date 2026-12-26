// 내 조건으로 찾기 (#19). 조건을 한 줄로 말하거나 입력칸에 넣으면 열린 공고를 모두 판정해
// 신청 가능 / 확인 필요 / 넘긴 공고 / 직접 확인할 공고(판정하지 않는 유형)로 나눠 보여 준다.
// 넘긴 공고도 이유와 함께 보여 줘서, 틀린 판정을 사용자가 알아챌 수 있게 한다 (fix-later 4).
// 입력칸, 결과, 카드, 검색 상태는 notice-search/에 나눠 두었다 (#238).
import { useEffect, useState } from 'react'
import { getConfig } from './api'
import Chat from './Chat'
import SearchForm from './notice-search/SearchForm'
import SearchResults from './notice-search/SearchResults'
import useNoticeSearch from './notice-search/useNoticeSearch'
import type { Example, UserProfile } from './types'

export default function NoticeSearch({
  profiles,
  hidden: off = false,
}: {
  profiles: Example<UserProfile>[]
  hidden?: boolean
}) {
  const s = useNoticeSearch()
  const [kakaoUrl, setKakaoUrl] = useState<string | null>(null)
  // 처음에는 대화(#126), '칸에 직접 넣기'나 대화가 안 될 때는 입력칸 화면
  const [mode, setMode] = useState<'chat' | 'form'>('chat')

  useEffect(() => {
    getConfig()
      .then((c) => setKakaoUrl(c.kakao_channel_url))
      .catch(() => setKakaoUrl(null))
  }, [])

  const formClass = s.result || s.error ? 'search' : 'search before'

  return (
    <main hidden={off} className={mode === 'chat' ? 'chat-main' : formClass}>
      {/* 입력칸 화면에 다녀와도 대화가 남도록 숨기기만 한다 */}
      <div className="chat-wrap" hidden={mode !== 'chat'}>
        <Chat
          kakaoUrl={kakaoUrl}
          onForm={(text) => {
            if (text) s.setLine(text)
            setMode('form')
          }}
        />
      </div>
      <aside hidden={mode !== 'form'}>
        <button type="button" className="secondary" onClick={() => setMode('chat')}>
          ← 대화로 찾기
        </button>
        <SearchForm s={s} profiles={profiles} />
      </aside>
      <div className="result" hidden={mode !== 'form'}>
        <SearchResults s={s} kakaoUrl={kakaoUrl} />
      </div>
    </main>
  )
}
