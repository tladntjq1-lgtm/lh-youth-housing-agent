// GT01~GT03 (#232): 고르지 않은 값이 확정값으로 바뀌지 않는다. 실행: npm test
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { lineOf, shown } from './conditions.ts'
import { EMPTY, fromProfile, kakaoLine, toProfile } from './profileMapper.ts'

const back = (p: ReturnType<typeof toProfile>) => toProfile(fromProfile({ ...p, user_id: 't' }))

test('GT01 혼인을 고르지 않으면 null, 고르면 그대로', () => {
  assert.equal(toProfile(EMPTY).is_married, null)
  assert.equal(toProfile({ ...EMPTY, marital: 'married' }).is_married, true)
  assert.equal(toProfile({ ...EMPTY, marital: 'single' }).is_married, false)
  const planned = toProfile({ ...EMPTY, marital: 'planned' })
  assert.deepEqual([planned.is_married, planned.marriage_planned], [false, true])
})

test('GT02 무주택·학생·부모 집을 고르지 않으면 null', () => {
  const p = toProfile({ ...EMPTY, parents: true })
  assert.deepEqual([p.is_homeless, p.student_status, p.parents.is_homeless], [null, null, null])
  assert.equal(toProfile({ ...EMPTY, is_homeless: 'no' }).is_homeless, false)
  assert.equal(toProfile({ ...EMPTY, student_status: 'none' }).student_status, 'none')
})

test('GT03 자녀 수와 금액의 빈칸과 0을 구분한다', () => {
  for (const [typed, want] of [['', null], ['0', 0], ['1', 1]] as const)
    assert.equal(toProfile({ ...EMPTY, kids: typed }).children_count, want)
  assert.equal(toProfile(EMPTY).car_value, null)
  assert.equal(toProfile({ ...EMPTY, car: '0' }).car_value, 0)
})

test('서버에서 받은 조건이 화면을 다녀와도 그대로다', () => {
  for (const marital of ['', 'single', 'planned', 'married'] as const)
    for (const yes of ['', 'yes', 'no'] as const) {
      const p = toProfile({ ...EMPTY, marital, is_homeless: yes, dual: yes, kids: '0' })
      assert.deepEqual(back(p), p)
    }
})

test('카카오톡으로 이어 묻는 한 줄에도 모르는 값을 적지 않는다', () => {
  assert.equal(kakaoLine(EMPTY, '2026-12-15', '2026-12-15'), '')
  const line = kakaoLine({ ...EMPTY, marital: 'single', kids: '0' }, '2026-12-15', '2026-12-15')
  assert.equal(line, '미혼 자녀 없음')
})

test('대화의 조건 칸: 미혼을 골라도 자녀 칸이 보이고, 비우면 보내지 않는다', () => {
  assert.deepEqual(shown(['married'], { married: '미혼' }), ['married', 'children'])
  assert.equal(lineOf(['married'], { married: '미혼' }), '미혼')
  assert.equal(lineOf(['married'], { married: '미혼', children: '자녀 없음' }), '미혼 자녀 없음')
})
