// 조건 칸의 항목과, 칸의 값을 서버가 아는 한 줄로 바꾸는 일 (#226)
export type Values = Record<string, string>

export const BASE_FIELDS = [
  'birth',
  'married',
  'homeless',
  'student',
  'gender',
  'income',
  'assets',
  'car',
  'home',
  'region',
]
const MARRIED_FIELDS = ['wedding', 'children', 'dual']
const KNOWN = new Set([...BASE_FIELDS, ...MARRIED_FIELDS, 'parents'])

/** 칸으로 받을 수 있는 항목인가 */
export const canShow = (fields: string[]) => fields.length > 1 && fields.every((f) => KNOWN.has(f))

/** 결혼을 고르면 자녀 칸이, 기혼이면 혼인신고·맞벌이 칸도 보인다. 자녀를 안 고르면 없다고 보내지 않는다 (#232) */
export function shown(fields: string[], v: Values): string[] {
  const out = [...fields]
  if (fields.includes('married') && v.married === '기혼')
    for (const f of MARRIED_FIELDS) if (!out.includes(f)) out.push(f)
  if (fields.includes('married') && v.married && !out.includes('children')) out.push('children')
  return out
}

const num = (s: string | undefined) => (s ?? '').replace(/[^\d]/g, '')

/** 칸의 값을 서버가 아는 한 줄로 바꾼다 */
export function lineOf(fields: string[], v: Values): string {
  const out: string[] = []
  const add = (value: string, text: string) => value && out.push(text)
  for (const f of shown(fields, v)) {
    if (f === 'birth') add(num(v.birth), `${num(v.birth)}년생`)
    else if (f === 'income') add(num(v.income), `소득 ${num(v.income)}`)
    else if (f === 'assets') add(num(v.assets), `자산 ${num(v.assets)}`)
    else if (f === 'wedding') add(num(v.wedding), `${num(v.wedding)}년 혼인신고`)
    else if (f === 'car') {
      const price = Number(num(v.car_value))
      add(v.car ?? '', v.car === '차 있음' && price > 0 ? `차 ${price}` : (v.car ?? ''))
    } else if (f === 'children') {
      if (v.children === '자녀 있음') {
        const n = num(v.children_count) || '1'
        const y = num(v.youngest)
        out.push(`자녀 ${n}명${y ? ` 막내 ${y}년생` : ''}`)
      } else add(v.children ?? '', v.children ?? '')
    } else if (f === 'parents') {
      add(num(v.parents_size), `부모 ${num(v.parents_size)}인`)
      add(num(v.parents_income), `부모 소득 ${num(v.parents_income)}`)
      add(num(v.parents_assets), `부모 자산 ${num(v.parents_assets)}`)
      const price = Number(num(v.parents_car_value))
      add(
        v.parents_car ?? '',
        v.parents_car === '부모 차 있음' && price > 0 ? `부모 차 ${price}` : (v.parents_car ?? ''),
      )
    } else if (f === 'home') add((v.home ?? '').trim(), `${(v.home ?? '').trim()} 거주`)
    else if (f === 'region') add((v.region ?? '').trim(), (v.region ?? '').trim())
    else add(v[f] ?? '', v[f] ?? '')
  }
  return out.join(' ').slice(0, 300)
}
