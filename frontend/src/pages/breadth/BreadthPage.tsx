import { useQuery } from '@tanstack/react-query'
import type { IRange, Time } from 'lightweight-charts'
import { RotateCcw } from 'lucide-react'
import { useCallback, useMemo, useRef, useState } from 'react'
import {
  type BreadthHistoryPoint,
  type BreadthScreen,
  breadthQuery,
  type StructureRatio,
} from '@/api/queries'
import { useReportAiContext } from '@/components/AiWorkspaceContext'
import { AmbientSparklineSvg } from '@/components/charts/AmbientSparklineSvg'
import type { BeaconMarker, VerticalMarkerLine } from '@/components/charts/chartPrimitives'
import { CHART_COLORS } from '@/components/charts/chartTheme'
import {
  type ChartReadyHandle,
  type ChartSeriesConfig,
  LightweightChartWrapper,
} from '@/components/charts/LightweightChartWrapper'
import {
  Disclosure,
  MethodologyPopover,
  type ObsidianBadgeTone,
  PageSkeleton,
  Segmented,
  StatusBadge,
} from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { TelemetryPlate } from '@/components/TelemetryPlate'
import {
  CHART_RANGE_OPTIONS,
  CHART_RANGE_STORAGE_KEY,
  type ChartRange,
  filterPointsByRange,
} from '@/lib/chartRange'
import { changeColor, percent } from '@/lib/format'
import { useLocalStorageState } from '@/lib/urlState'
import { cn } from '@/lib/utils'
import { fmtPct, isNum } from '@/pages/market/marketFormat'

type UnifiedRatioRow = StructureRatio & { categoryLabel: string }

const QUICK_RATIO_TICKERS = new Set([
  'RSP',
  'IWM',
  'QQQ',
  'SOXX',
  'SMH',
  'XLY',
  'XLP',
  'XLU',
  'HYG',
  'IEF',
  'TLT',
  'SPY',
  'GLD',
  'CPER',
  'XHB',
  'XLK',
])

type BreadthStateVisual = {
  tone: ObsidianBadgeTone
  badgeText: string
  borderCls: string
  bgCls: string
  dotCls: string
  fallbackLabel: string
  fallbackExplainer: string
  stressed: boolean
}

/**
 * Honest v8.0 3-state breadth color semantics:
 * - `structural_narrowing`: amber (`warn`) — mega-caps pulling index while internals narrow
 * - `breadth_thrust`: emerald (`pos`, NEVER red!) — post-washout broad bullish surge
 * - `capitulation_washout`: cyan (`info`) — panic washout ice-point watch (no bottom-calling slogans)
 * - `short_term_crowded`: neutral — fast near-term participation (NOT a bearish sell signal)
 */
const BREADTH_STATE_VISUAL: Record<BreadthScreen['breadth_state'], BreadthStateVisual> = {
  structural_narrowing: {
    tone: 'warn',
    badgeText: '结构收窄警报',
    borderCls: 'border-warn/35',
    bgCls: 'bg-warn/[0.07]',
    dotCls: 'bg-warn',
    fallbackLabel: '结构收窄（头部集中）',
    fallbackExplainer: '少数权重股硬拉指数、内部广度持续走弱，需防范结构撕裂后的扩散回撤。',
    stressed: true,
  },
  breadth_thrust: {
    tone: 'pos',
    badgeText: '广度推力 · 偏强',
    borderCls: 'border-pos/35',
    bgCls: 'bg-pos/[0.07]',
    dotCls: 'bg-pos',
    fallbackLabel: '广度推力（Breadth Thrust）',
    fallbackExplainer: '洗盘出清后 20EMA 广度迅速拉升至 ≥80%，呈广泛成分股同步转强的历史推力特征。',
    stressed: false,
  },
  capitulation_washout: {
    tone: 'info',
    badgeText: '恐慌出清 · 冰点观察',
    borderCls: 'border-info/35',
    bgCls: 'bg-info/[0.07]',
    dotCls: 'bg-info',
    fallbackLabel: '全面出清（Capitulation Washout）',
    fallbackExplainer: '20EMA 与 50MA 广度同步跌入极端冰点区间，属客观恐慌出清观察态，非操作指令。',
    stressed: true,
  },
  short_term_crowded: {
    tone: 'neutral',
    badgeText: '短线偏挤 · 中性',
    borderCls: 'border-border-strong',
    bgCls: 'bg-elevated/55',
    dotCls: 'bg-muted',
    fallbackLabel: '短线偏拥挤（中性观察）',
    fallbackExplainer: '强势行情中短线参与度偏高，历史上属中性节奏消化特征而非空头反转信号。',
    stressed: false,
  },
  balanced: {
    tone: 'neutral',
    badgeText: '广度均衡',
    borderCls: 'border-border',
    bgCls: 'bg-surface',
    dotCls: 'bg-muted',
    fallbackLabel: '广度均衡',
    fallbackExplainer: '成分股广度与指数走势总体匹配，未触发结构收窄、极端出清或广度推力状态。',
    stressed: false,
  },
  unknown: {
    tone: 'stale',
    badgeText: '数据暂缺',
    borderCls: 'border-dashed border-border-strong',
    bgCls: 'bg-surface',
    dotCls: 'bg-muted',
    fallbackLabel: '广度数据暂缺',
    fallbackExplainer: '缺少有效广度序列或成分覆盖门禁未通过，暂无法判定广度结构状态。',
    stressed: false,
  },
}

