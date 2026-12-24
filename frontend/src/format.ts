// 화면 여러 곳에서 쓰는 날짜 표시
export function seoulToday(): string {
  // sv-SE 형식이 YYYY-MM-DD다
  return new Date().toLocaleDateString('sv-SE', { timeZone: 'Asia/Seoul' })
}

export function dday(end: string | null | undefined, today: string): string {
  if (!end) return ''
  const days = Math.round((Date.parse(end.slice(0, 10)) - Date.parse(today)) / 86400000)
  const date = `${Number(end.slice(5, 7))}/${Number(end.slice(8, 10))}`
  if (days < 0) return `${date} 마감됨`
  return days === 0 ? `${date} 오늘 마감` : `${date} 마감 (D-${days})`
}
