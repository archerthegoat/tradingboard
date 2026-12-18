import type { SectorRow } from '@/api/queries'
import type { ObsidianBadgeTone } from '@/components/Primitives'

/**
 * Frontend-only display abbreviations for the 9 custom sector baskets.
 *
 * Canonical API / CLI / URL / SQLite symbols (`QUANTUM`, `CYBERSEC`, `AIPOWER`, `ORBITAL`,
 * `RETAIL`, `SERV`, `OPTX`, `MEM`, `AIDC`) remain unchanged everywhere in data contracts,
 * URL parameters, hover tooltips, and drawer headers. Real tradable ETFs (`SMH`, `IGV`,
 * `XLK`, ...) always render their ticker code.
 */
export const BASKET_SHORT_NAME: Readonly<Record<string, string>> = {
  QUANTUM: '量子',
  CYBERSEC: '网安',
  AIPOWER: 'AI电力',
  ORBITAL: '航天',
  RETAIL: '零售',
  SERV: '服务器',
  OPTX: '光通信',
  MEM: '存储',
  AIDC: 'AI云',
}

export function basketShortName(symbol: string): string | null {
  return BASKET_SHORT_NAME[symbol.toUpperCase()] ?? null
}

/** Compact label for RRG trail heads: 2-3 char Chinese short name for custom baskets, ticker for real ETFs. */
export function formatRrgLabel(symbol: string): string {
  return basketShortName(symbol) ?? symbol
}

/** Full canonical tooltip text preserving both symbol and full label. */
export function formatBasketTooltip(symbol: string, label: string): string {
  return `${symbol} · ${label}（自建篮子）`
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
    tone: 'warn',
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
  row: Pick<SectorRow, 'weighting_mode' | 'large_net' | 'large_net_5d' | 'flow_coverage' | 'flow_coverage_pct'>,
): FlowSourceBadge {
  if (row.weighting_mode === 'etf') {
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
