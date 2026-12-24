// 첫 화면 지도. 서울 25개 구와 경기 31개 시·군 위에 열린 공고를 표시하고, 다른 시·도는 이름으로 고른다.
// 고른 관심 지역에 새 공고가 생기면 알려 준다. 관심 지역은 이 브라우저에만 저장한다.
// 지도 경계: 통계청 2018 행정구역 (github.com/southkorea/southkorea-maps), 서울·경기만 추림.
import { useCallback, useEffect, useState } from 'react'
import { searchNotices } from './api'
import MAP from './mapAreas.json'
import { REGIONS, SHORT, sidoOf } from './places'
import type { SearchResult, UserProfile } from './types'

const SEOUL = '서울특별시'
const GYEONGGI = '경기도'
const WATCH_KEY = 'lh-watch'
const SEEN_KEY = 'lh-seen'
const POLL_MS = 60_000

// 조건 없이 열린 공고를 모두 받는다. 자격 판정은 '내 조건으로 찾기'에서 한다.
const ANYONE: Omit<UserProfile, 'user_id'> = {
  is_married: false,
  is_homeless: true,
  household_size: 1,
  parents: { included: false },
  wanted_regions: [],
  wanted_places: [],
}

export interface MapNotice {
  key: string
  // 공고 기관 (#113): LH, SH, GH
  agency: string
  title: string
  region: string
  supply_type: string
  apply_end: string | null
  detail_url: string | null
  // 구·시별 집 수. 공급주택목록이 없으면 비어 있고, 수를 모르면 0
  places: [string, number][]
}

type View = 'all' | 'seoul' | 'gyeonggi'

function toNotices(r: SearchResult): MapNotice[] {
  const judged = r.notices.map((n) => ({
    key: `${n.pan_id}-${n.version}`,
    agency: n.agency ?? 'LH',
    title: n.title,
    region: n.region,
    supply_type: n.supply_type,
    apply_end: n.apply_end ?? null,
    detail_url: n.detail_url ?? null,
    places: Object.entries(n.rent.by_place ?? {}).filter(([p]) => p !== '기타'),
  }))
  const others = (r.others ?? []).map((o) => ({
    key: `${o.pan_id}-other`,
    agency: o.agency ?? 'LH',
    title: o.title,
    region: o.region,
    supply_type: o.supply_type,
    apply_end: o.apply_end ?? null,
    detail_url: o.detail_url ?? null,
    places: o.places.map((p): [string, number] => [p, 0]),
  }))
  // 공급주택목록이 없는 공고는 제목에 적힌 구·시를 쓴다 ('부천시 행복주택')
  const named = [...judged, ...others].map((n) =>
    n.places.length > 0
      ? n
      : {
          ...n,
          places: MAP.areas
            .filter((a) => a.sido === n.region && n.title.includes(a.name))
            .map((a): [string, number] => [a.name, 0]),
        },
  )
  return named.filter((n) => !n.apply_end || n.apply_end.slice(0, 10) >= r.today)
}

const isSido = (area: string) => REGIONS.includes(area)
// '전국' 공고는 어느 시·도를 골라도 보인다 (#166)
const inArea = (n: MapNotice, area: string) =>
  isSido(area)
    ? n.region === area || n.region === '전국'
    : n.places.some(([p]) => p === area) && (sidoOf(area) ?? n.region) === n.region

function load(key: string): string[] {
  try {
    const v: unknown = JSON.parse(localStorage.getItem(key) ?? '[]')
    return Array.isArray(v) ? v.filter((x): x is string => typeof x === 'string') : []
  } catch {
    return []
  }
}

function save(key: string, v: string[]) {
  try {
    localStorage.setItem(key, JSON.stringify(v))
  } catch {
    // 저장이 막힌 브라우저에서는 이번 방문 동안만 기억한다
  }
}

function boxOf(sido?: string): string {
  if (!sido) return `-10 -10 ${MAP.width + 20} ${MAP.height + 20}`
  const nums = MAP.areas
    .filter((a) => a.sido === sido)
    .flatMap((a) => a.d.split(/[MLZ]/).filter(Boolean))
    .map((p) => p.split(' ').map(Number))
  const xs = nums.map((p) => p[0])
  const ys = nums.map((p) => p[1])
  const x = Math.min(...xs) - 8
  const y = Math.min(...ys) - 8
  return `${x} ${y} ${Math.max(...xs) - x + 8} ${Math.max(...ys) - y + 8}`
}

const BOX: Record<View, string> = { all: boxOf(), seoul: boxOf(SEOUL), gyeonggi: boxOf(GYEONGGI) }
const due = (end: string | null) =>
  end ? `${Number(end.slice(5, 7))}/${Number(end.slice(8, 10))} 마감` : '마감일 확인 필요'