const BREADTH_CHART_EXPLAINER = [
  '上轨「SPX × RSP ÷ SPY」：深色线为 SPX 收盘，蓝色虚线为标普等权相对强弱 (RSP ÷ SPY)。琥珀色「收窄」信标提示指数贴近新高但内部广度与等权走弱；翡翠绿「推力」信标代表洗盘后的广谱强势启动。',
  '中轨「站上均线占比 (0%–100%) + 三轨热浪带」：固定 0%–100% 刻度同时跟踪 20EMA%（短线）、50MA%（波段）与 200MA%（长周期底盘）。注意：洗盘后冲上 80% 属翡翠绿推力，绝不能误判为红色过热空头。',
  '三环时间轴联动：悬停任意轨道、三轨热浪带或拖动底部滑块，右侧「SP500 三环广度仪表盘」会平滑动画回放该历史日期的精确快照；移出或点击「回到最新」即恢复当前最新读数。',
] as const

const RATIO_TUG_EXPLAINER = [
  '以 50% 中位为均衡中轴：向右侧延伸（翡翠绿）代表分子占优且位于近 1 年偏高分位；向左侧延伸（玫瑰红）代表分母占优或分子走弱。',
  '背离类（如 RSP ÷ SPY、IWM ÷ SPY）用于判断市场广度是广谱扩散还是仅靠权重股硬拉；攻防类（如 SOXX ÷ SPY、XLY ÷ XLP）反映风险偏好与周期进攻意愿。',
  '点击卡片标题可直接打开对应标的的全局速览抽屉，查看技术面与 5Y 估值位置。',
] as const

const RATIO_PROXY_TICKERS: Record<string, string> = {
  RUT: 'IWM',
  NDX: 'QQQ',
  SPX: 'SPY',
}

function parseRatioPoles(row: StructureRatio): { left: string; right: string; quickSym: string | null } {
  const parts = row.key.split('_').filter(Boolean)
  if (parts.length >= 2) {
    const num = parts[0]!.toUpperCase()
    const den = parts[1]!.toUpperCase()
    const mappedSym = QUICK_RATIO_TICKERS.has(num) ? num : (RATIO_PROXY_TICKERS[num] ?? null)
    return {
      left: `${den} 占优`,
      right: `${num} 占优`,
      quickSym: mappedSym,
    }
  }
  return { left: '低位 0%', right: '高位 100%', quickSym: null }
}

/** Cluster nearby beacon dates (within `cooldownDays`) so adjacent yellow `收窄` badges never stack/overlap. */
function clusterBeaconDates(dates: readonly string[], cooldownDays = 14): string[] {
  const sorted = [...dates].sort()
  const kept: string[] = []
  let lastMs = -Infinity
  const cooldownMs = cooldownDays * 86_400_000
  for (const d of sorted) {
    const ms = Date.parse(`${d.slice(0, 10)}T00:00:00Z`)
    if (!Number.isFinite(ms)) continue
    if (ms - lastMs >= cooldownMs) {
      kept.push(d)
      lastMs = ms
    }
  }
  return kept
}

