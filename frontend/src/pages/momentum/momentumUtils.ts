import type { MomentumCandidate } from '@/api/queries'

export type CandidateTab = 'new' | 'all'
export type SortKey = 'rank' | 'pullback_pct' | 'days_to_earnings'
export type SortDir = 'asc' | 'desc'

export const DEFAULT_DISPLAY_LIMIT = 30

export function isWeeklyNewEntrant(row: MomentumCandidate): boolean {
  return row.weekly_status != null ? row.weekly_status === 'new_entrant' : Boolean(row.is_new_entry)
}

export function matchesSector(row: MomentumCandidate, sector: string): boolean {
  if (!sector) return true
  const upper = sector.toUpperCase()
  return (
    row.primary_sector?.toUpperCase() === upper ||
    row.theme_tags.some((tag) => tag.toUpperCase() === upper)
  )
}

export function matchesSearch(row: MomentumCandidate, query: string): boolean {
  const q = query.trim().toUpperCase()
  if (!q) return true
  return (
    row.symbol.toUpperCase().includes(q) ||
    (row.primary_sector?.toUpperCase().includes(q) ?? false) ||
    (row.primary_sector_label?.toUpperCase().includes(q) ?? false)
  )
}

export function defaultSortDir(key: SortKey): SortDir {
  return key === 'pullback_pct' ? 'desc' : 'asc'
}

export function compareCandidates(
  a: MomentumCandidate,
  b: MomentumCandidate,
  key: SortKey,
  dir: SortDir,
): number {
  const sign = dir === 'asc' ? 1 : -1
  if (key === 'rank') return (a.rank - b.rank) * sign
  if (key === 'pullback_pct') return (a.pullback_pct - b.pullback_pct) * sign
  const da = a.days_to_earnings
  const db = b.days_to_earnings
  if (da == null && db == null) return a.rank - b.rank
  if (da == null) return 1
  if (db == null) return -1
  return (da - db) * sign
}

export function formatEarnings(row: MomentumCandidate): string {
  if (row.next_earnings) {
    const shortDate = row.next_earnings.slice(5)
    if (row.days_to_earnings != null) return `${shortDate} (${row.days_to_earnings}天)`
    return shortDate
  }
  if (row.earnings_status === 'unknown') return '日历未知'
  return '—'
}

export function formatRankDelta(delta: number | null): string | null {
  if (delta == null || delta === 0) return null
  return delta > 0 ? `+${delta}` : `${delta}`
}
