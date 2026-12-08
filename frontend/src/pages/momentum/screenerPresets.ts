import type { MomentumCandidate, MomentumServerFilters } from '@/api/queries'

export type PresetKey = 'quality_momentum' | 'pullback_setup' | 'garp' | 'custom'
export type ColumnViewKey = 'momentum' | 'profitability' | 'valuation' | 'risk'
export type ScreenerSortDir = 'asc' | 'desc'

export type ScreenerSortKey =
  | 'rank'
  | 'close'
  | 'rel_1m'
  | 'pullback_pct'
  | 'market_cap'
  | 'ttm_revenue'
  | 'revenue_yoy_pct'
  | 'gross_margin_pct'
  | 'ttm_net_income'
  | 'ttm_pe'
  | 'ttm_ps'
  | 'ttm_fcf_yield_pct'
  | 'ann_vol_63d'
  | 'atr14_pct'
  | 'max_single_day_gap_126d'
  | 'avg_dollar_volume_20d'
  | 'days_to_earnings'

export type ScreenerFilterValues = {
  minMarketCap: number | null
  requirePositiveNetIncome: boolean
  requirePositiveOcf: boolean
  onlyPullback: boolean
  minRevenueYoyPct: number | null
  minGrossMarginPct: number | null
  maxTtmPe: number | null
}

export type ScreenerPresetDef = {
  key: Exclude<PresetKey, 'custom'>
  label: string
  description: string
  defaultView: ColumnViewKey
  defaultSort: ScreenerSortKey
  defaultSortDir: ScreenerSortDir
  filters: ScreenerFilterValues
}

export const SCREENER_PRESETS: readonly ScreenerPresetDef[] = [
  {
    key: 'quality_momentum',
    label: '大盘盈利动量',
    description: '市值 ≥$10B、TTM 净利 > 0、OCF > 0、日均额 ≥$20M、股价 ≥$10',
    defaultView: 'momentum',
    defaultSort: 'rank',
    defaultSortDir: 'asc',
    filters: {
      minMarketCap: 10_000_000_000,
      requirePositiveNetIncome: true,
      requirePositiveOcf: true,
      onlyPullback: false,
      minRevenueYoyPct: null,
      minGrossMarginPct: null,
      maxTtmPe: null,
    },
  },
  {
    key: 'pullback_setup',
    label: '强趋势缩量回踩',
    description: '大盘盈利底线 + Stage-2 多头趋势 + 2%–10% 缩量回踩均线',
    defaultView: 'momentum',
    defaultSort: 'pullback_pct',
    defaultSortDir: 'desc',
    filters: {
      minMarketCap: 10_000_000_000,
      requirePositiveNetIncome: true,
      requirePositiveOcf: true,
      onlyPullback: true,
      minRevenueYoyPct: null,
      minGrossMarginPct: null,
      maxTtmPe: null,
    },
  },
  {
    key: 'garp',
    label: '盈利成长·合理估值 GARP',
    description: '大盘盈利底线 + 营收 YoY ≥10% + 毛利率 ≥40% + TTM PE ≤35×',
    defaultView: 'valuation',
    defaultSort: 'ttm_pe',
    defaultSortDir: 'asc',
    filters: {
      minMarketCap: 10_000_000_000,
      requirePositiveNetIncome: true,
      requirePositiveOcf: true,
      onlyPullback: false,
      minRevenueYoyPct: 10,
      minGrossMarginPct: 40,
      maxTtmPe: 35,
    },
  },
] as const

export const PRICE_ONLY_FILTERS: ScreenerFilterValues = {
  minMarketCap: null,
  requirePositiveNetIncome: false,
  requirePositiveOcf: false,
  onlyPullback: false,
  minRevenueYoyPct: null,
  minGrossMarginPct: null,
  maxTtmPe: null,
}

export const COLUMN_VIEWS: readonly { value: ColumnViewKey; label: string }[] = [
  { value: 'momentum', label: '动量与趋势' },
  { value: 'profitability', label: '盈利与成长' },
  { value: 'valuation', label: '估值倍数' },
  { value: 'risk', label: '风险与量能' },
]

