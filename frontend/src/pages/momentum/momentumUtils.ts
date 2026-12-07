import type { EarningsStatus, MomentumCandidate, TrendState } from '@/api/queries'

export type ScopeFilter = 'all' | 'strong' | 'strong_themes' | 'strong_any'
export type XlScope = ScopeFilter
export type PresetId = 'default' | 'high_atr_swing' | 'institutional_v5'
export type WeeklyViewFilter = 'all' | 'new_entrant' | 'sustained_leader'
export type TrendFilter = 'all' | 'above_ema50' | 'uptrend'
export type OnlyFlag = 'featured' | 'pullback' | 'new'
export type ViewMode = 'compact' | 'expert'
export type SortKey =
  | 'rank'
  | 'rank_change_1d'
  | 'rank_change_5d'
  | 'streak_days'
  | 'score'
  | 'r2_126d'
  | 'z_63d'
  | 'z_126d'
  | 'z_252d'
  | 'adr20_pct'
  | 'atr14_pct'
  | 'pullback_pct'
  | 'rvol_5d'
  | 'avg_dollar_volume_20d'
export type SortDir = 'asc' | 'desc'

export const DEFAULT_MIN_ADV = 20_000_000
export const SWING_PRESET_MIN_ADV = 50_000_000
export const SWING_PRESET_MIN_ADR20_PCT = 3.5
export const MAX_MIN_ADR20_PCT = 50
export const INST_PRESET_MIN_ADV = 50_000_000
export const INST_PRESET_MAX_ANN_VOL = 65
export const INST_PRESET_MAX_GAP_PCT = 15
export const INST_PRESET_MAX_ATR_PCT = 6
export const INST_PRESET_PER_SECTOR_CAP = 4
export const MIN_MARKET_CAP_FLOOR = 1_000_000
export const MIN_ANN_VOL_LOWER = 1
export const MAX_ANN_VOL_UPPER = 500
export const MAX_GAP_PCT_UPPER = 200
export const MAX_ATR_PCT_UPPER = 50

export const EARNINGS: Record<EarningsStatus, { label: string; text: string; note: string }> = {
  clear: { label: '安全', text: 'text-emerald-700', note: '财报日历已覆盖回避窗口，窗口内无财报' },
  unknown: { label: '未知', text: 'text-amber-700', note: '财报日历未覆盖回避窗口，无法确认' },
  blackout: { label: '黑窗', text: 'text-red-700', note: '回避窗口内有财报' },
}

export const TREND_STYLE: Record<TrendState, string> = {
  多头: 'bg-emerald-50 text-emerald-700',
  震荡: 'bg-amber-50 text-amber-700',
  破位: 'bg-red-50 text-red-700',
}

export const TREND_DOT: Record<TrendState, { glyph: string; tone: string }> = {
  多头: { glyph: '●', tone: 'text-emerald-600' },
  震荡: { glyph: '◐', tone: 'text-amber-500' },
  破位: { glyph: '○', tone: 'text-red-500' },
}

export const REASON_CHECKS: readonly { key: string; label: string }[] = [
  { key: 'trend_failed', label: 'Stage-2 均线多头（EMA20 / EMA50 / MA200 与 EMA50 斜率）' },
  { key: 'weak_rs', label: '1 月相对强弱为正' },
  { key: 'pullback_out_of_range', label: '回调幅度落在目标区间内' },
  { key: 'extended_from_ema', label: '未偏离均线过远' },
  { key: 'missing_volume', label: '具备有效成交量数据' },
  { key: 'volume_not_contracting', label: '回调阶段出现缩量（5日量比）' },
  { key: 'earnings_blackout', label: '避开财报黑窗' },
]

export const REASON_LABELS: Record<string, string> = {
  trend_failed: '未满足 Stage-2 均线多头（需站稳 EMA20/EMA50/MA200 且 EMA50 向上）',
  weak_rs: '1月相对强弱不足',
  pullback_out_of_range: '未回调至区间',
  extended_from_ema: '距均线偏远',
  missing_volume: '缺少成交量',
  volume_not_contracting: '未缩量',
  earnings_blackout: '财报黑窗',
}

export function defaultSortDir(key: SortKey): SortDir {
  return key === 'rank' || key === 'rvol_5d' ? 'asc' : 'desc'
}

export function dollars(value: number | null | undefined): string {
  if (value == null) return '—'
  return value >= 1e9 ? `${(value / 1e9).toFixed(1)}B` : `${(value / 1e6).toFixed(0)}M`
}

export function formatVolatilityPct(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(value)) return '—'
  return `${value.toFixed(1)}%`
}

