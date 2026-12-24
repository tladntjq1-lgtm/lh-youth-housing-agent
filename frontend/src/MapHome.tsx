// 첫 화면 지도. 전국 시·도 위에 열린 공고 수를 표시하고, 시·도를 누르면 그 안의 시·군·구를 크게 보여 준다 (#170).
// 고른 관심 지역에 새 공고가 생기면 알려 준다. 관심 지역은 이 브라우저에만 저장한다.
// 지도 경계: 통계청 2018 행정구역을 scripts/build_map.py가 지금 행정구역으로 합친 것.
import { useCallback, useEffect, useState, type CSSProperties } from 'react'
import { searchNotices } from './api'
import MAP_JSON from './mapAreas.json'
import { REGIONS, SHORT, sidoOf } from './places'
import type { SearchResult, UserProfile } from './types'

const SEOUL = '서울특별시'
const GYEONGGI = '경기도'

interface AreaMap {
  width: number
  height: number
  fonts: number[]
  counts: boolean[]
  areas: { name: string; at: number[][]; d: string }[]
  // 멀리 떨어진 섬을 옮겨 그린 칸 [x, y, 너비, 높이]
  inset?: number[]
}
const MAP = MAP_JSON as { nation: AreaMap; sidos: Record<string, AreaMap> }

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
          places: (MAP.sidos[n.region]?.areas ?? [])
            .filter((a) => new RegExp(`(^|[^가-힣])${a.name}`).test(n.title))
            .map((a): [string, number] => [a.name, 0]),
        },
  )
  return named.filter((n) => !n.apply_end || n.apply_end.slice(0, 10) >= r.today)
}

const isSido = (area: string) => REGIONS.includes(area)
// 부산 남구와 광주 남구처럼 이름이 겹치는 구는 '부산광역시 남구'로 적는다. 세종은 나누지 않는다
const areaId = (sido: string, name: string) =>
  name === '세종시' ? sido : sidoOf(name) === sido ? name : `${sido} ${name}`
const nameOf = (area: string) => area.split(' ').pop() ?? area
const sidoOfArea = (area: string) =>
  isSido(area) ? area : area.includes(' ') ? area.split(' ')[0] : sidoOf(area)
const areaLabel = (area: string) =>
  isSido(area)
    ? `${SHORT(area)} 전체`
    : area.includes(' ')
      ? `${SHORT(area.split(' ')[0])} ${nameOf(area)}`
      : area
// '전국' 공고는 어느 시·도를 골라도 보인다 (#166)
const inArea = (n: MapNotice, area: string) =>
  isSido(area)
    ? n.region === area || n.region === '전국'
    : n.region === sidoOfArea(area) && n.places.some(([p]) => p === nameOf(area))
// 지도에 쓰는 짧은 이름: 강원, 전남, 수원, 중구
const mapName = (name: string) =>
  isSido(name) ? SHORT(name).slice(0, 2) : name.replace(/(?<=..)[시군구]$/, '')