export function BreadthPage({ embedded = false }: { embedded?: boolean } = {}) {
  const query = useQuery(breadthQuery)
  const [rawRange, setRange] = useLocalStorageState<ChartRange>(CHART_RANGE_STORAGE_KEY, '6M')
  const range: ChartRange = rawRange === '3M' || rawRange === '6M' || rawRange === '1Y' ? rawRange : '1Y'
  const [showRspSpy, setShowRspSpy] = useState(true)
  const [hoveredDate, setHoveredDate] = useState<string | null>(null)
  const [pinnedDate] = useState<string | null>(null)

  const handlesRef = useRef<Map<string, ChartReadyHandle>>(new Map())
  const rangeUnsubsRef = useRef<Map<string, () => void>>(new Map())
  const syncingCrosshairRef = useRef(false)
  const syncingRangeRef = useRef(false)

  const data = query.data

  useReportAiContext({
    page: 'breadth',
    subTab: data?.breadth_state ?? null,
    timeRange: range,
  })

  const gatedHistory = useMemo(
    () => (Array.isArray(data?.history) ? data.history.filter((p) => p.gate_passed) : []),
    [data],
  )

  const rangedHistory = useMemo(() => {
    if (gatedHistory.length === 0) return []
    return filterPointsByRange(
      gatedHistory.map((p) => ({ ...p, time: p.date })),
      range,
    )
  }, [gatedHistory, range])

  const rangedByDate = useMemo(() => new Map(rangedHistory.map((p) => [p.date, p])), [rangedHistory])

  const hasRspSpy = useMemo(() => rangedHistory.some((p) => isNum(p.rsp_spy_ratio)), [rangedHistory])
  const hasSpx = useMemo(() => rangedHistory.some((p) => isNum(p.spx_close)), [rangedHistory])

  // Ensure pinned/hovered dates stay valid within the active range.
  const validHoveredDate = hoveredDate && rangedByDate.has(hoveredDate) ? hoveredDate : null
  const validPinnedDate = pinnedDate && rangedByDate.has(pinnedDate) ? pinnedDate : null
  const activeScrubDate = validHoveredDate ?? validPinnedDate

  const syncCrosshairAcrossPanes = useCallback((sourcePaneId: string | null, time: string | null) => {
    if (syncingCrosshairRef.current) return
    syncingCrosshairRef.current = true
    try {
      for (const [otherId, other] of handlesRef.current.entries()) {
        if (sourcePaneId && otherId === sourcePaneId) continue
        if (!time || !other.leadSeries) {
          other.chart.clearCrosshairPosition?.()
          continue
        }
        const val = other.byTime.get(time)
        if (val != null) {
          other.chart.setCrosshairPosition?.(val, time as Time, other.leadSeries)
        } else {
          other.chart.clearCrosshairPosition?.()
        }
      }
    } finally {
      syncingCrosshairRef.current = false
    }
  }, [])

  const handlePaneCrosshair = useCallback(
    (sourcePaneId: string, time: string | null) => {
      setHoveredDate(time)
      syncCrosshairAcrossPanes(sourcePaneId, time ?? validPinnedDate)
    },
    [syncCrosshairAcrossPanes, validPinnedDate],
  )

  const handleChartReady = useCallback((paneId: string, handle: ChartReadyHandle | null) => {
    const prevUnsub = rangeUnsubsRef.current.get(paneId)
    if (prevUnsub) {
      prevUnsub()
      rangeUnsubsRef.current.delete(paneId)
    }
    if (!handle) {
      handlesRef.current.delete(paneId)
      return
    }
    handlesRef.current.set(paneId, handle)

    // Lock Pane 2 strictly to 0%–100% scale so 20EMA% / 50MA% / 200MA% proportions stay honest.
    if (paneId === 'breadth-ma') {
      try {
        handle.leadSeries?.applyOptions?.({
          autoscaleInfoProvider: () => ({
            priceRange: { minValue: 0, maxValue: 100 },
          }),
        })
      } catch {
        // Safe under partial test mocks.
      }
    }

    const ts = handle.chart.timeScale?.()
    if (ts && typeof ts.subscribeVisibleTimeRangeChange === 'function') {
      const onTimeRange = (nextRange: IRange<Time> | null) => {
        if (!nextRange || syncingRangeRef.current || handle.isUpdatingData?.()) return
        if (String(nextRange.from) > String(nextRange.to)) return
        syncingRangeRef.current = true
        try {
          for (const [otherId, other] of handlesRef.current.entries()) {
            if (otherId === paneId) continue
            const otherTs = other.chart.timeScale?.()
            if (!otherTs || typeof otherTs.setVisibleRange !== 'function') continue
            const cur = otherTs.getVisibleRange?.()
            if (cur && String(cur.from) === String(nextRange.from) && String(cur.to) === String(nextRange.to)) {
              continue
            }
            try {
              otherTs.setVisibleRange(nextRange)
            } catch {
              // Ignore empty sibling pane range safely.
            }
          }
        } finally {
          syncingRangeRef.current = false
        }
      }
      ts.subscribeVisibleTimeRangeChange(onTimeRange)
      rangeUnsubsRef.current.set(paneId, () => {
        ts.unsubscribeVisibleTimeRangeChange?.(onTimeRange)
      })
    }
  }, [])

  const resetZoom = useCallback(() => {
    syncingRangeRef.current = true
    try {
      for (const handle of handlesRef.current.values()) {
        handle.fitContent()
      }
    } finally {
      syncingRangeRef.current = false
    }
  }, [])

  const chartModel = useMemo(() => {
    if (!data) {
      return {
        pane1Series: [] as ChartSeriesConfig[],
        pane2Series: [] as ChartSeriesConfig[],
        pane3Series: [] as ChartSeriesConfig[],
        pane1Beacons: [] as BeaconMarker[],
        pane1VerticalLines: [] as VerticalMarkerLine[],
        narrowingCount: 0,
        thrustCount: 0,
        washoutCount: 0,
      }
    }

    const mapSeries = (get: (p: BreadthHistoryPoint) => number | null | undefined) =>
      rangedHistory.some((p) => isNum(get(p)))
        ? rangedHistory.map((p) => {
            const v = get(p)
            return isNum(v) ? { time: p.date, value: v } : { time: p.date }
          })
        : []

    const narrowingRaw =
      data.narrowing_dates && data.narrowing_dates.length > 0
        ? data.narrowing_dates
        : (data.top_divergence_dates ?? [])
    const thrustRaw = data.thrust_dates ?? []
    const washoutRaw = data.washout_dates ?? []

    const narrowingInRange = narrowingRaw.filter((d) => rangedByDate.has(d))
    const thrustInRange = thrustRaw.filter((d) => rangedByDate.has(d))
    const washoutInRange = washoutRaw.filter((d) => rangedByDate.has(d))
    const narrowingClustered = clusterBeaconDates(narrowingInRange, 14)
    const thrustClustered = clusterBeaconDates(thrustInRange, 14)
    const washoutClustered = clusterBeaconDates(washoutInRange, 14)

    const beacons: BeaconMarker[] = []
    const vLines: VerticalMarkerLine[] = []
    const narrowingCount = narrowingClustered.length
    const thrustCount = thrustClustered.length
    const washoutCount = washoutClustered.length

    for (const d of narrowingClustered) {
      const pt = rangedByDate.get(d)
      if (!pt) continue
      const leadVal = hasSpx ? pt.spx_close : pt.rsp_spy_ratio
      if (isNum(leadVal)) {
        beacons.push({
          key: `narrow-${d}`,
          time: d as Time,
          value: leadVal,
          color: CHART_COLORS.warn,
          glowColor: CHART_COLORS.glowWarn,
          label: '收窄',
          pulse: true,
        })
      }
      vLines.push({
        key: `vline-narrow-${d}`,
        time: d as Time,
        color: 'rgba(222, 192, 138, 0.44)',
        label: '',
        dash: [3, 3],
      })
    }

    for (const d of thrustClustered) {
      const pt = rangedByDate.get(d)
      if (!pt) continue
      const leadVal = hasSpx ? pt.spx_close : pt.rsp_spy_ratio
      if (isNum(leadVal)) {
        beacons.push({
          key: `thrust-${d}`,
          time: d as Time,
          value: leadVal,
          color: CHART_COLORS.pos,
          glowColor: CHART_COLORS.glowPos,
          label: '推力',
          pulse: true,
        })
      }
      vLines.push({
        key: `vline-thrust-${d}`,
        time: d as Time,
        color: 'rgba(94, 234, 212, 0.48)',
        label: '',
        dash: [3, 3],
      })
    }

    for (const d of washoutClustered) {
      const pt = rangedByDate.get(d)
      if (!pt) continue
      const leadVal = hasSpx ? pt.spx_close : pt.rsp_spy_ratio
      if (isNum(leadVal)) {
        beacons.push({
          key: `washout-${d}`,
          time: d as Time,
          value: leadVal,
          color: CHART_COLORS.info,
          glowColor: CHART_COLORS.glowInfo,
          label: '出清',
          pulse: false,
        })
      }
    }

    const pane1Series: ChartSeriesConfig[] = []
    if (hasSpx) {
      pane1Series.push({
        id: 'spx',
        label: 'SPX',
        kind: 'line',
        glow: true,
        color: CHART_COLORS.primaryText,
        lineWidth: 2,
        priceScaleId: 'right',
        data: mapSeries((p) => p.spx_close),
        formatValue: (v) => v.toLocaleString('en-US', { maximumFractionDigits: 1 }),
      })
    }
    if (showRspSpy && hasRspSpy) {
      pane1Series.push({
        id: 'rsp_spy',
        label: 'RSP÷SPY',
        kind: 'line',
        color: CHART_COLORS.info,
        lineStyle: 'dashed',
        lineWidth: 2,
        priceScaleId: hasSpx ? 'left' : 'right',
        data: mapSeries((p) => p.rsp_spy_ratio),
        formatValue: (v) => v.toFixed(4),
      })
    }

    const pane2Series: ChartSeriesConfig[] = [
      {
        id: 'ema20',
        label: '20EMA%',
        kind: 'line',
        color: CHART_COLORS.info,
        lineWidth: 2,
        data: mapSeries((p) => p.above_ema20_pct),
        formatValue: (v) => `${v.toFixed(1)}%`,
      },
      {
        id: 'ma50',
        label: '50MA%',
        kind: 'line',
        color: CHART_COLORS.pos,
        lineWidth: 2,
        data: mapSeries((p) => p.above_ma50_pct),
        formatValue: (v) => `${v.toFixed(1)}%`,
      },
      {
        id: 'ma200',
        label: '200MA%',
        kind: 'line',
        color: CHART_COLORS.warn,
        lineWidth: 2,
        data: mapSeries((p) => p.above_ma200_pct),
        formatValue: (v) => `${v.toFixed(1)}%`,
      },
    ]

    const net52 = rangedHistory.some((p) => p.net_new_high_52w != null)
      ? rangedHistory.map((p) =>
          p.net_new_high_52w != null
            ? {
                time: p.date,
                value: p.net_new_high_52w,
                color: p.net_new_high_52w >= 0 ? 'rgba(94, 234, 212, 0.78)' : 'rgba(251, 113, 133, 0.78)',
              }
            : { time: p.date },
        )
      : []

    const pane3Series: ChartSeriesConfig[] = [
      {
        id: 'net52',
        label: '新高 − 新低',
        kind: 'histogram',
        color: CHART_COLORS.pos,
        data: net52,
        priceFormat: { type: 'price', precision: 0, minMove: 1 },
        formatValue: (v) => `${v > 0 ? '+' : ''}${Math.round(v)}`,
      },
    ]

    return {
      pane1Series,
      pane2Series,
      pane3Series,
      pane1Beacons: beacons,
      pane1VerticalLines: vLines,
      narrowingCount,
      thrustCount,
      washoutCount,
    }
  }, [data, hasRspSpy, hasSpx, rangedByDate, rangedHistory, showRspSpy])

  const unifiedRatios = useMemo<UnifiedRatioRow[]>(() => {
    if (!data) return []
    const combined: UnifiedRatioRow[] = [
      ...(Array.isArray(data.divergence_ratios) ? data.divergence_ratios.map((r) => ({ ...r, categoryLabel: '背离' })) : []),
      ...(Array.isArray(data.offense_defense) ? data.offense_defense.map((r) => ({ ...r, categoryLabel: '攻防' })) : []),
    ]
    // Deduplicate RSP÷SPY & QQQ÷SPY (and any duplicate keys) so every ratio renders strictly ONCE.
    const seen = new Set<string>()
    const deduped: UnifiedRatioRow[] = []
    for (const r of combined) {
      const normKey = r.key.trim().toUpperCase().replace(/[^A-Z0-9]+/g, '_')
      if (seen.has(normKey)) continue
      seen.add(normKey)
      // When RSP÷SPY is already plotted in the top ratio line chart, exclude it from the card grid.
      if (normKey === 'RSP_SPY' && showRspSpy && hasRspSpy) continue
      deduped.push(r)
    }
    return deduped
  }, [data, hasRspSpy, showRspSpy])

  if (query.isPending) return <PageSkeleton />
  if (query.isError) {
    return (
      <section aria-label="广度读取异常" className="rounded-lg border border-dashed border-border bg-surface p-4 text-table text-neg">
        {query.error.message}
      </section>
    )
  }
  if (!data || !data.internal?.coverage || !isNum(data.internal.coverage.coverage_pct)) return null

  const cov = data.internal.coverage
  const Heading = embedded ? 'h2' : 'h1'
  const stateVisual = BREADTH_STATE_VISUAL[data.breadth_state] ?? BREADTH_STATE_VISUAL.unknown
  const stateLabel = data.breadth_state_label_zh?.trim() || stateVisual.fallbackLabel
  const stateExplainer = data.breadth_state_explainer_zh?.trim() || stateVisual.fallbackExplainer

  const gatedLatest = cov.gate_passed
  const headerEma20 = gatedLatest ? data.internal.above_ema20_pct : null
  const headerMa50 = gatedLatest ? data.internal.above_ma50_pct : null
  const headerMa200 = gatedLatest ? data.internal.above_ma200_pct : null
  const headerNet52 = gatedLatest ? data.internal.net_new_high_52w : null

  const content = (
    <div className={cn('flex flex-col gap-4', !embedded && 'mx-auto max-w-[1320px] px-5 pt-5 pb-6 sm:px-8')}>
      <section aria-label="广度顶部" className="tb-plate flex flex-wrap items-center justify-between gap-2 px-5 py-3 text-xs">
        <div className="flex flex-wrap items-center gap-2.5">
          <Heading className="tb-hero-metallic text-heading font-semibold tracking-tight">市场广度与结构</Heading>
          <StatusBadge tone={cov.gate_passed ? 'pos' : 'neg'}>
            {cov.gate_passed ? '门禁通过' : '门禁阻断'} · {cov.aligned}/{cov.total}（{cov.coverage_pct.toFixed(1)}%）
            {cov.gate_passed && data.internal.as_of && data.internal.as_of !== data.as_of ? ` · 内部截至 ${data.internal.as_of}` : ''}
          </StatusBadge>
          <span
            data-testid="breadth-header-ma-pills"
            className="inline-flex flex-wrap items-center gap-2 font-mono text-xs tabular-nums text-secondary"
          >
            <span>20EMA <strong className="text-primary">{fmtPct(headerEma20)}</strong></span>
            <span>·</span>
            <span>50MA <strong className="text-primary">{fmtPct(headerMa50)}</strong></span>
            <span>·</span>
            <span>200MA <strong className="text-primary">{fmtPct(headerMa200)}</strong></span>
            <span>·</span>
            <span>
              净新高{' '}
              <strong className={changeColor(headerNet52)}>
                {headerNet52 == null ? '—' : `${headerNet52 > 0 ? '+' : ''}${headerNet52}`}
              </strong>
            </span>
          </span>
          <span role="region" aria-label="幸存者偏差提示" title={data.survivor_bias_warning} className="text-secondary">
            静态成分·存在幸存者偏差
          </span>
          <MethodologyPopover
            label="口径"
            title="市场广度、三态诊断与 RSP÷SPY 口径"
            align="start"
            items={[
              {
                label: '覆盖率硬门禁',
                detail: `规则 ${data.breadth_version} · 截至 ${data.as_of ?? '—'} · SP500 成分覆盖率强制 ≥${cov.gate_pct.toFixed(0)}% 门禁，覆盖不足时阻断内部广度出数。`,
              },
              {
                label: '真实三态因果识别（零未来函数）',
                detail: '结构收窄（琥珀）= SPX 贴近 63 日高点但 50MA% 较 63 日高点回落 ≥12pp 且低于 55%；广度推力（翡翠绿）= 20 日内由 <25% 急升至 ≥80% 且 RSP÷SPY 10D≥0；全面出清（青色）= 20EMA%<20% 且 50MA%<25%；短线偏拥挤（中性）= 未经洗盘的 20EMA%≥85%。',
              },
              {
                label: '幸存者偏差披露',
                detail: data.survivor_bias_warning,
              },
            ]}
          />
        </div>
        <div className="flex items-center gap-2">
          <span className="text-secondary">区间</span>
          <Segmented
            ariaLabel="广度图表区间"
            value={range}
            options={CHART_RANGE_OPTIONS}
            onChange={(next) => {
              setRange(next)
              setHoveredDate(null)
            }}
            size="xs"
          />
        </div>
      </section>

      {/* Top True 3-State Verdict Banner */}
      <section
        aria-label="广度三态诊断横幅"
        data-breadth-state={data.breadth_state}
        data-breadth-tone={stateVisual.tone}
        className={cn(
          'tb-plate flex flex-wrap items-center justify-between gap-3 px-4 py-3',
          stateVisual.borderCls,
          stateVisual.bgCls,
        )}
      >
        <div className="flex min-w-0 flex-1 items-start gap-3">
          <span
            aria-hidden="true"
            className={cn('mt-1.5 h-2.5 w-2.5 shrink-0 rounded-full', stateVisual.dotCls)}
          />
          <div className="flex min-w-0 flex-1 flex-col gap-1">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-body font-semibold text-primary">{stateLabel}</span>
              {stateVisual.badgeText !== stateLabel && (
                <StatusBadge tone={stateVisual.tone}>{stateVisual.badgeText}</StatusBadge>
              )}
            </div>
            <p className="text-table leading-snug text-secondary">{stateExplainer}</p>
          </div>
        </div>
        <div className="flex shrink-0 flex-wrap items-center gap-3 font-mono text-xs tabular-nums">
          <span className="text-warn">收窄 {chartModel.narrowingCount}</span>
          <span className="text-pos">推力 {chartModel.thrustCount}</span>
          <span className="text-info">出清 {chartModel.washoutCount}</span>
        </div>
      </section>

      {!cov.gate_passed && (
        <section aria-label="覆盖率门禁阻断" className="rounded-lg border border-neg/35 bg-neg/12 px-4 py-2.5 text-table text-neg">
          <span className="font-semibold">SP500 内部广度已阻断出数：</span>
          <span>{cov.gate_reason ?? `成分覆盖率低于 ${cov.gate_pct.toFixed(0)}% 门禁`}</span>
        </section>
      )}

      <div className="flex flex-col gap-4">
        <TelemetryPlate
          ariaLabel="内部广度走势"
          title={`SPX × RSP÷SPY 与均线广度（近 ${range}）`}
          subtitle="上轨比值线图 · 下轨 0%–100% 均线广度 · 实时 50MA/200MA 见顶部胶囊"
          verdictHeadline={`${stateLabel} · ${stateExplainer}`}
          verdictTone={stateVisual.tone}
          stressed={stateVisual.stressed}
          explainerTitle="市场广度与比值线图 · 怎么看"
          explainerSteps={BREADTH_CHART_EXPLAINER}
          chartFocus={{
            chartId: 'breadth-three-track',
            title: `市场广度与比值走势（近 ${range}）`,
            summaryMetrics: {
              breadth_state: data.breadth_state,
              breadth_state_label: stateLabel,
              above_ema20_pct: data.internal.above_ema20_pct,
              above_ma50_pct: data.internal.above_ma50_pct,
              above_ma200_pct: data.internal.above_ma200_pct,
              net_new_high_52w: data.internal.net_new_high_52w,
              narrowing_count: chartModel.narrowingCount,
              thrust_count: chartModel.thrustCount,
              range,
            },
          }}
          actions={
            <>
              {hasRspSpy && (
                <button
                  type="button"
                  aria-pressed={showRspSpy}
                  onClick={() => setShowRspSpy((v) => !v)}
                  className={cn(
                    'inline-flex h-7 items-center gap-1.5 rounded-md border px-2.5 text-xs font-medium transition-colors',
                    showRspSpy
                      ? 'border-warn/45 bg-warn/12 text-warn'
                      : 'border-border bg-surface/70 text-secondary hover:text-primary',
                  )}
                >
                  <span>RSP ÷ SPY</span>
                  <span>{showRspSpy ? '开' : '关'}</span>
                </button>
              )}
              {rangedHistory.length > 0 && (
                <button
                  type="button"
                  onClick={resetZoom}
                  title="重置缩放至全区间（或双击画布）"
                  className="inline-flex h-7 items-center gap-1 rounded-md border border-border-strong bg-canvas/70 px-2.5 text-xs text-secondary transition-colors hover:bg-hover hover:text-primary"
                >
                  <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>重置缩放</span>
                </button>
              )}
            </>
          }
          className="w-full"
        >
          <div data-testid="breadth-synced-tracks" data-range={range} className="flex flex-col gap-2.5">
            {/* Pane 1: Clean SPX Close + toggleable dual-scale RSP ÷ SPY + Narrowing (amber) & Thrust (emerald) beacons */}
            <figure className="flex flex-col gap-1">
              <LightweightChartWrapper
                frameless
                series={chartModel.pane1Series}
                height={224}
                beacons={chartModel.pane1Beacons}
                verticalLines={chartModel.pane1VerticalLines}
                showTimeAxis={false}
                paneTitle={`SPX 收盘${showRspSpy && hasRspSpy ? ' × RSP ÷ SPY 等权相对强弱' : ''}（近 ${range}）`}
                externalCrosshairTime={activeScrubDate}
                onCrosshairTimeChange={(t) => handlePaneCrosshair('breadth-spx', t)}
                onChartReady={(h) => handleChartReady('breadth-spx', h)}
                emptyMessage="门禁通过历史点不足，暂不绘图"
                testId="breadth-spx-chart"
              />
              <p className="px-1 text-xs text-muted">
                右轴 SPX 收盘{showRspSpy && hasRspSpy ? ' · 左轴 RSP ÷ SPY 标普等权相对强弱（蓝虚线）' : ''} · 琥珀信标 = 结构收窄 · 翡翠绿信标 = 广度推力
              </p>
            </figure>

            {/* Pane 2: Explicit 0%–100% Y-Axis Title + Restored 200MA% alongside 20EMA% & 50MA% */}
            <figure className="flex flex-col gap-1">
              <LightweightChartWrapper
                frameless
                series={chartModel.pane2Series}
                height={212}
                showTimeAxis
                scaleMargins={{ top: 0.06, bottom: 0.06 }}
                verticalLines={chartModel.pane1VerticalLines}
                priceLines={[
                  { price: 80, color: 'rgba(4, 120, 87, 0.50)', title: '80%', lineStyle: 'dashed' },
                  { price: 50, color: 'rgba(15, 23, 42, 0.24)', title: '50%', lineStyle: 'dotted' },
                  { price: 20, color: 'rgba(180, 83, 9, 0.50)', title: '20%', lineStyle: 'dashed' },
                ]}
                paneTitle={`SP500 成分股站上均线占比 (%)（近 ${range}）`}
                headerRight={
                  <span className="font-mono text-xs text-muted">
                    0%–100% 固定轴
                  </span>
                }
                externalCrosshairTime={activeScrubDate}
                onCrosshairTimeChange={(t) => handlePaneCrosshair('breadth-ma', t)}
                onChartReady={(h) => handleChartReady('breadth-ma', h)}
                emptyMessage="门禁通过历史点不足，暂不绘图"
                testId="breadth-ma-chart"
              />
              <p className="px-1 text-xs text-muted">
                Y 轴固定 0%–100%：SP500 成分股站上 20EMA%（蓝）/ 50MA%（绿）/ 200MA%（琥珀）占比，完整保留长周期牛熊底盘
              </p>
            </figure>

            {/* Pane 3: 52W Net New Highs - New Lows Histogram — default collapsed */}
            <Disclosure
              ariaLabel="52周净新高新低折叠栏"
              label={`展开 SP500 52 周净新高 − 新低（近 ${range}）`}
              openLabel={`收起 SP500 52 周净新高 − 新低（近 ${range}）`}
              summary="翡翠绿为净新高，玫瑰红为净新低（点时截断，零前瞻）"
              defaultOpen={false}
            >
              <div className="p-3">
                <LightweightChartWrapper
                  frameless
                  series={chartModel.pane3Series}
                  height={160}
                  showTimeAxis
                  priceLines={[{ price: 0, color: CHART_COLORS.axisText, title: '0', lineStyle: 'dashed' }]}
                  paneTitle={`SP500 52 周净新高 − 新低（近 ${range}）`}
                  externalCrosshairTime={activeScrubDate}
                  onCrosshairTimeChange={(t) => handlePaneCrosshair('breadth-net52', t)}
                  onChartReady={(h) => handleChartReady('breadth-net52', h)}
                  emptyMessage="门禁通过历史点不足，暂不绘图"
                  testId="breadth-net52-chart"
                />
              </div>
            </Disclosure>
          </div>
        </TelemetryPlate>
      </div>

      <TelemetryPlate
        ariaLabel="市场结构比值"
        title="风格攻守 · 1Y 分位"
        subtitle="以 50% 中位为中轴对比近 1 年分位与 50 日均线方向（RSP÷SPY 与 QQQ÷SPY 仅展示一次）"
        explainerTitle="风格攻守 · 1Y 分位 · 怎么看"
        explainerSteps={RATIO_TUG_EXPLAINER}
        chartFocus={{
          chartId: 'breadth-structure-ratios',
          title: '风格攻守 · 1Y 分位',
          summaryMetrics: {
            ratio_count: unifiedRatios.length,
            rsp_spy_pct_1y: data.divergence_ratios.find((r) => r.key === 'RSP_SPY')?.pct_1y ?? null,
          },
        }}
      >
        {unifiedRatios.length === 0 ? (
          <p className="py-4 text-center text-xs text-muted">暂无风格攻守比值数据</p>
        ) : (
          <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3">
            {unifiedRatios.map((r) => (
              <RatioTugOfWarCard key={r.key} row={r} />
            ))}
          </div>
        )}
      </TelemetryPlate>
    </div>
  )

  return embedded ? content : <main className="min-h-0 flex-1 overflow-y-auto overscroll-y-contain pb-24">{content}</main>
}