export const MCAP_OPTIONS: readonly { value: string; label: string; raw: number | null }[] = [
  { value: '', label: '不限', raw: null },
  { value: '10', label: '≥ $10B', raw: 10_000_000_000 },
  { value: '50', label: '≥ $50B', raw: 50_000_000_000 },
  { value: '100', label: '≥ $100B', raw: 100_000_000_000 },
]

export const REV_YOY_OPTIONS: readonly { value: string; label: string; raw: number | null }[] = [
  { value: '', label: '不限', raw: null },
  { value: '10', label: '≥ 10%', raw: 10 },
  { value: '20', label: '≥ 20%', raw: 20 },
  { value: '30', label: '≥ 30%', raw: 30 },
]

export const GROSS_MARGIN_OPTIONS: readonly { value: string; label: string; raw: number | null }[] = [
  { value: '', label: '不限', raw: null },
  { value: '30', label: '≥ 30%', raw: 30 },
  { value: '40', label: '≥ 40%', raw: 40 },
  { value: '60', label: '≥ 60%', raw: 60 },
]

export const MAX_PE_OPTIONS: readonly { value: string; label: string; raw: number | null }[] = [
  { value: '', label: '不限', raw: null },
  { value: '25', label: '≤ 25×', raw: 25 },
  { value: '35', label: '≤ 35×', raw: 35 },
  { value: '50', label: '≤ 50×', raw: 50 },
]

export type ScreenerUrlState = {
  preset: PresetKey
  view: ColumnViewKey
  filters: ScreenerFilterValues
  sector: string
  search: string
  inspectSymbol: string | null
  onlyWeeklyNew: boolean
}

export function getPresetDef(key: Exclude<PresetKey, 'custom'>): ScreenerPresetDef {
  return SCREENER_PRESETS.find((p) => p.key === key) ?? SCREENER_PRESETS[0]!
}

export function filtersEqual(a: ScreenerFilterValues, b: ScreenerFilterValues): boolean {
  return (
    a.minMarketCap === b.minMarketCap &&
    a.requirePositiveNetIncome === b.requirePositiveNetIncome &&
    a.requirePositiveOcf === b.requirePositiveOcf &&
    a.onlyPullback === b.onlyPullback &&
    a.minRevenueYoyPct === b.minRevenueYoyPct &&
    a.minGrossMarginPct === b.minGrossMarginPct &&
    a.maxTtmPe === b.maxTtmPe
  )
}

export function inferPresetKey(filters: ScreenerFilterValues): PresetKey {
  for (const preset of SCREENER_PRESETS) {
    if (filtersEqual(filters, preset.filters)) return preset.key
  }
  return 'custom'
}

export function hasFundamentalGate(filters: ScreenerFilterValues): boolean {
  return (
    filters.minMarketCap != null ||
    filters.requirePositiveNetIncome ||
    filters.requirePositiveOcf ||
    filters.minRevenueYoyPct != null ||
    filters.minGrossMarginPct != null ||
    filters.maxTtmPe != null
  )
}

function parseOptionalNumber(raw: string | null): number | null {
  if (!raw || !raw.trim()) return null
  const num = Number(raw)
  return Number.isFinite(num) ? num : null
}

function parseBoolParam(raw: string | null, fallback: boolean): boolean {
  if (raw === '1' || raw === 'true') return true
  if (raw === '0' || raw === 'false') return false
  return fallback
}

function parseColumnView(raw: string | null, fallback: ColumnViewKey): ColumnViewKey {
  if (raw === 'momentum' || raw === 'profitability' || raw === 'valuation' || raw === 'risk') {
    return raw
  }
  return fallback
}

