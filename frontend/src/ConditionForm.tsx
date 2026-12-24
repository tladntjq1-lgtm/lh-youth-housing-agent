// 조건 칸 (#226). 여러 조건을 눌러 고르고 한 번에 보낸다. 칸은 서버가 아는 말 한 줄로 바꿔 보낸다.
// 비운 칸은 보내지 않고, 서버도 다시 묻지 않는다.
import type { FormEvent } from 'react'
import { lineOf, shown, type Values } from './conditions'

const CHOICES: Record<string, [label: string, options: [value: string, text: string][]]> = {
  married: [
    '결혼',
    [
      ['미혼', '미혼'],
      ['기혼', '기혼'],
      ['예비신혼부부', '결혼 예정'],
    ],
  ],
  homeless: [
    '내 이름의 집',
    [
      ['무주택', '없음'],
      ['유주택', '있음'],
    ],
  ],
  student: [
    '대학·대학원',
    [
      ['대학생', '다녀요'],
      ['대학생 아님', '안 다녀요'],
    ],
  ],
  gender: [
    '성별',
    [
      ['남성', '남성'],
      ['여성', '여성'],
    ],
  ],
  dual: [
    '부부 소득',
    [
      ['맞벌이', '맞벌이'],
      ['외벌이', '외벌이'],
    ],
  ],
  car: [
    '자동차',
    [
      ['차 없음', '없음'],
      ['차 있음', '있음'],
    ],
  ],
  children: [
    '미성년 자녀',
    [
      ['자녀 없음', '없음'],
      ['자녀 있음', '있음'],
    ],
  ],
  parents_car: [
    '부모님 차',
    [
      ['부모 차 없음', '없음'],
      ['부모 차 있음', '있음'],
    ],
  ],
}

export default function ConditionForm({
  fields,
  values,
  onChange,
  onSend,
  disabled,
  button = '한 번에 보내기',
}: {
  fields: string[]
  values: Values
  onChange: (next: Values) => void
  onSend: (line: string, fields: string[]) => void
  disabled: boolean
  button?: string
}) {
  const set = (key: string, value: string) => onChange({ ...values, [key]: value })
  const list = shown(fields, values)
  const line = lineOf(fields, values)

  const chips = (key: string) => {
    const [label, options] = CHOICES[key]
    return (
      <div key={key} className="cond-field" role="group" aria-label={label}>
        <span className="cond-label">{label}</span>
        <div className="cond-chips">
          {options.map(([value, text]) => (
            <button
              key={value}
              type="button"
              className="cond-chip"
              aria-pressed={values[key] === value}
              disabled={disabled}
              // 한 번 더 누르면 고른 것을 지운다
              onClick={() => set(key, values[key] === value ? '' : value)}
            >
              {text}
            </button>
          ))}
        </div>
      </div>
    )
  }
  const input = (key: string, label: string, placeholder: string, unit = '', digits = true) => (
    <label key={key} className="cond-field">
      <span className="cond-label">{label}</span>
      <span className="cond-input">
        <input
          value={values[key] ?? ''}
          onChange={(e) => set(key, e.target.value)}
          inputMode={digits ? 'numeric' : 'text'}
          maxLength={digits ? 9 : 40}
          placeholder={placeholder}
          disabled={disabled}
          autoComplete="off"
        />
        {unit && <span className="cond-unit">{unit}</span>}
      </span>
    </label>
  )

  const draw = (f: string) => {
    if (f === 'birth') return input('birth', '태어난 해', '예: 99', '년생')
    if (f === 'income') return input('income', '한 달 소득 (세전)', '예: 250', '만 원')
    if (f === 'assets') return input('assets', '모은 돈·재산 모두', '예: 3000', '만 원')
    if (f === 'wedding') return input('wedding', '혼인신고한 해', '예: 2024', '년')
    if (f === 'home') return input('home', '사는 곳', '예: 하남', '', false)
    if (f === 'region') return input('region', '찾을 지역', '비우면 전국', '', false)
    if (f === 'car')
      return [
        chips('car'),
        values.car === '차 있음' && input('car_value', '차값 (차량가액)', '예: 1500', '만 원'),
      ]
    if (f === 'children')
      return [
        chips('children'),
        values.children === '자녀 있음' && input('children_count', '자녀 수', '예: 1', '명'),
        values.children === '자녀 있음' && input('youngest', '막내가 태어난 해', '예: 2024', '년'),
      ]
    if (f === 'parents')
      return [
        input('parents_size', '부모님 가구원 수 (나는 빼고)', '예: 2', '명'),
        input('parents_income', '부모님 한 달 소득', '예: 500', '만 원'),
        input('parents_assets', '부모님 재산', '예: 20000', '만 원'),
        chips('parents_car'),
        values.parents_car === '부모 차 있음' &&
          input('parents_car_value', '부모님 차값', '예: 1500', '만 원'),
      ]
    return chips(f)
  }

  return (
    <form
      className="cond-form"
      onSubmit={(e: FormEvent) => {
        e.preventDefault()
        if (line && !disabled) onSend(line, list)
      }}
    >
      <div className="cond-grid">{list.map(draw)}</div>
      <div className="cond-foot">
        <button type="submit" disabled={disabled || !line}>
          {button}
        </button>
        <span className="muted small">모르는 칸은 비워도 돼요.</span>
      </div>
    </form>
  )
}
