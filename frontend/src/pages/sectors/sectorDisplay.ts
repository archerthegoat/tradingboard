import type { SectorDetail, SectorRow } from '@/api/queries'
import type { ObsidianBadgeTone } from '@/components/Primitives'

export type SectorAssetClass = 'etf' | 'basket'
export type HoldingsSource = SectorDetail['holdings_source']

/** Non-tradable market indices that should not expose a QuickFact ticker button. */
export const NON_TRADABLE_INDEX_SYMBOLS: ReadonlySet<string> = new Set([
  'DJI',
  'SPX',
  'NDX',
  'RUT',
  'VIX',
  'MOVE',
  'DXY',
])

/** Safely derive compact short display label from backend `short_label ?? label ?? symbol`. */
export function resolveShortLabel(row: {
  symbol: string
  label?: string | null
  short_label?: string | null
}): string {
  return row.short_label?.trim() || row.label?.trim() || row.symbol
}

/**
 * Compact label for RRG trail heads & scatter bubbles:
 * uses backend `short_label` when supplied (custom baskets), basket `label` fallback,
 * and preserves ticker code for real tradable ETFs.
 */
export function formatRrgLabel(
  symbol: string,
  meta?: { short_label?: string | null; label?: string | null; asset_class?: SectorAssetClass | null },
): string {
  const short = meta?.short_label?.trim()
  if (short) return short
  if (meta?.asset_class === 'basket' && meta?.label?.trim()) {
    return meta.label.trim()
  }
  return symbol
}

/** Full canonical tooltip text preserving both symbol and full label. */
export function formatBasketTooltip(symbol: string, label: string): string {
  return `${symbol} · ${label}（自建篮子）`
}

/** Safely resolve 2-class taxonomy (`etf` vs `basket`) even for minimal legacy test fixtures. */
export function resolveAssetClass(row: {
  symbol: string
  asset_class?: SectorAssetClass | null
  weighting_mode?: string | null
  short_label?: string | null
}): SectorAssetClass {
  if (row.asset_class === 'etf' || row.asset_class === 'basket') {
    return row.asset_class
  }
  if (row.weighting_mode && row.weighting_mode !== 'etf') {
    return 'basket'
  }
  if (row.short_label?.trim()) {
    return 'basket'
  }
  return 'etf'
}

/** True only for real tradable ETFs (excludes custom synthetic baskets and non-tradable indices like DJI). */
export function isQuickFactEligible(symbol: string, assetClass?: SectorAssetClass | null): boolean {
  const code = symbol.trim().toUpperCase()
  if (!code) return false
  if (assetClass === 'basket') return false
  if (NON_TRADABLE_INDEX_SYMBOLS.has(code)) return false
  return true
}

export type SectorDualIdentity = {
  /** Compact display name derived from `short_label ?? label ?? symbol` */
  name: string
  /** Full backend label (e.g. "服务器与液冷", "NeoCloud", "半导体") */
  fullLabel: string
  /** Canonical uppercase ticker/basket code (e.g. "SERV", "SMH", "AIDC", "XLK") */
  code: string
  /** Unified dual identity string: "服务器 · SERV", "半导体 · SMH", "科技 · XLK" */
  dual: string
  /** Extra full label when distinct from compact name and code */
  extraSubtitle: string | null
}

/**
 * Unified Dual Identity formatter used consistently across Ranking Table, RRG tooltips,
 * Scatter tooltips, Capital Flow rows, and SectorDrawer headers.
 */
export function formatSectorIdentity(
  symbol: string,
  label?: string | null,
  shortLabel?: string | null,
): SectorDualIdentity {
  const code = symbol.trim().toUpperCase()
  const shortZh = shortLabel?.trim() || null
  const fullLabel = label?.trim() || ''
  const name = shortZh ?? (fullLabel || code)
  const dual = name !== code ? `${name} · ${code}` : code
  const extraSubtitle = fullLabel && fullLabel !== name && fullLabel !== code ? fullLabel : null
  return {
    name,
    fullLabel: fullLabel || name,
    code,
    dual,
    extraSubtitle,
  }
}

export type AssetClassBadge = {
  label: string
  compactLabel: 'ETF' | '篮子'
  tone: ObsidianBadgeTone
  title: string
}

export function describeAssetClassBadge(assetClass: SectorAssetClass): AssetClassBadge {
  if (assetClass === 'basket') {
    return {
      label: '自建篮子',
      compactLabel: '篮子',
      tone: 'neutral',
      title: '主题精选自建篮子（按成分市值上限加权或等权回退合成，非实盘 ETF）',
    }
  }
  return {
    label: '官方 ETF',
    compactLabel: 'ETF',
    tone: 'info',
    title: '实盘可交易官方行业 / 宽基 ETF',
  }
}

const HOLDINGS_SOURCE_LABEL: Readonly<Record<HoldingsSource, string>> = {
  ssga_xlsx: 'SSGA 官方',
  sec_nport: 'SEC N-PORT',
  ishares_csv: 'iShares 官方',
  custom_basket: '自建篮子',
  curated_proxy: 'SP500 代理成分',
  legacy_snapshot: '历史快照',
  unavailable: '持仓暂缺',
}