export function parseScreenerUrl(searchParams: URLSearchParams): ScreenerUrlState {
  const rawPreset = searchParams.get('preset')
  const rawSymbol = (searchParams.get('symbol') ?? '').trim().toUpperCase()
  const rawInspect = (searchParams.get('inspect') ?? '').trim().toUpperCase()
  const rawSector = (searchParams.get('sector') ?? '').trim().toUpperCase()
  const rawQ = (searchParams.get('q') ?? '').trim()
  const rawOnlyNew = searchParams.get('new') === '1'

  const hasExplicitFilterParams =
    searchParams.has('mcap') ||
    searchParams.has('pos_ni') ||
    searchParams.has('pos_ocf') ||
    searchParams.has('pullback') ||
    searchParams.has('rev_yoy') ||
    searchParams.has('gm') ||
    searchParams.has('pe')

  // Deep link `/screener?symbol=NVDA` without explicit preset opens unfiltered custom so the stock is always findable.
  if (!rawPreset && !hasExplicitFilterParams && rawSymbol) {
    return {
      preset: 'custom',
      view: parseColumnView(searchParams.get('view'), 'momentum'),
      filters: { ...PRICE_ONLY_FILTERS },
      sector: rawSector,
      search: rawQ || rawSymbol,
      inspectSymbol: rawInspect || rawSymbol,
      onlyWeeklyNew: rawOnlyNew,
    }
  }

  const basePresetKey: PresetKey =
    rawPreset === 'pullback_setup' || rawPreset === 'garp' || rawPreset === 'custom'
      ? rawPreset
      : rawPreset === 'quality_momentum'
        ? 'quality_momentum'
        : hasExplicitFilterParams
          ? 'custom'
          : 'quality_momentum'

  const baseFilters: ScreenerFilterValues =
    basePresetKey === 'custom' ? { ...PRICE_ONLY_FILTERS } : { ...getPresetDef(basePresetKey).filters }
  const defaultView: ColumnViewKey =
    basePresetKey === 'custom' ? 'momentum' : getPresetDef(basePresetKey).defaultView

  const mcapBn = parseOptionalNumber(searchParams.get('mcap'))
  const filters: ScreenerFilterValues = {
    minMarketCap: searchParams.has('mcap')
      ? mcapBn != null && mcapBn > 0
        ? mcapBn * 1_000_000_000
        : null
      : baseFilters.minMarketCap,
    requirePositiveNetIncome: parseBoolParam(searchParams.get('pos_ni'), baseFilters.requirePositiveNetIncome),
    requirePositiveOcf: parseBoolParam(searchParams.get('pos_ocf'), baseFilters.requirePositiveOcf),
    onlyPullback: parseBoolParam(searchParams.get('pullback'), baseFilters.onlyPullback),
    minRevenueYoyPct: searchParams.has('rev_yoy')
      ? parseOptionalNumber(searchParams.get('rev_yoy'))
      : baseFilters.minRevenueYoyPct,
    minGrossMarginPct: searchParams.has('gm')
      ? parseOptionalNumber(searchParams.get('gm'))
      : baseFilters.minGrossMarginPct,
    maxTtmPe: searchParams.has('pe') ? parseOptionalNumber(searchParams.get('pe')) : baseFilters.maxTtmPe,
  }

  return {
    preset: inferPresetKey(filters),
    view: parseColumnView(searchParams.get('view'), defaultView),
    filters,
    sector: rawSector,
    search: rawQ || rawSymbol,
    inspectSymbol: rawInspect || rawSymbol || null,
    onlyWeeklyNew: rawOnlyNew,
  }
}

export function serializeScreenerUrl(state: ScreenerUrlState): URLSearchParams {
  const params = new URLSearchParams()
  const inferred = inferPresetKey(state.filters)

  if (inferred === 'custom') {
    params.set('preset', 'custom')
    if (state.filters.minMarketCap != null) {
      params.set('mcap', String(Math.round(state.filters.minMarketCap / 1_000_000_000)))
    }
    if (state.filters.requirePositiveNetIncome) params.set('pos_ni', '1')
    if (state.filters.requirePositiveOcf) params.set('pos_ocf', '1')
    if (state.filters.onlyPullback) params.set('pullback', '1')
    if (state.filters.minRevenueYoyPct != null) params.set('rev_yoy', String(state.filters.minRevenueYoyPct))
    if (state.filters.minGrossMarginPct != null) params.set('gm', String(state.filters.minGrossMarginPct))
    if (state.filters.maxTtmPe != null) params.set('pe', String(state.filters.maxTtmPe))
    if (state.view !== 'momentum') params.set('view', state.view)
  } else {
    const def = getPresetDef(inferred)
    if (inferred !== 'quality_momentum') params.set('preset', inferred)
    if (state.view !== def.defaultView) params.set('view', state.view)
  }

  if (state.sector) params.set('sector', state.sector)
  if (state.search.trim()) params.set('q', state.search.trim())
  if (state.inspectSymbol) params.set('inspect', state.inspectSymbol)
  if (state.onlyWeeklyNew) params.set('new', '1')
  return params
}