export function formatAtrDollars(
  atr14Pct: number | null | undefined,
  close: number | null | undefined,
): string | null {
  if (atr14Pct == null || close == null || !Number.isFinite(atr14Pct) || !Number.isFinite(close) || close <= 0) {
    return null
  }
  return `$${((atr14Pct * close) / 100).toFixed(2)}`
}

export function parseScopeParam(raw: string | null): ScopeFilter {
  if (raw === 'strong' || raw === 'strong_xl') return 'strong'
  if (raw === 'strong_themes') return 'strong_themes'
  if (raw === 'strong_any') return 'strong_any'
  return 'all'
}

export function parseMinAdvParam(raw: string | null): number {
  if (raw == null || raw.trim() === '') return DEFAULT_MIN_ADV
  const parsed = Number(raw)
  if (!Number.isFinite(parsed) || parsed < 0) return DEFAULT_MIN_ADV
  return parsed
}

export function parseMinAdr20Param(raw: string | null): number {
  if (raw == null || raw.trim() === '') return 0
  const parsed = Number(raw)
  if (!Number.isFinite(parsed) || parsed < 0 || parsed > MAX_MIN_ADR20_PCT) return 0
  return parsed
}

export function parseOptionalBoundParam(
  raw: string | null,
  minExclusive: number | null,
  minInclusive: number | null,
  maxInclusive: number,
): number | null {
  if (raw == null || raw.trim() === '') return null
  const parsed = Number(raw)
  if (!Number.isFinite(parsed)) return null
  if (minExclusive != null && parsed <= minExclusive) return null
  if (minInclusive != null && parsed < minInclusive) return null
  if (parsed > maxInclusive) return null
  return parsed
}

export function parseOptionalPositiveIntParam(raw: string | null): number | null {
  if (raw == null || raw.trim() === '') return null
  const parsed = Number(raw)
  if (!Number.isInteger(parsed) || parsed < 1) return null
  return parsed
}

export function parseWeeklyViewParam(raw: string | null): WeeklyViewFilter {
  if (raw === 'new_entrant' || raw === 'sustained_leader') return raw
  return 'all'
}

export function matchesWeeklyView(c: MomentumCandidate, filter: WeeklyViewFilter): boolean {
  if (filter === 'all') return true
  return c.weekly_status === filter
}

export function detectMomentumPreset(
  scope: ScopeFilter,
  minAvgDollarVolume: number,
  minAdr20Pct: number,
  v5?: {
    minMarketCap: number | null
    maxAnnVol: number | null
    maxSingleDayGapPct: number | null
    maxAtrPct: number | null
    minTtmRevenue: number | null
    requirePositiveOcf: boolean
    perSectorCap: number | null
  },
): PresetId | null {
  const hasAnyV5 =
    v5 != null &&
    (v5.minMarketCap != null ||
      v5.maxAnnVol != null ||
      v5.maxSingleDayGapPct != null ||
      v5.maxAtrPct != null ||
      v5.minTtmRevenue != null ||
      v5.requirePositiveOcf ||
      v5.perSectorCap != null)

  if (!hasAnyV5 && scope === 'all' && minAvgDollarVolume === DEFAULT_MIN_ADV && minAdr20Pct === 0) {
    return 'default'
  }
  if (
    !hasAnyV5 &&
    scope === 'strong_any' &&
    minAvgDollarVolume === SWING_PRESET_MIN_ADV &&
    Math.abs(minAdr20Pct - SWING_PRESET_MIN_ADR20_PCT) < 1e-9
  ) {
    return 'high_atr_swing'
  }
  if (
    v5 != null &&
    scope === 'all' &&
    minAvgDollarVolume === INST_PRESET_MIN_ADV &&
    minAdr20Pct === 0 &&
    v5.minMarketCap == null &&
    v5.minTtmRevenue == null &&
    !v5.requirePositiveOcf &&
    v5.maxAnnVol === INST_PRESET_MAX_ANN_VOL &&
    v5.maxSingleDayGapPct === INST_PRESET_MAX_GAP_PCT &&
    v5.maxAtrPct === INST_PRESET_MAX_ATR_PCT &&
    v5.perSectorCap === INST_PRESET_PER_SECTOR_CAP
  ) {
    return 'institutional_v5'
  }
  return null
}

export function matchesScope(c: MomentumCandidate, scope: ScopeFilter): boolean {
  switch (scope) {
    case 'all':
      return true
    case 'strong':
      return c.in_strong_xl
    case 'strong_themes':
      return c.in_strong_theme
    case 'strong_any':
      return c.in_strong_sector
  }
}