export type HoldingsHeaderSummary = {
  primaryText: string
  sourceLabel: string
  incompleteBadge: string | null
  mcapFallbackBadge: string | null
}

/** Honest source & coverage summary strip for SectorDrawer header. */
export function describeHoldingsHeader(
  detail: Pick<
    SectorDetail,
    | 'asset_class'
    | 'holdings'
    | 'holdings_source'
    | 'holdings_mode'
    | 'holdings_total_count'
    | 'holdings_weight_sum_pct'
    | 'holdings_as_of'
    | 'weighting_mode'
    | 'coverage_status'
    | 'data_incomplete'
    | 'bar_coverage_pct'
  >,
): HoldingsHeaderSummary {
  const assetClass = resolveAssetClass({
    symbol: '',
    asset_class: detail.asset_class,
    weighting_mode: detail.weighting_mode,
  })
  const count = detail.holdings_total_count > 0 ? detail.holdings_total_count : detail.holdings.length
  const sourceLabel = HOLDINGS_SOURCE_LABEL[detail.holdings_source] ?? '未知来源'

  const parts: string[] = []
  if (assetClass === 'basket' || detail.holdings_mode === 'custom_basket') {
    parts.push('自建篮子')
    if (count > 0) parts.push(`${count}只`)
    parts.push(detail.weighting_mode === 'capped_cw' ? 'Capped-CW' : '等权回退')
    if (detail.bar_coverage_pct != null && Number.isFinite(detail.bar_coverage_pct)) {
      parts.push(`K线覆盖 ${detail.bar_coverage_pct.toFixed(0)}%`)
    }
  } else {
    const kindLabel = detail.holdings_mode === 'curated_proxy' ? '代理成分' : '官方持仓'
    parts.push(kindLabel)
    if (count > 0) parts.push(`${count}只`)
    const sourceWithDate = detail.holdings_as_of ? `${sourceLabel} ${detail.holdings_as_of}` : sourceLabel
    parts.push(sourceWithDate)
    if (detail.holdings_weight_sum_pct > 0) {
      parts.push(`覆盖 ${detail.holdings_weight_sum_pct.toFixed(1)}%`)
    }
  }

  const incompleteBadge = detail.data_incomplete
    ? `覆盖 ${detail.bar_coverage_pct != null && Number.isFinite(detail.bar_coverage_pct) ? `${Math.round(detail.bar_coverage_pct)}%` : '—'}`
    : null

  const mcapFallbackBadge =
    !detail.data_incomplete && detail.coverage_status === 'partial_mcap_fallback'
      ? '部分市值回退等权'
      : null

  return {
    primaryText: parts.join(' · '),
    sourceLabel,
    incompleteBadge,
    mcapFallbackBadge,
  }
}

export type FlowRegimeKey = SectorRow['flow_regime']

export type FlowRegimeMeta = {
  key: FlowRegimeKey
  label: string
  badge: string
  shortTag: string
  tone: ObsidianBadgeTone
  desc: string
}

export const FLOW_REGIME_META: Readonly<Record<FlowRegimeKey, FlowRegimeMeta>> = {
  sustained_inflow: {
    key: 'sustained_inflow',
    label: '持续流入',
    badge: '持续流入 1D+5D+',
    shortTag: '1D+5D+',
    tone: 'pos',
    desc: '当日与近 5 日大单同步净流入，盘口承接形成共振',
  },
  short_bounce: {
    key: 'short_bounce',
    label: '短线回流',
    badge: '短线回流 1D+5D−',
    shortTag: '1D+5D−',
    tone: 'info',
    desc: '当日大单翻正回流，但 5 日累计仍为净流出，观察持续性',
  },
  distribution: {
    key: 'distribution',
    label: '高位派发',
    badge: '高位派发 1D−5D+',
    shortTag: '1D−5D+',
    tone: 'neg',
    desc: '5 日累计仍为净流入但当日大单转负，留意逢高兑现',
  },
  sustained_outflow: {
    key: 'sustained_outflow',
    label: '持续流出',
    badge: '持续流出 1D−5D−',
    shortTag: '1D−5D−',
    tone: 'neg',
    desc: '当日与近 5 日大单同步净流出，主动抛压延续',
  },
  unavailable: {
    key: 'unavailable',
    label: '暂无大单',
    badge: '暂无大单',
    shortTag: '无快照',
    tone: 'stale',
    desc: '缺少当日或 5 日有效大单快照（遵循零补零原则，不外推）',
  },
}

/** Resolve decoupled 1D vs 5D flow regime strictly matching backend `_classify_flow_regime`. */
export function resolveFlowRegime(
  row: Pick<SectorRow, 'large_net' | 'large_net_5d'> & { flow_regime?: FlowRegimeKey | null },
): FlowRegimeKey {
  if (
    row.flow_regime === 'sustained_inflow' ||
    row.flow_regime === 'short_bounce' ||
    row.flow_regime === 'distribution' ||
    row.flow_regime === 'sustained_outflow'
  ) {
    return row.flow_regime
  }
  const d1 = row.large_net
  const d5 = row.large_net_5d
  if (
    typeof d1 !== 'number' ||
    typeof d5 !== 'number' ||
    !Number.isFinite(d1) ||
    !Number.isFinite(d5) ||
    (d1 === 0 && d5 === 0)
  ) {
    return 'unavailable'
  }
  if ((d1 > 0 && d5 >= 0) || (d1 >= 0 && d5 > 0)) return 'sustained_inflow'
  if (d1 > 0 && d5 < 0) return 'short_bounce'
  if (d1 < 0 && d5 > 0) return 'distribution'
  return 'sustained_outflow'
}