// 이름 글자 크기와 자리는 넓은 화면용(--w…)과 좁은 화면용(--s…)이 따로 있고, index.css가 고른다 (#172)
const labelStyle = (fonts: number[], at: number[][]) => {
  const [w, s] = at
  return {
    '--wf': `${fonts[0]}px`,
    '--wx': `${w[0]}px`,
    '--wy': `${w[1]}px`,
    '--sf': `${fonts[1]}px`,
    '--sx': `${s[0]}px`,
    '--sy': `${s[1]}px`,
  } as CSSProperties
}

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
  // 크게 보는 시·도. null이면 전국
  const [view, setView] = useState<string | null>(null)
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
    const sido = sidoOfArea(area)
    if (!sido) return
    setSample({
      key: `sample-${Date.now()}`,
      agency: 'LH',
      title: `[예제] ${areaLabel(area)} 청년 매입임대 모집공고`,
      region: sido,
      supply_type: '예제 알림',
      apply_end: null,
      detail_url: null,
      places: area === sido ? [] : [[nameOf(area), 0]],
    })
  }

  const count = (area: string) => all.filter((n) => inArea(n, area)).length
  // 시·도를 크게 보면 목록도 그 시·도만 (#150 B2)
  const shown = picked ?? view
  const listed = shown ? all.filter((n) => inArea(n, shown)) : all
  const map = view ? MAP.sidos[view] : MAP.nation
  const countClass = `${map.counts[0] ? '' : 'wide-off'} ${map.counts[1] ? '' : 'small-off'}`
  // 관심 지역으로 등록할 수 있는 곳. 세종은 고른 지역과 시·도가 같다
  const watchable = [...new Set([picked, ...(view ? [view] : [SEOUL, GYEONGGI])])].filter(
    (a) => a !== null,
  )
  // 전국에서는 시·도, 시·도 안에서는 시·군·구. 아래 그린 것이 위에 오므로 고른 지역을 마지막에
  const areas = map.areas
    .map((a) => ({ ...a, id: view ? areaId(view, a.name) : a.name }))
    .sort((a, b) => Number(a.id === picked) - Number(b.id === picked))

  function openSido(sido: string | null) {
    setView(sido)
    setPicked(null)
  }

  function pickArea(id: string) {
    if (!view) openSido(id)
    else setPicked(picked === id ? null : id)
  }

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
              openSido(null)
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
            <button type="button" className={view ? '' : 'on'} onClick={() => openSido(null)}>
              {view ? '← 전국' : '전국'}
            </button>
            {view && (
              <button type="button" className="on" onClick={() => setPicked(null)}>
                {SHORT(view)}
              </button>
            )}
          </div>
          <svg
            viewBox={`-10 -10 ${map.width + 20} ${map.height + 20}`}
            role="group"
            aria-label={`${view ?? '전국'} 공고 지도`}
          >
            {map.inset && (
              <rect
                className="map-inset"
                x={map.inset[0]}
                y={map.inset[1]}
                width={map.inset[2]}
                height={map.inset[3]}
              />
            )}
            {areas.map((a) => {
              const n = count(a.id)
              const cls = [
                'area',
                n > 0 ? 'has' : '',
                watch.includes(a.id) || (view && watch.includes(view)) ? 'watched' : '',
                picked === a.id ? 'picked' : '',
              ].join(' ')
              return (
                <path
                  key={a.id}
                  className={cls}
                  d={a.d}
                  fillRule="evenodd"
                  tabIndex={0}
                  role="button"
                  aria-label={`${a.name} 공고 ${n}건`}
                  onClick={() => pickArea(a.id)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' || e.key === ' ') {
                      e.preventDefault()
                      pickArea(a.id)
                    }
                  }}
                />
              )
            })}
            {areas.map((a) => {
              const n = count(a.id)
              return (
                <text
                  key={a.id}
                  className={n > 0 ? 'map-label has' : 'map-label'}
                  style={labelStyle(map.fonts, a.at)}
                >
                  {mapName(a.name)}
                  {n > 0 && <tspan className={countClass}>{` ${n}`}</tspan>}
                </text>
              )
            })}
          </svg>
          <p className="map-legend">
            <span className="key has" /> 공고 있음 <span className="key watched" /> 관심 지역 ·
            {view ? '시·군·구를 누르면 그곳 공고만 봅니다' : '시·도를 누르면 크게 봅니다'}
          </p>
        </div>

        <div className="map-panel">
          <div className="panel-head">
            <h2>
              {picked ? areaLabel(picked) : view ? SHORT(view) : '전국'} 공고 {listed.length}건
            </h2>
            {shown && (
              <button
                type="button"
                className="link"
                onClick={() => (picked ? setPicked(null) : openSido(null))}
              >
                {picked && view ? `${SHORT(view)} 전체 보기` : '전국 보기'}
              </button>
            )}
          </div>

          <div className="map-regions" role="group" aria-label="시·도 고르기">
            {REGIONS.map((r) => (
              <button
                key={r}
                type="button"
                className={`pchip small${view === r ? ' on' : ''}`}
                aria-label={`${r} 공고 ${count(r)}건`}
                onClick={() => openSido(view === r ? null : r)}
              >
                {SHORT(r)} {count(r)}
              </button>
            ))}
          </div>

          <div className="watch">
            <p className="watch-title">관심 지역 알림</p>
            <div className="watch-add">
              {watchable.map((area) => (
                <button
                  key={area}
                  type="button"
                  aria-pressed={watch.includes(area)}
                  className={watch.includes(area) ? 'on' : ''}
                  onClick={() => toggleWatch(area)}
                >
                  {watch.includes(area) ? '✓ ' : '+ '}
                  {areaLabel(area)}
                </button>
              ))}
            </div>
            {watch.length > 0 ? (
              <ul className="watch-list">
                {watch.map((w) => (
                  <li key={w}>
                    {areaLabel(w)}
                    <button type="button" className="link" onClick={() => toggleWatch(w)}>
                      해제
                    </button>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="muted small">지도에서 지역을 누른 뒤 관심 지역으로 등록하세요.</p>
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
