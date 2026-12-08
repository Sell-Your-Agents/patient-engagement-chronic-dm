/** Date ranges for call records (Call Records page and Search). */
export const RANGES = [
  { key: 'all', label: 'All time' },
  { key: 'today', label: 'Today' },
  { key: '7d', label: '7 days' },
  { key: '30d', label: '30 days' },
] as const
export type Range = (typeof RANGES)[number]['key']

export function rangeStart(range: Range): string | undefined {
  if (range === 'all') return undefined
  const d = new Date()
  d.setHours(0, 0, 0, 0)
  if (range === '7d') d.setDate(d.getDate() - 6)
  if (range === '30d') d.setDate(d.getDate() - 29)
  return d.toISOString()
}