export default function MapHome({
  hidden = false,
  onCheck,
  onShow,
}: {
  hidden?: boolean
  onCheck: () => void
  onShow: () => void
}) {
  const [notices, setNotices] = useState<MapNotice[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [view, setView] = useState<View>('all')
  const [picked, setPicked] = useState<string | null>(null)
  const [watch, setWatch] = useState(() => load(WATCH_KEY))
  const [seen, setSeen] = useState(() => load(SEEN_KEY))
  // 시연용 예제 알림. 실제 공고가 아니다
  const [sample, setSample] = useState<MapNotice | null>(null)

  const refresh = useCallback(async () => {
    try {
      setNotices(toNotices(await searchNotices(ANYONE, '')))
      setError(null)
    } catch (e) {
      setError((e as Error).message)
    }
  }, [])

  useEffect(() => {
    void refresh()
    const timer = window.setInterval(() => void refresh(), POLL_MS)
    return () => window.clearInterval(timer)
  }, [refresh])

  const all = sample ? [sample, ...(notices ?? [])] : (notices ?? [])
  const fresh = all.filter((n) => !seen.includes(n.key) && watch.some((w) => inArea(n, w)))
  const freshKeys = fresh.map((n) => n.key).join(',')

  // 브라우저 알림. 허용한 경우에만, 같은 공고는 한 번만 (tag)
  useEffect(() => {
    if (!freshKeys || !('Notification' in window) || Notification.permission !== 'granted') return
    for (const key of freshKeys.split(',')) {
      const n = key === sample?.key ? sample : notices?.find((x) => x.key === key)
      if (n) new Notification('관심 지역에 새 공고', { body: n.title, tag: n.key })
    }
  }, [freshKeys, notices, sample])

  function toggleWatch(area: string) {
    const on = !watch.includes(area)
    const next = on ? [...watch, area] : watch.filter((w) => w !== area)
    setWatch(next)
    save(WATCH_KEY, next)
    if (!on) return
    // 이미 올라와 있는 공고는 지도에서 보면 되고, 알림은 이후에 올라온 것만
    markSeen((notices ?? []).filter((n) => inArea(n, area)).map((n) => n.key))
    if ('Notification' in window && Notification.permission === 'default')
      void Notification.requestPermission()
  }

  function markSeen(keys: string[]) {
    setSeen((old) => {
      const next = [...new Set([...old, ...keys])]
      save(SEEN_KEY, next)
      return next
    })
  }

  function dismiss() {
    markSeen(fresh.filter((n) => n.key !== sample?.key).map((n) => n.key))
    setSample(null)
  }

  function showSample() {
    const area = watch[0]
    const sido = isSido(area) ? area : MAP.areas.find((a) => a.name === area)?.sido
    if (!sido) return
    setSample({
      key: `sample-${Date.now()}`,
      agency: 'LH',
      title: `[예제] ${area} 청년 매입임대 모집공고`,
      region: sido,
      supply_type: '예제 알림',
      apply_end: null,
      detail_url: null,
      places: area === sido ? [] : [[area, 0]],
    })
  }

  const count = (area: string) => all.filter((n) => inArea(n, area)).length
  // 서울·경기 보기를 바꾸면 목록도 그 시·도만 (#150 B2)
  const viewSido = view === 'seoul' ? SEOUL : view === 'gyeonggi' ? GYEONGGI : null
  const listed = picked
    ? all.filter((n) => inArea(n, picked))
    : viewSido
      ? all.filter((n) => inArea(n, viewSido))
      : all
  const viewLabel = view === 'seoul' ? '서울' : view === 'gyeonggi' ? '경기' : '전국'
  // 지도에 그리지 않는 시·도는 이름과 공고 수로 고른다 (#166)
  const elsewhere = REGIONS.filter((r) => r !== SEOUL && r !== GYEONGGI)
  // 아래 그린 것이 위에 오므로 고른 지역을 마지막에
  const areas = [...MAP.areas].sort((a, b) => Number(a.name === picked) - Number(b.name === picked))
  const unit = Number(BOX[view].split(' ')[2]) / 1000

  return (
    <>
      {fresh.length > 0 && (
        <div className="alert-bar" role="status">
          <div>
            <strong>관심 지역에 새 공고 {fresh.length}건</strong>
            <span>{fresh.map((n) => n.title).join(' · ')}</span>
          </div>
          <button
            type="button"
            className="link"
            onClick={() => {
              setPicked(null)
              onShow()
            }}
          >
            지도에서 보기
          </button>
          <button type="button" className="link" onClick={dismiss}>
            확인
          </button>
        </div>
      )}

      <section className="map-home" hidden={hidden}>
        <div className="map-stage">
          <div className="map-views">
            {(
              [
                ['all', '서울·경기'],
                ['seoul', '서울'],
                ['gyeonggi', '경기'],
              ] as [View, string][]
            ).map(([v, label]) => (
              <button
                key={v}
                type="button"
                className={view === v ? 'on' : ''}
                onClick={() => setView(v)}
              >
                {label}
              </button>
            ))}
          </div>
          <svg viewBox={BOX[view]} role="group" aria-label="서울·경기 공고 지도">
            {areas.map((a) => {
              const n = count(a.name)
              const cls = [
                'area',
                n > 0 ? 'has' : '',
                watch.includes(a.name) || watch.includes(a.sido) ? 'watched' : '',
                picked === a.name ? 'picked' : '',
              ].join(' ')
              return (
                <path
                  key={a.sido + a.name}
                  className={cls}
                  d={a.d}
                  fillRule="evenodd"
                  tabIndex={0}
                  role="button"
                  aria-label={`${a.name} 공고 ${n}건`}
                  onClick={() => setPicked(picked === a.name ? null : a.name)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' || e.key === ' ') {
                      e.preventDefault()
                      setPicked(picked === a.name ? null : a.name)
                    }
                  }}
                />
              )
            })}
            {MAP.areas.map((a) => {
              const n = count(a.name)
              // 전체 보기에서는 서울 구 이름이 겹치므로 공고 수만 적는다
              const named = view === 'seoul' || a.sido === GYEONGGI
              if (!named && n === 0) return null
              return (
                <text
                  key={a.sido + a.name}
                  className={n > 0 ? 'label has' : 'label'}
                  x={a.x}
                  y={a.y}
                  fontSize={(view === 'all' ? 17 : 20) * Math.max(unit, 0.3)}
                >
                  {named ? a.name.replace(/(?<=..)[시군구]$/, '') : ''}
                  {n > 0 ? ` ${n}` : ''}
                </text>
              )
            })}
          </svg>
          <p className="map-legend">
            <span className="key has" /> 공고 있음 <span className="key watched" /> 관심 지역 ·
            지역을 누르면 그곳 공고만 봅니다
          </p>
        </div>

        <div className="map-panel">
          <div className="panel-head">
            <h2>
              {picked ?? viewLabel} 공고 {listed.length}건
            </h2>
            {picked && (
              <button type="button" className="link" onClick={() => setPicked(null)}>
                전체 보기
              </button>
            )}
          </div>

          <div className="map-regions" role="group" aria-label="다른 시·도 공고">
            {elsewhere.map((r) => (
              <button
                key={r}
                type="button"
                className={`pchip small${picked === r ? ' on' : ''}`}
                aria-label={`${r} 공고 ${count(r)}건`}
                onClick={() => setPicked(picked === r ? null : r)}
              >
                {SHORT(r)} {count(r)}
              </button>
            ))}
          </div>

          <div className="watch">
            <p className="watch-title">관심 지역 알림</p>
            <div className="watch-add">
              {[...(picked ? [picked] : []), SEOUL, GYEONGGI].map((area) => (
                <button
                  key={area}
                  type="button"
                  aria-pressed={watch.includes(area)}
                  className={watch.includes(area) ? 'on' : ''}
                  onClick={() => toggleWatch(area)}
                >
                  {watch.includes(area) ? '✓ ' : '+ '}
                  {isSido(area) ? `${SHORT(area)} 전체` : area}
                </button>
              ))}
            </div>
            {watch.length > 0 ? (
              <ul className="watch-list">
                {watch.map((w) => (
                  <li key={w}>
                    {w}
                    <button type="button" className="link" onClick={() => toggleWatch(w)}>
                      해제
                    </button>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="muted small">지도에서 구·시를 누른 뒤 관심 지역으로 등록하세요.</p>
            )}
            <p className="muted small">
              알림은 이 화면을 열어 둔 동안 1분마다 확인해요. 관심 지역은 이 브라우저에만 저장해요.
            </p>
            {watch.length > 0 && (
              <button type="button" className="link" onClick={showSample}>
                예제 알림 받아 보기 (시연용)
              </button>
            )}
          </div>

          {error && <p className="error-text">{error}</p>}
          {!notices && !error && <p className="muted">공고를 불러오는 중</p>}
          {notices && listed.length === 0 && <p className="muted">지금 열린 공고가 없어요.</p>}
          <ol className="map-list">
            {listed.map((n) => (
              <li key={n.key}>
                <strong>{n.title}</strong>
                <span>
                  {n.agency} · {n.supply_type} · {due(n.apply_end)}
                </span>
                <span>
                  {n.places.length > 0
                    ? n.places
                        .slice(0, 4)
                        .map(([p, k]) => (k ? `${p} ${k}곳` : p))
                        .join(', ') + (n.places.length > 4 ? ` 외 ${n.places.length - 4}곳` : '')
                    : n.region === '전국'
                      ? '전국'
                      : `${n.region} (구·시는 공고문 확인)`}
                </span>
                {n.detail_url && (
                  <a href={n.detail_url} target="_blank" rel="noreferrer">
                    {n.agency} 공고 원문
                  </a>
                )}
              </li>
            ))}
          </ol>
          <button type="button" className="wide" onClick={onCheck}>
            내 조건으로 자격 확인하기
          </button>
        </div>
      </section>
    </>
  )
}