function RatioTugOfWarCard({ row }: { row: UnifiedRatioRow }) {
  const { openQuickFact } = useQuickFact()
  const poles = parseRatioPoles(row)
  const pct = isNum(row.pct_1y) ? Math.max(0, Math.min(100, row.pct_1y)) : null
  const isRightSide = pct != null && pct >= 50
  const spanPct = pct != null ? Math.abs(pct - 50) : 0

  return (
    <article
      aria-label={row.label}
      data-ratio-key={row.key}
      className="tb-plate-hairline flex flex-col justify-between gap-3 p-3.5 text-xs tabular-nums transition-colors hover:border-border-strong"
    >
      <div className="flex items-start justify-between gap-2">
        <div className="flex min-w-0 flex-wrap items-center gap-1.5">
          <span className="text-xs text-muted">{row.categoryLabel}</span>
          {poles.quickSym ? (
            <button
              type="button"
              onClick={() => openQuickFact(poles.quickSym!)}
              title={`打开 ${poles.quickSym} 标的速览`}
              className="truncate text-left text-table font-medium text-primary hover:text-info hover:underline"
            >
              {row.label}
            </button>
          ) : (
            <span className="truncate text-table font-medium text-primary">{row.label}</span>
          )}
        </div>
        {row.above_ma50 != null && (
          <StatusBadge tone={row.above_ma50 ? 'pos' : 'neg'} className="shrink-0">
            {row.above_ma50 ? '在 50 日线上' : '在 50 日线下'}
          </StatusBadge>
        )}
      </div>

      <div className="flex items-center justify-between gap-3">
        <div className="flex flex-col gap-0.5 font-mono">
          <span className="text-heading font-semibold text-primary">
            {row.value == null ? '—' : row.value.toFixed(Math.abs(row.value) < 10 ? 4 : 2)}
          </span>
          <div className="flex items-center gap-2 text-xs">
            <span className={changeColor(row.change_1w)}>1W {percent(row.change_1w)}</span>
            <span className="text-border-strong">·</span>
            <span className={changeColor(row.change_1m)}>1M {percent(row.change_1m)}</span>
          </div>
        </div>

        {row.sparkline && row.sparkline.length >= 2 ? (
          <div className="shrink-0" data-testid={`ratio-sparkline-${row.key}`}>
            <AmbientSparklineSvg
              values={row.sparkline}
              color={
                row.above_ma50 === false
                  ? CHART_COLORS.neg
                  : row.above_ma50 === true
                    ? CHART_COLORS.pos
                    : CHART_COLORS.info
              }
              width={96}
              height={30}
              showEndDot
              interactive={false}
              ariaLabel={`${row.label} 近期走势`}
            />
          </div>
        ) : (
          <span className="text-muted">—</span>
        )}
      </div>

      <div aria-label={`${row.label} 风格攻守 1Y 分位条`} className="flex flex-col gap-1.5 border-t border-border pt-2.5">
        <div className="flex items-center justify-between text-xs">
          <span className="text-muted">{poles.left}</span>
          <span className="font-mono font-semibold text-primary">
            1Y 分位 {pct == null ? '—' : `${pct.toFixed(0)}%`}
          </span>
          <span className="text-muted">{poles.right}</span>
        </div>
        <div className="relative h-2.5 w-full overflow-hidden rounded-full bg-surface">
          <span aria-hidden="true" className="absolute inset-y-0 left-1/2 w-px bg-border-strong" />
          {pct != null && (
            <>
              <div
                aria-hidden="true"
                className={cn('absolute inset-y-0 rounded-full', isRightSide ? 'bg-pos/80' : 'bg-neg/80')}
                style={
                  isRightSide
                    ? { left: '50%', width: `${Math.max(2, spanPct)}%` }
                    : { left: `${50 - Math.max(2, spanPct)}%`, width: `${Math.max(2, spanPct)}%` }
                }
              />
              <span
                aria-hidden="true"
                className="absolute top-1/2 h-3 w-3 -translate-x-1/2 -translate-y-1/2 rounded-full border border-canvas bg-primary shadow"
                style={{ left: `${pct}%` }}
              />
            </>
          )}
        </div>
      </div>
    </article>
  )
}