export function toServerFilters(filters: ScreenerFilterValues): MomentumServerFilters {
  return {
    minMarketCap: filters.minMarketCap,
    requirePositiveNetIncome: filters.requirePositiveNetIncome,
    requirePositiveOcf: filters.requirePositiveOcf,
    onlyPullback: filters.onlyPullback,
    minRevenueYoyPct: filters.minRevenueYoyPct,
    minGrossMarginPct: filters.minGrossMarginPct,
    maxTtmPe: filters.maxTtmPe,
  }
}

export function defaultScreenerSortDir(key: ScreenerSortKey): ScreenerSortDir {
  switch (key) {
    case 'rank':
    case 'ttm_pe':
    case 'ttm_ps':
    case 'ann_vol_63d':
    case 'atr14_pct':
    case 'days_to_earnings':
      return 'asc'
    default:
      return 'desc'
  }
}

function numericSortValue(row: MomentumCandidate, key: ScreenerSortKey): number | null {
  switch (key) {
    case 'rank':
      return row.rank
    case 'close':
      return row.close
    case 'rel_1m':
      return row.rel_1m
    case 'pullback_pct':
      return row.pullback_pct
    case 'market_cap':
      return row.market_cap ?? null
    case 'ttm_revenue':
      return row.ttm_revenue ?? null
    case 'revenue_yoy_pct':
      return row.revenue_yoy_pct ?? null
    case 'gross_margin_pct':
      return row.gross_margin_pct ?? null
    case 'ttm_net_income':
      return row.ttm_net_income ?? null
    case 'ttm_pe':
      return row.ttm_pe ?? null
    case 'ttm_ps':
      return row.ttm_ps ?? null
    case 'ttm_fcf_yield_pct':
      return row.ttm_fcf_yield_pct ?? null
    case 'ann_vol_63d':
      return row.ann_vol_63d ?? null
    case 'atr14_pct':
      return row.atr14_pct ?? null
    case 'max_single_day_gap_126d':
      return row.max_single_day_gap_126d ?? null
    case 'avg_dollar_volume_20d':
      return row.avg_dollar_volume_20d ?? null
    case 'days_to_earnings':
      return row.days_to_earnings ?? null
  }
}

export function compareScreenerRows(
  a: MomentumCandidate,
  b: MomentumCandidate,
  key: ScreenerSortKey,
  dir: ScreenerSortDir,
): number {
  const va = numericSortValue(a, key)
  const vb = numericSortValue(b, key)
  if (va == null && vb == null) return a.rank - b.rank
  if (va == null) return 1
  if (vb == null) return -1
  if (va === vb) return a.rank - b.rank
  return dir === 'asc' ? va - vb : vb - va
}

export function fmtCompactUsd(val: number | null | undefined): string {
  if (val == null || !Number.isFinite(val)) return '—'
  const sign = val < 0 ? '-' : ''
  const abs = Math.abs(val)
  if (abs >= 1e12) return `${sign}$${(abs / 1e12).toFixed(2)}T`
  if (abs >= 1e9) return `${sign}$${(abs / 1e9).toFixed(abs >= 100e9 ? 1 : 2)}B`
  if (abs >= 1e6) return `${sign}$${(abs / 1e6).toFixed(1)}M`
  return `${sign}$${Math.round(abs).toLocaleString('en-US')}`
}

export function fmtSignedPct(val: number | null | undefined, digits = 1): string {
  if (val == null || !Number.isFinite(val)) return '—'
  return `${val > 0 ? '+' : ''}${val.toFixed(digits)}%`
}

export function fmtPlainPct(val: number | null | undefined, digits = 1): string {
  if (val == null || !Number.isFinite(val)) return '—'
  return `${val.toFixed(digits)}%`
}

export function fmtMultiple(val: number | null | undefined, digits = 1): string {
  if (val == null || !Number.isFinite(val)) return '—'
  return `${val.toFixed(digits)}×`
}