/** Exact mirror of backend `domain.momentum._matches_adr`. */
export function matchesMinAdr(c: MomentumCandidate, minAdr20Pct: number): boolean {
  if (minAdr20Pct <= 0) return true
  return c.adr20_pct != null && Number.isFinite(c.adr20_pct) && c.adr20_pct >= minAdr20Pct
}

export function signedZ(value: number | null | undefined): string {
  if (value == null) return '—'
  return `${value >= 0 ? '+' : ''}${value.toFixed(2)}`
}

export function shortSignedZ(value: number | null | undefined): string {
  if (value == null) return '—'
  return `${value >= 0 ? '+' : ''}${value.toFixed(1)}`
}

export function zTone(value: number | null | undefined): string {
  if (value == null) return 'text-muted-foreground'
  if (value >= 0.5) return 'text-emerald-700'
  if (value <= -0.5) return 'text-red-600'
  return 'text-foreground'
}

export function zHeatBlock(value: number | null | undefined): { heightClass: string; colorClass: string } | null {
  if (value == null) return null
  if (value >= 1.5) return { heightClass: 'h-4', colorClass: 'bg-emerald-600' }
  if (value >= 0.5) return { heightClass: 'h-3', colorClass: 'bg-emerald-500/80' }
  if (value > -0.5) return { heightClass: 'h-2', colorClass: 'bg-neutral-400' }
  if (value > -1.5) return { heightClass: 'h-1.5', colorClass: 'bg-amber-500/80' }
  return { heightClass: 'h-1', colorClass: 'bg-red-500/80' }
}

export function deltaText(value: number | null | undefined): string {
  if (value == null) return '—'
  if (value > 0) return `+${value}`
  return String(value)
}

export function compactDelta(value: number | null | undefined): string {
  if (value == null || value === 0) return '—'
  return value > 0 ? `▲${value}` : `▼${Math.abs(value)}`
}

export function deltaTone(value: number | null | undefined): string {
  if (value == null || value === 0) return 'text-muted-foreground'
  return value > 0 ? 'text-emerald-700 font-medium' : 'text-red-600'
}

export function r2Tone(value: number | null | undefined): string {
  if (value == null) return 'text-muted-foreground'
  if (value >= 0.75) return 'text-emerald-700 font-medium'
  if (value >= 0.5) return 'text-amber-700'
  return 'text-muted-foreground'
}

export function pctFromMa(close: number | null | undefined, ma: number | null | undefined): number | null {
  if (close == null || ma == null || ma <= 0) return null
  return ((close - ma) / ma) * 100
}

export function clampPercentile(pct: number): number {
  return Math.min(100, Math.max(0, pct))
}

export function topPercentRank(momentumRankPct: number): number {
  const clamped = clampPercentile(momentumRankPct)
  return Math.max(1, Math.ceil(100 - clamped))
}

export function isVolumeContracting(rvol5d: number | null | undefined, maxPullbackRvol: number): boolean {
  return rvol5d != null && rvol5d <= maxPullbackRvol
}

export function matchesTrend(c: MomentumCandidate, filter: TrendFilter): boolean {
  if (filter === 'uptrend') return c.trend_state === '多头'
  if (filter === 'above_ema50') return c.trend_state !== '破位'
  return true
}

function sortValue(c: MomentumCandidate, key: SortKey): number | null {
  switch (key) {
    case 'rank':
      return c.rank
    case 'rank_change_1d':
      return c.rank_change_1d
    case 'rank_change_5d':
      return c.rank_change_5d
    case 'streak_days':
      return c.streak_days
    case 'score':
      return c.score
    case 'r2_126d':
      return c.r2_126d
    case 'z_63d':
      return c.z_63d
    case 'z_126d':
      return c.z_126d
    case 'z_252d':
      return c.z_252d
    case 'adr20_pct':
      return c.adr20_pct
    case 'atr14_pct':
      return c.atr14_pct
    case 'pullback_pct':
      return c.pullback_pct
    case 'rvol_5d':
      return c.rvol_5d
    case 'avg_dollar_volume_20d':
      return c.avg_dollar_volume_20d
  }
}

export function compareRows(a: MomentumCandidate, b: MomentumCandidate, key: SortKey, dir: SortDir): number {
  const va = sortValue(a, key)
  const vb = sortValue(b, key)
  if (va == null && vb == null) return a.rank - b.rank
  if (va == null) return 1
  if (vb == null) return -1
  if (va === vb) return a.rank - b.rank
  return dir === 'asc' ? va - vb : vb - va
}
