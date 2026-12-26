// 조건 검색의 상태와 동작: 입력칸 값, 한 줄 읽기, 판정 요청, 오류.
import { useRef, useState } from 'react'
import { parseConditions, searchNotices } from '../api'
import { seoulToday } from '../format'
import { sidoOf } from '../places'
import { EMPTY, fromProfile, toProfile, type Form } from '../profileMapper'
import type { SearchResult, UserProfile } from '../types'

export default function useNoticeSearch() {
  const [form, setForm] = useState<Form>(EMPTY)
  // 결과를 낸 조건 (메일로 받을 때 서버가 같은 조건으로 다시 판정한다)
  const searched = useRef<ReturnType<typeof toProfile> | null>(null)
  const [asked, setAsked] = useState<Omit<UserProfile, 'user_id'> | null>(null)
  const [line, setLine] = useState('')
  const [heard, setHeard] = useState<{ said: string[]; missing: string[] } | null>(null)
  const [today, setToday] = useState(seoulToday())
  const [result, setResult] = useState<SearchResult | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  function set<K extends keyof Form>(key: K, value: Form[K]) {
    setForm((f) => ({ ...f, [key]: value }))
  }

  function toggle(key: 'wanted' | 'places', v: string) {
    setForm((f) => {
      const list = f[key].includes(v) ? f[key].filter((x) => x !== v) : [...f[key], v]
      const next = { ...f, [key]: list }
      // 구·시를 고르면 그 시·도도 희망 지역에 넣는다
      const sido = key === 'places' ? sidoOf(v) : undefined
      if (sido && list.includes(v) && !next.wanted.includes(sido))
        next.wanted = [...next.wanted, sido]
      // 시·도를 빼면 그 안의 구·시도 뺀다
      if (key === 'wanted' && !list.includes(v))
        next.places = f.places.filter((p) => sidoOf(p) !== v)
      return next
    })
  }

  async function search(f: Form = form, day: string = today) {
    setBusy(true)
    setError(null)
    try {
      searched.current = toProfile(f)
      setAsked(searched.current)
      setResult(await searchNotices(searched.current, day))
      // 넓은 입력 화면에서 처음 찾으면 아래쪽에 있을 수 있어 결과 위로 올린다
      if (!result) window.scrollTo({ top: 0 })
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  // 한 줄로 말하기: 서버가 읽은 조건으로 입력칸을 채우고 바로 찾는다
  async function understand(text: string = line) {
    if (!text.trim()) return
    setBusy(true)
    setError(null)
    try {
      const parsed = await parseConditions(text)
      setHeard({ said: parsed.said, missing: parsed.missing })
      if (parsed.said.length === 0) {
        setBusy(false)
        return
      }
      const f = fromProfile(parsed.profile)
      setForm(f)
      setToday(parsed.today)
      await search(f, parsed.today)
    } catch (e) {
      setError((e as Error).message)
      setBusy(false)
    }
  }

  function loadExample(p: UserProfile) {
    const f = fromProfile(p)
    setForm(f)
    setHeard(null)
    void search(f)
  }

  return {
    form,
    setForm,
    set,
    toggle,
    line,
    setLine,
    heard,
    today,
    setToday,
    result,
    busy,
    error,
    asked,
    // 결과를 낸 조건. 아직 찾지 않았으면 지금 칸의 값
    used: () => searched.current ?? toProfile(form),
    search,
    understand,
    loadExample,
  }
}

export type NoticeSearchState = ReturnType<typeof useNoticeSearch>