export function isSignificantOutflow(largeNetPctDv: number | null | undefined): boolean {
  return typeof largeNetPctDv === 'number' && Number.isFinite(largeNetPctDv) && largeNetPctDv <= -1.0
}

export function isCoverageIncomplete(row: {
  data_incomplete?: boolean | null
  bar_coverage_pct?: number | null
}): boolean {
  return Boolean(
    row.data_incomplete ||
      (typeof row.bar_coverage_pct === 'number' && Number.isFinite(row.bar_coverage_pct) && row.bar_coverage_pct < 70),
  )
}

export function parseFlowCoveragePct(
  row: Pick<SectorRow, 'flow_coverage' | 'flow_coverage_pct'>,
): number | null {
  if (typeof row.flow_coverage_pct === 'number' && Number.isFinite(row.flow_coverage_pct)) {
    return Math.max(0, Math.min(100, row.flow_coverage_pct))
  }
  if (row.flow_coverage && row.flow_coverage.includes('/')) {
    const [numStr, denStr] = row.flow_coverage.split('/', 2)
    const num = Number.parseInt(numStr ?? '', 10)
    const den = Number.parseInt(denStr ?? '', 10)
    if (Number.isFinite(num) && Number.isFinite(den) && den > 0) {
      return Math.round(Math.max(0, Math.min(100, (100 * num) / den)) * 10) / 10
    }
  }
  return null
}

export type FlowSourceBadge = {
  label: string
  tone: ObsidianBadgeTone
  title: string
}

/** Honest source & coverage badge: real ETF block flow vs custom basket constituent coverage %. */
export function describeFlowSource(
  row: Pick<SectorRow, 'weighting_mode' | 'large_net' | 'large_net_5d' | 'flow_coverage' | 'flow_coverage_pct'> & {
    asset_class?: SectorAssetClass | null
  },
): FlowSourceBadge {
  const isEtf = row.asset_class === 'etf' || (!row.asset_class && (row.weighting_mode === 'etf' || !row.weighting_mode))
  if (isEtf) {
    const hasAny =
      (typeof row.large_net === 'number' && Number.isFinite(row.large_net)) ||
      (typeof row.large_net_5d === 'number' && Number.isFinite(row.large_net_5d))
    return hasAny
      ? {
          label: 'ETF 实盘大单',
          tone: 'info',
          title: '直接采集该实盘 ETF 长桥盘中大单流向代理（非一级市场官方申赎）',
        }
      : {
          label: 'ETF 暂无快照',
          tone: 'stale',
          title: '当前未采集到该 ETF 的盘中大单快照（不补零）',
        }
  }

  const pct = parseFlowCoveragePct(row)
  if (pct != null) {
    const tone: ObsidianBadgeTone = pct >= 70 ? 'pos' : pct > 0 ? 'warn' : 'stale'
    const ratioSuffix = row.flow_coverage ? ` (${row.flow_coverage})` : ''
    return {
      label: `篮子覆盖率 ${Math.round(pct)}%${ratioSuffix}`,
      tone,
      title: `自建篮子按成分聚合长桥盘中大单，当前快照覆盖率 ${pct.toFixed(1)}%${ratioSuffix}`,
    }
  }

  return {
    label: '篮子覆盖率 0%',
    tone: 'stale',
    title: '自建篮子成分暂无可用长桥盘中大单快照（不补零）',
  }
}

export type P3SectorStatus = 'hold' | 'enter' | 'exit' | 'cash'

export const P3_STATUS_META: Record<
  P3SectorStatus,
  { label: string; shortTag: string; tone: ObsidianBadgeTone; stroke: string; text: string }
> = {
  hold: { label: '持有', shortTag: '持', tone: 'pos', stroke: '#047857', text: '#047857' },
  enter: { label: '待入', shortTag: '入', tone: 'info', stroke: '#0369A1', text: '#0369A1' },
  exit: { label: '待出', shortTag: '出', tone: 'warn', stroke: '#B45309', text: '#B45309' },
  cash: { label: '趋势现金', shortTag: '现', tone: 'neutral', stroke: '#64748B', text: '#475569' },
}

export function normalizeP3OverlayStatus(raw: string | null | undefined): P3SectorStatus | null {
  if (!raw) return null
  const key = raw.trim().toLowerCase()
  if (key === 'held' || key === 'hold') return 'hold'
  if (key === 'entering' || key === 'enter') return 'enter'
  if (key === 'exiting' || key === 'exit') return 'exit'
  if (key === 'blocked_by_trend' || key === 'cash' || key === 'defensive') return 'cash'
  return null
}
