const shortTime = new Intl.DateTimeFormat('zh-CN', {
  month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
})

/** 将服务端时间转为本地时间，保留模拟数据的“刚刚”等相对描述。 */
export function displayTime(value: string) {
  if (!/^\d{4}-\d{2}-\d{2}T/.test(value)) return value
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return '时间未知'
  const year = date.getFullYear()
  return (year === new Date().getFullYear() ? '' : year + '/') + shortTime.format(date)
}
