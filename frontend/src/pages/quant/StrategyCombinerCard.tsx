import { keepPreviousData, useQueries, useQuery } from '@tanstack/react-query'
import type { Time } from 'lightweight-charts'
import { Layers, Loader2, Lock, Pin, ShieldCheck } from 'lucide-react'
import { useMemo, useRef, useState } from 'react'
import {
  type QuantSplitMode,
  strategiesCompareQuery,
  strategyTearsheetQuery,
} from '@/api/queries'
import {
  proposeSidecarAction,
  type SidecarActionProposal,
  SidecarApiError,
} from '@/api/sidecar'
import { type AiActionCardResolution, AiActionConfirmCard } from '@/components/AiActionConfirmCard'
import { useReportAiContext } from '@/components/AiWorkspaceContext'
import { DraggableContextBlock } from '@/components/ModuleCard'
import type { ShadedZone } from '@/components/charts/chartPrimitives'
import { CATEGORICAL_8, CHART_COLORS, darkCorrCellStyle } from '@/components/charts/chartTheme'
import type { ChartSeriesConfig } from '@/components/charts/LightweightChartWrapper'
import { type SyncedGroupPane, SyncedPaneGroup } from '@/components/charts/SyncedPaneGroup'
import { Segmented, type SegmentedOption, StatusBadge } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { type ChartRange, TEARSHEET_RANGE_OPTIONS } from '@/lib/chartRange'
import { cn } from '@/lib/utils'
import {
  type CombinerRebalance,
  type CombinerWeighting,
  normalizeCombinerWeights,
  strategiesCombineQuery,
} from './quantContracts'
import {
  type EnrichedStrategyRow,
  fmtFixed,
  fmtPctVal,
  fmtPpVal,
} from './quantHelpers'
import { isFiniteNum, SPLIT_MODE_META } from './v4QuantFormat'

const WEIGHTING_OPTIONS: readonly SegmentedOption<CombinerWeighting>[] = [
  { value: 'equal_weight', label: '等权重' },
  { value: 'inverse_vol', label: '逆波动 (1/σ)' },
  { value: 'erc', label: '等风险贡献 (ERC)' },
]

const REBALANCE_OPTIONS: readonly SegmentedOption<CombinerRebalance>[] = [
  { value: 'monthly', label: '月频' },
  { value: 'weekly', label: '周频' },
  { value: 'daily', label: '日频' },
]

const CORR_METHOD_OPTIONS: readonly SegmentedOption<'lw' | 'pearson'>[] = [
  { value: 'lw', label: 'Ledoit-Wolf 收缩' },
  { value: 'pearson', label: 'Raw Pearson' },
]

const LEGACY_CORR_OPTIONS: readonly SegmentedOption<'total' | 'active'>[] = [
  { value: 'total', label: '总收益相关性' },
  { value: 'active', label: '主动收益相关性' },
]

function clampPct(v: number): number {
  return Math.max(0, Math.min(100, v * 100))
}

const DEFENSIVE_BOND_ETFS = new Set([
  'TLT',
  'IEF',
  'SHY',
  'IEI',
  'SGOV',
  'BIL',
  'BND',
  'AGG',
  'TIP',
  'VGSH',
  'VGIT',
  'VGLT',
  'EDV',
  'TBIL',
  'USFR',
])

function fmtFracPct(v: number | null | undefined, digits = 1): string {
  if (!isFiniteNum(v)) return '—'
  return `${(v * 100).toFixed(digits)}%`
}

/**
 * v7.0 Multi-Strategy Portfolio Combiner (`StrategyCombinerCard`, upgrading `MultiStrategyOverlayCard`):
 * - Supports 2–5 selected strategies via `GET /api/strategies/combine?ids=...&weighting=...&rebalance=...`
 * - Default weighting is `'equal_weight'` (`等权重`) with toggle to `'inverse_vol'` (`逆波动 (1/σ)`) & `'erc'` (`等风险贡献 (ERC)`)
 * - Renders:
 *   (a) Synced 2-pane `SyncedPaneGroup` overlaying glowing Combined Portfolio Equity & Drawdown vs individual strategies
 *   (b) 4-KPI strip (`组合夏普 & ΔSharpe`, `组合最大回撤 & 降幅 pp`, `有效独立押注 N_eff / K`, `分散增益比`)
 *   (c) Ledoit-Wolf correlation heatmap + merged ETF asset allocation bar (`combined_symbol_weights` + `cash_weight`)
 *   (d) Explicit `Dev 样本内组合试算（严守零 OOS 泄露）` badge whenever `!all_promoted_verified`
 * - Gracefully falls back to `/api/strategies/compare` when `/api/strategies/combine` returns 404 on older harnesses.
 */
export function StrategyCombinerCard({
  ids,
  rowMap,
  onClear,
}: {
  ids: number[]
  rowMap: Map<number, EnrichedStrategyRow>
  onClear: () => void
}) {
  const { openQuickFact } = useQuickFact()
  const [weighting, setWeighting] = useState<CombinerWeighting>('equal_weight')
  const [rebalance, setRebalance] = useState<CombinerRebalance>('monthly')
  const [range, setRange] = useState<ChartRange>('MAX')
  const [scaleMode, setScaleMode] = useState<'normal' | 'log'>('normal')
  const [showZones, setShowZones] = useState(true)
  const [corrMethod, setCorrMethod] = useState<'lw' | 'pearson'>('lw')
  const [legacyCorrBasis, setLegacyCorrBasis] = useState<'total' | 'active'>('total')

  const pinContextKey = JSON.stringify([ids, weighting, rebalance])
  const [pinState, setPinState] = useState<{
    key: string
    proposal: SidecarActionProposal
  } | null>(null)
  const [pinErrorState, setPinErrorState] = useState<{
    key: string
    message: string
  } | null>(null)
  const [pinLoading, setPinLoading] = useState(false)
  const pinReqSeqRef = useRef(0)

  const activePinProposal = pinState && pinState.key === pinContextKey ? pinState.proposal : null
  const activePinError = pinErrorState && pinErrorState.key === pinContextKey ? pinErrorState.message : null
  const pinDisabledForDaily = rebalance === 'daily'

  const allLocalPromoted = useMemo(
    () => ids.length >= 2 && ids.every((id) => rowMap.get(id)?.rec.status === 'promoted'),
    [ids, rowMap],
  )
  const fallbackSplit: QuantSplitMode = allLocalPromoted ? 'full_unsealed' : 'dev_only'

  const combineQuery = useQuery({
    ...strategiesCombineQuery(ids, weighting, rebalance),
    placeholderData: keepPreviousData,
    enabled: ids.length >= 2,
  })
  const combineData = combineQuery.data ?? null
  const needLegacyCompare = combineQuery.isSuccess && combineData === null

  const allPromotedVerified = combineData
    ? Boolean(combineData.all_promoted_verified)
    : allLocalPromoted
  const pinDisabledForDevOnly = !allPromotedVerified
  const pinDisabled = pinDisabledForDaily || pinDisabledForDevOnly

  const handlePinPreset = async () => {
    if (pinDisabled) return
    const currentKey = pinContextKey
    const seq = pinReqSeqRef.current + 1
    pinReqSeqRef.current = seq
    setPinLoading(true)
    setPinErrorState(null)
    setPinState(null)
    try {
      const created = await proposeSidecarAction('propose_pin_combiner_preset', {
        strategy_ids: ids,
        weighting,
        rebalance,
        cov_window: 126,
        preset_key: 'radar_default',
      })
      if (pinReqSeqRef.current !== seq) return
      setPinState({ key: currentKey, proposal: created })
    } catch (err) {
      if (pinReqSeqRef.current !== seq) return
      const detail =
        err instanceof SidecarApiError
          ? err.detail
          : err instanceof Error
            ? err.message
            : '生成组合配方钉选提案失败'
      setPinErrorState({ key: currentKey, message: detail })
    } finally {
      if (pinReqSeqRef.current === seq) {
        setPinLoading(false)
      }
    }
  }

  const handlePinResolved = (update: AiActionCardResolution) => {
    setPinState((prev) => {
      if (!prev || prev.proposal.proposal_id !== update.proposalId) return prev
      if (update.status === 'cancelled' || update.status === 'expired') {
        return { ...prev, proposal: { ...prev.proposal, status: update.status as SidecarActionProposal['status'] } }
      }
      if (update.status === 'confirmed' || update.status === 'job_succeeded') {
        return { ...prev, proposal: { ...prev.proposal, status: 'confirmed' } }
      }
      return prev
    })
  }

  useReportAiContext({ combinerState: { ids, weighting, rebalance } }, ids.length >= 2)

  const compareQuery = useQuery({
    ...strategiesCompareQuery(ids, fallbackSplit),
    enabled: needLegacyCompare && ids.length >= 2,
  })
  const leadTearsheetQuery = useQuery({
    ...strategyTearsheetQuery(ids[0] ?? 0, fallbackSplit, 'daily'),
    enabled: ids.length >= 2 && (ids[0] ?? 0) > 0,
  })
  const fallbackTearsheetQueries = useQueries({
    queries: ids.map((id) => ({
      ...strategyTearsheetQuery(id, fallbackSplit, 'daily'),
      enabled: needLegacyCompare && !compareQuery.isPending && !compareQuery.data,
    })),
  })

  const crisisZones = useMemo<ShadedZone[]>(
    () =>
      (leadTearsheetQuery.data?.crisis_windows ?? []).map((w) => ({
        key: w.key,
        start: w.start as Time,
        end: w.end as Time,
        fill: CHART_COLORS.crisisBand,
      })),
    [leadTearsheetQuery.data?.crisis_windows],
  )

  const chartModel = useMemo(() => {
    // Primary Path: v7.0 `/api/strategies/combine`
    if (combineData && Array.isArray(combineData.dates) && combineData.dates.length > 1) {
      const dates = combineData.dates
      const combEqPts = dates
        .map((d, i) => ({ time: d, value: combineData.combined_equity[i] }))
        .filter((p): p is { time: string; value: number } => isFiniteNum(p.value))
      const combDdRaw = dates
        .map((d, i) => ({ time: d, value: combineData.combined_drawdown_pct[i] }))
        .filter((p): p is { time: string; value: number } => isFiniteNum(p.value))
      const combDdMax = combDdRaw.reduce((m, p) => Math.max(m, Math.abs(p.value)), 0)
      const combDdPts =
        combDdMax > 0 && combDdMax <= 1.0001
          ? combDdRaw.map((p) => ({ time: p.time, value: p.value * 100 }))
          : combDdRaw

      const eqSeries: ChartSeriesConfig[] = [
        {
          id: 'combine-portfolio-eq',
          label: '合并组合净值',
          kind: 'area',
          color: CHART_COLORS.stageB,
          topColor: 'rgba(52, 211, 153, 0.24)',
          bottomColor: 'rgba(52, 211, 153, 0.01)',
          glow: true,
          lineWidth: 3,
          data: combEqPts,
          formatValue: (v) => `${v.toFixed(2)}×`,
        },
        ...combineData.strategies.map((st, idx) => {
          const vals = combineData.individual_equities?.[st.key] ?? []
          const pts = dates
            .map((d, i) => ({ time: d, value: vals[i] }))
            .filter((p): p is { time: string; value: number } => isFiniteNum(p.value))
          return {
            id: `combine-eq-${st.strategy_id}`,
            label: st.name || st.key,
            kind: 'line' as const,
            color: CATEGORICAL_8[(idx + 1) % CATEGORICAL_8.length] ?? CHART_COLORS.info,
            lineStyle: 'dashed' as const,
            lineWidth: 1 as const,
            data: pts,
            formatValue: (v: number) => `${v.toFixed(2)}×`,
          }
        }),
      ]

      const ddSeries: ChartSeriesConfig[] = [
        {
          id: 'combine-portfolio-dd',
          label: '合并组合回撤',
          kind: 'area',
          color: CHART_COLORS.stageB,
          topColor: 'rgba(52, 211, 153, 0.02)',
          bottomColor: 'rgba(52, 211, 153, 0.22)',
          glow: true,
          lineWidth: 3,
          data: combDdPts,
          formatValue: (v) => `${v.toFixed(1)}%`,
        },
        ...combineData.strategies.map((st, idx) => {
          const vals = combineData.individual_drawdowns_pct?.[st.key] ?? []
          const rawPts = dates
            .map((d, i) => ({ time: d, value: vals[i] }))
            .filter((p): p is { time: string; value: number } => isFiniteNum(p.value))
          const maxAbs = rawPts.reduce((m, p) => Math.max(m, Math.abs(p.value)), 0)
          const pts =
            maxAbs > 0 && maxAbs <= 1.0001
              ? rawPts.map((p) => ({ time: p.time, value: p.value * 100 }))
              : rawPts
          return {
            id: `combine-dd-${st.strategy_id}`,
            label: st.name || st.key,
            kind: 'line' as const,
            color: CATEGORICAL_8[(idx + 1) % CATEGORICAL_8.length] ?? CHART_COLORS.info,
            lineStyle: 'dashed' as const,
            lineWidth: 1 as const,
            data: pts,
            formatValue: (v: number) => `${v.toFixed(1)}%`,
          }
        }),
      ]

      const rangeText =
        combineData.common_start && combineData.common_end
          ? `${combineData.common_start} ~ ${combineData.common_end}（${combineData.n_common_sessions} 日重叠）`
          : `${dates[0]} ~ ${dates[dates.length - 1]}（${combineData.n_common_sessions || dates.length} 日重叠）`

      return { mode: 'combine' as const, eqSeries, ddSeries, rangeText }
    }

    // Legacy Fallback Path: `/api/strategies/compare`
    const cmp = compareQuery.data
    if (cmp && Array.isArray(cmp.dates) && cmp.dates.length > 1 && Array.isArray(cmp.items) && cmp.items.length >= 2) {
      const eqSeries: ChartSeriesConfig[] = cmp.items.map((item, idx) => ({
        id: `cmp-eq-${item.strategy_id}`,
        label: `${item.strategy_key} v${item.version}`,
        kind: 'line',
        color: CATEGORICAL_8[idx % CATEGORICAL_8.length] ?? CHART_COLORS.info,
        glow: idx === 0,
        lineWidth: 2,
        data: cmp.dates
          .map((d, i) => ({ time: d, value: item.normalized_equity_b[i] }))
          .filter((p): p is { time: string; value: number } => isFiniteNum(p.value)),
        formatValue: (v) => `${v.toFixed(2)}×`,
      }))
      const ddSeries: ChartSeriesConfig[] = cmp.items.map((item, idx) => {
        const raw = cmp.dates
          .map((d, i) => ({ time: d, value: item.underwater_dd_b[i] }))
          .filter((p): p is { time: string; value: number } => isFiniteNum(p.value))
        const maxAbs = raw.reduce((m, p) => Math.max(m, Math.abs(p.value)), 0)
        return {
          id: `cmp-dd-${item.strategy_id}`,
          label: `${item.strategy_key} v${item.version}`,
          kind: 'line',
          color: CATEGORICAL_8[idx % CATEGORICAL_8.length] ?? CHART_COLORS.info,
          lineWidth: 2,
          data: maxAbs > 0 && maxAbs <= 1.0001 ? raw.map((p) => ({ time: p.time, value: p.value * 100 })) : raw,
          formatValue: (v) => `${v.toFixed(1)}%`,
        }
      })
      const rangeText =
        cmp.common_start && cmp.common_end
          ? `${cmp.common_start} ~ ${cmp.common_end}（${cmp.n_common_sessions} 日重叠）`
          : `${cmp.dates.length} 日`
      return { mode: 'compare' as const, eqSeries, ddSeries, rangeText }
    }

    // Tearsheet-only fallback if both endpoints return 404
    const loaded = fallbackTearsheetQueries
      .map((q) => q.data)
      .filter((d): d is NonNullable<typeof d> => d != null && d.series.dates.length > 1)
    if (loaded.length >= 2) {
      let common = new Set(loaded[0]!.series.dates)
      for (let i = 1; i < loaded.length; i += 1) {
        const s = new Set(loaded[i]!.series.dates)
        common = new Set([...common].filter((d) => s.has(d)))
      }
      const commonDates = [...common].sort()
      const eqSeries: ChartSeriesConfig[] = loaded.map((ts, idx) => {
        const idxMap = new Map(ts.series.dates.map((d, i) => [d, i]))
        const firstEq =
          commonDates.map((d) => ts.series.equity_b[idxMap.get(d)!]).find((v): v is number => isFiniteNum(v) && v > 0) ?? 1
        return {
          id: `fb-eq-${ts.strategy_id}`,
          label: `${ts.strategy_key} v${ts.version}`,
          kind: 'line',
          color: CATEGORICAL_8[idx % CATEGORICAL_8.length],
          glow: idx === 0,
          lineWidth: 2,
          data: commonDates.map((d) => {
            const raw = ts.series.equity_b[idxMap.get(d)!]
            return isFiniteNum(raw) ? { time: d, value: raw / firstEq } : { time: d }
          }),
          formatValue: (v) => `${v.toFixed(2)}×`,
        }
      })
      const ddSeries: ChartSeriesConfig[] = loaded.map((ts, idx) => {
        const idxMap = new Map(ts.series.dates.map((d, i) => [d, i]))
        return {
          id: `fb-dd-${ts.strategy_id}`,
          label: `${ts.strategy_key} v${ts.version}`,
          kind: 'line',
          color: CATEGORICAL_8[idx % CATEGORICAL_8.length],
          lineWidth: 2,
          data: commonDates.map((d) => {
            const raw = ts.series.underwater_dd_b[idxMap.get(d)!]
            if (!isFiniteNum(raw)) return { time: d }
            return { time: d, value: Math.abs(raw) <= 1.0001 ? raw * 100 : raw }
          }),
          formatValue: (v) => `${v.toFixed(1)}%`,
        }
      })
      return {
        mode: 'fallback' as const,
        eqSeries,
        ddSeries,
        rangeText:
          commonDates.length >= 2
            ? `${commonDates[0]} ~ ${commonDates[commonDates.length - 1]}（${commonDates.length} 日重叠）`
            : null,
      }
    }

    return { mode: 'empty' as const, eqSeries: [] as ChartSeriesConfig[], ddSeries: [] as ChartSeriesConfig[], rangeText: null }
  }, [combineData, compareQuery.data, fallbackTearsheetQueries])

  const syncedPanes = useMemo<SyncedGroupPane[]>(() => {
    if (chartModel.eqSeries.length < 2) return []
    return [
      {
        id: 'combine-equity',
        title:
          chartModel.mode === 'combine'
            ? '合并组合 vs 单策略归一化净值 (1.00×)'
            : '归一化净值叠加 (1.00×)',
        height: 248,
        priceScaleMode: scaleMode,
        series: chartModel.eqSeries,
        zones: crisisZones,
        priceLines: [{ price: 1, color: CHART_COLORS.gridStrong, title: '1.00×' }],
        testId: 'multi-strategy-overlay-chart',
      },
      {
        id: 'combine-drawdown',
        title: chartModel.mode === 'combine' ? '合并组合 vs 单策略水下回撤 (%)' : '同步水下回撤对比 (%)',
        height: 140,
        priceScaleMode: 'normal',
        series: chartModel.ddSeries,
        zones: crisisZones,
        priceLines: [{ price: 0, color: CHART_COLORS.gridStrong, title: '0%' }],
        testId: 'multi-strategy-drawdown-chart',
      },
    ]
  }, [chartModel.ddSeries, chartModel.eqSeries, chartModel.mode, crisisZones, scaleMode])

  const alloc = useMemo(
    () => normalizeCombinerWeights(combineData?.combined_symbol_weights, combineData?.cash_weight),
    [combineData?.cash_weight, combineData?.combined_symbol_weights],
  )

  const exposureBreakdown = useMemo(() => {
    const ext = combineData as (typeof combineData & {
      risky_exposure?: number | null
      defensive_bond_weight?: number | null
    }) | null
    const rawRisky = ext?.risky_exposure
    const rawBond = ext?.defensive_bond_weight
    let bondSum = 0
    let riskySum = 0
    for (const entry of alloc.entries) {
      if (DEFENSIVE_BOND_ETFS.has(entry.symbol.toUpperCase())) bondSum += entry.weight
      else riskySum += entry.weight
    }
    const normalizeOpt = (v: number | null | undefined) =>
      isFiniteNum(v) ? (v > 1.01 ? v * 0.01 : Math.max(0, v)) : null
    const risky = normalizeOpt(rawRisky) ?? (alloc.entries.length > 0 ? riskySum : null)
    const bond = normalizeOpt(rawBond) ?? (alloc.entries.length > 0 ? bondSum : null)
    const cash = alloc.cashWeight
    return { risky, bond, cash }
  }, [alloc.cashWeight, alloc.entries, combineData])

  const corrInfo = useMemo(() => {
    const cm = combineData?.correlation_matrix
    if (cm && cm.keys.length >= 2) {
      const hasLw = Boolean(cm.lw_shrunk && cm.lw_shrunk.length >= 2)
      const useLw = corrMethod === 'lw' && hasLw
      return {
        keys: cm.keys,
        matrix: useLw ? cm.lw_shrunk! : cm.raw_pearson,
        hasToggle: hasLw && cm.raw_pearson.length >= 2,
        shrinkageDelta: cm.shrinkage_delta ?? null,
        isLegacy: false as const,
      }
    }
    const leg = compareQuery.data?.correlation_matrix
    if (leg && leg.labels.length >= 2) {
      return {
        keys: leg.labels,
        matrix: legacyCorrBasis === 'active' ? leg.active_return_corr : leg.total_return_corr,
        hasToggle: true,
        shrinkageDelta: null,
        isLegacy: true as const,
      }
    }
    return null
  }, [combineData?.correlation_matrix, compareQuery.data?.correlation_matrix, corrMethod, legacyCorrBasis])

  const cm = combineData?.combined_metrics ?? null
  const div = combineData?.diversification ?? null
  const splitMeta = SPLIT_MODE_META[fallbackSplit]

  return (
    <DraggableContextBlock
      moduleId={`quant:strategy-combiner:${ids.join('-')}`}
      kind="strategy_combiner"
      title={`多策略组合试算 (${ids.length} 组)`}
      route="/quant/lab?tab=strategies"
      compact
      getContext={() => ({
        strategy_ids: ids.join(','),
        weighting,
        rebalance,
        all_promoted: allPromotedVerified,
        cagr_pct: cm?.cagr_pct ?? null,
        sharpe: cm?.hac_sharpe ?? null,
        mdd_pct: cm?.max_dd_pct ?? null,
      })}
    >
    <section aria-label="多策略叠加对比卡" className="tb-plate flex flex-col gap-3.5 p-4 text-xs">
      {/* Header + OOS Seal Guard + Weighting & Rebalance Controls */}
      <div className="flex flex-wrap items-center justify-between gap-2.5 border-b border-border pb-3">
        <div className="flex flex-wrap items-center gap-2">
          <Layers className="h-4 w-4 text-pos" aria-hidden="true" />
          <h3 className="text-body font-semibold text-primary">多策略组合试算 ({ids.length} 组)</h3>
          {combineQuery.isFetching && (
            <span
              role="status"
              aria-label="组合试算更新中"
              className="inline-flex items-center gap-1 font-mono text-xs text-info"
            >
              <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
              <span>更新中…</span>
            </span>
          )}
          {!allPromotedVerified ? (
            <StatusBadge tone="warn">
              <Lock className="h-3 w-3" aria-hidden="true" />
              <span>Dev 样本内组合试算（严守零 OOS 泄露）</span>
            </StatusBadge>
          ) : (
            <StatusBadge tone="pos">
              <ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" />
              <span>{combineData ? '实盘全晋升组合（含 OOS）' : splitMeta.shortLabel}</span>
            </StatusBadge>
          )}
          {chartModel.rangeText && <span className="font-mono text-muted">{chartModel.rangeText}</span>}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Segmented
            ariaLabel="组合加权方式"
            size="xs"
            value={weighting}
            options={WEIGHTING_OPTIONS}
            onChange={setWeighting}
          />
          <Segmented
            ariaLabel="再平衡频率"
            size="xs"
            value={rebalance}
            options={REBALANCE_OPTIONS}
            onChange={setRebalance}
          />
          <button
            type="button"
            disabled={pinDisabled || pinLoading}
            title={
              pinDisabledForDevOnly
                ? '包含未晋升策略（Dev 样本内试算），严禁钉选至 /radar 实盘决策台'
                : pinDisabledForDaily
                  ? '日频暂不支持钉选为今日决策预设，请切换至月频或周频'
                  : '生成确认卡并钉选至今日决策'
            }
            data-testid="pin-combiner-preset-btn"
            onClick={() => void handlePinPreset()}
            className="inline-flex h-7 items-center gap-1.5 rounded-md border border-accent-violet/40 bg-accent-violet/10 px-2.5 text-xs font-medium text-primary transition-colors hover:border-accent-violet/65 hover:bg-accent-violet/18 disabled:cursor-not-allowed disabled:opacity-45"
          >
            {pinLoading ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin text-accent-violet" aria-hidden="true" />
            ) : (
              <Pin className="h-3.5 w-3.5 text-accent-violet" aria-hidden="true" />
            )}
            <span>{pinLoading ? '生成提案…' : '钉选为 /radar 组合配方'}</span>
          </button>
          <button
            type="button"
            onClick={onClear}
            className="rounded-md border border-border-strong bg-elevated px-2.5 py-1 text-xs text-secondary hover:bg-hover hover:text-primary"
          >
            关闭对比
          </button>
        </div>
      </div>

      {pinDisabledForDevOnly ? (
        <div
          data-testid="pin-dev-only-disabled-hint"
          className="tb-porcelain border-warn/30 px-3 py-2 text-xs text-warn"
        >
          当前组合含未晋升策略（Dev 样本内试算）：仅限研究评估，已禁用钉选至 /radar 今日决策台。
        </div>
      ) : (
        pinDisabledForDaily && (
          <div
            data-testid="pin-daily-disabled-hint"
            className="tb-porcelain border-warn/30 px-3 py-2 text-xs text-warn"
          >
            当前为日频再平衡：今日决策预设仅支持月频（monthly）或周频（weekly），请切换后钉选。
          </div>
        )
      )}

      {activePinError && (
        <div role="alert" className="rounded-lg border border-neg/35 bg-neg/[0.08] px-3.5 py-2.5 text-neg">
          钉选提案生成失败：{activePinError}
        </div>
      )}

      {activePinProposal && (
        <div data-testid="combiner-pin-confirm-slot" className="tb-porcelain p-2">
          <AiActionConfirmCard proposal={activePinProposal} onResolved={handlePinResolved} />
        </div>
      )}

      {combineQuery.isError && (
        <div role="alert" className="rounded-lg border border-neg/35 bg-neg/[0.08] px-3.5 py-2.5 text-neg">
          多策略组合试算失败：{combineQuery.error instanceof Error ? combineQuery.error.message : '未知错误'}
        </div>
      )}

      {/* 4-KPI Strip (when `/api/strategies/combine` responds) */}
      {combineData && cm && (
        <div
          aria-label="组合核心指标带"
          className="grid grid-cols-2 gap-2.5 lg:grid-cols-4 tabular-nums"
        >
          <div className="tb-porcelain p-3">
            <div className="text-secondary">组合夏普 & ΔSharpe</div>
            <div className="mt-1 flex items-baseline gap-2 font-mono">
              <span className="text-heading font-semibold text-primary">
                {fmtFixed(cm.hac_sharpe, 2, true)}
              </span>
              {isFiniteNum(combineData.delta_vs_avg_sharpe) && (
                <span className={cn('text-xs font-semibold', combineData.delta_vs_avg_sharpe >= 0 ? 'text-pos' : 'text-neg')}>
                  {combineData.delta_vs_avg_sharpe >= 0 ? '+' : ''}
                  {combineData.delta_vs_avg_sharpe.toFixed(2)} vs 均值
                </span>
              )}
            </div>
            <div className="mt-0.5 font-mono text-muted">
              年化 {fmtPctVal(cm.cagr_pct, 2, true)} · 波动 {fmtPctVal(cm.ann_vol_pct, 1)}
            </div>
          </div>

          <div className="tb-porcelain p-3">
            <div className="text-secondary">组合最大回撤 & 降幅</div>
            <div className="mt-1 flex items-baseline gap-2 font-mono">
              <span className="text-heading font-semibold text-neg">
                -{Math.abs(cm.max_dd_pct).toFixed(1)}%
              </span>
              {isFiniteNum(combineData.delta_vs_best_single_dd_pp) && (
                <span
                  className={cn(
                    'text-xs font-semibold',
                    combineData.delta_vs_best_single_dd_pp >= 0 ? 'text-pos' : 'text-warn',
                  )}
                >
                  降幅 {fmtPpVal(combineData.delta_vs_best_single_dd_pp, 1, true)}
                </span>
              )}
            </div>
            <div className="mt-0.5 font-mono text-muted">
              最长水下 {cm.tuw_max_sessions} 日 · 均暴露 {cm.avg_exposure_pct.toFixed(0)}%
            </div>
          </div>

          <div className="tb-porcelain p-3">
            <div className="text-secondary">有效独立押注 N_eff / K</div>
            <div className="mt-1 flex items-baseline gap-1.5 font-mono">
              <span className="text-heading font-semibold text-info">
                {isFiniteNum(div?.n_eff) ? div.n_eff.toFixed(2) : '—'}
              </span>
              <span className="text-muted">/ {div?.n_strategies ?? combineData.strategies.length}</span>
            </div>
            <div className="mt-0.5 font-mono text-muted">
              独立度 {isFiniteNum(div?.n_eff_ratio) ? `${(div.n_eff_ratio * 100).toFixed(0)}%` : '—'}
            </div>
          </div>

          <div className="tb-porcelain p-3">
            <div className="text-secondary">分散增益比</div>
            <div className="mt-1 flex items-baseline gap-1.5 font-mono">
              <span className="text-heading font-semibold text-pos">
                {isFiniteNum(div?.diversification_ratio) ? `${div.diversification_ratio.toFixed(2)}×` : '—'}
              </span>
            </div>
            <div className="mt-0.5 font-mono text-muted">
              {isFiniteNum(combineData.combined_target_exposure)
                ? !allPromotedVerified
                  ? `Dev 期末快照 (${combineData.common_end ?? combineData.dates[combineData.dates.length - 1] ?? '—'}) · 仅供研究，禁实盘`
                  : `当前合并敞口 ${(combineData.combined_target_exposure * (combineData.combined_target_exposure <= 1.5 ? 100 : 1)).toFixed(1)}%`
                : '严格因果滚动协方差'}
            </div>
          </div>
        </div>
      )}

      {/* Synced 2-Pane Portfolio vs Individual Equity & Drawdown */}
      {syncedPanes.length >= 2 && (
        <SyncedPaneGroup
          panes={syncedPanes}
          range={range}
          rangeOptions={TEARSHEET_RANGE_OPTIONS}
          onRangeChange={setRange}
          priceScaleMode={scaleMode}
          onPriceScaleModeChange={setScaleMode}
          showZones={showZones}
          onShowZonesChange={crisisZones.length > 0 ? setShowZones : undefined}
        />
      )}

      {/* Merged ETF Asset Allocation Ribbon (`combined_symbol_weights` + `cash_weight`) */}
      {combineData && (alloc.entries.length > 0 || alloc.cashWeight != null) && (
        <div
          aria-label="组合标的权重分配条"
          className="tb-porcelain flex flex-col gap-2 p-3"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="font-semibold text-primary">
              {!allPromotedVerified ? `Dev 期末底层 ETF 权重（${combineData.common_end ?? '—'} · 仅供研究）` : '合并底层 ETF 目标权重（含现金）'}
            </span>
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1 font-mono text-xs text-secondary tabular-nums">
              {exposureBreakdown.risky != null && (
                <span>
                  权益风险敞口 <strong className="text-primary">{fmtFracPct(exposureBreakdown.risky, 1)}</strong>
                </span>
              )}
              {exposureBreakdown.bond != null && (
                <span>
                  防守债券 <strong className="text-info">{fmtFracPct(exposureBreakdown.bond, 1)}</strong>
                </span>
              )}
              {exposureBreakdown.cash != null && (
                <span>
                  现金 <strong className="text-muted">{fmtFracPct(exposureBreakdown.cash, 1)}</strong>
                </span>
              )}
            </div>
          </div>
          <div className="flex h-3 w-full overflow-hidden rounded-full border border-border bg-surface">
            {alloc.entries.map((entry, idx) => (
              <div
                key={entry.symbol}
                title={`${entry.symbol} ${fmtFracPct(entry.weight, 1)}`}
                style={{
                  width: `${clampPct(entry.weight)}%`,
                  backgroundColor: CATEGORICAL_8[idx % CATEGORICAL_8.length],
                }}
                className="h-full transition-all"
              />
            ))}
            {alloc.cashWeight != null && alloc.cashWeight > 0.001 && (
              <div
                title={`现金 ${fmtFracPct(alloc.cashWeight, 1)}`}
                style={{ width: `${clampPct(alloc.cashWeight)}%` }}
                className="h-full bg-slate-400/50"
              />
            )}
          </div>
          <div className="flex flex-wrap items-center gap-x-3.5 gap-y-1 tabular-nums">
            {alloc.entries.map((entry, idx) => (
              <button
                key={entry.symbol}
                type="button"
                onClick={() => openQuickFact(entry.symbol)}
                className="inline-flex items-center gap-1.5 text-secondary hover:text-primary"
              >
                <span
                  aria-hidden="true"
                  className="h-2 w-2 rounded-full"
                  style={{ backgroundColor: CATEGORICAL_8[idx % CATEGORICAL_8.length] }}
                />
                <span className="font-mono font-semibold text-primary">{entry.symbol}</span>
                <span className="font-mono">{fmtFracPct(entry.weight, 0)}</span>
              </button>
            ))}
            {alloc.cashWeight != null && (
              <span className="inline-flex items-center gap-1.5 text-muted">
                <span aria-hidden="true" className="h-2 w-2 rounded-full bg-slate-600" />
                <span className="font-mono">现金 {fmtFracPct(alloc.cashWeight, 0)}</span>
              </span>
            )}
          </div>
        </div>
      )}

      {/* Bottom Split: Left Strategy Weights & Risk Contributions Table | Right Ledoit-Wolf Correlation Heatmap */}
      <div className="grid gap-3 2xl:grid-cols-2">
        <div className="tb-porcelain min-w-0 overflow-x-auto">
          {combineData ? (
            <table className="w-full min-w-[460px] border-collapse text-xs tabular-nums" aria-label="多策略核心指标并排表">
              <thead className="border-b border-border bg-elevated text-xs text-secondary">
                <tr>
                  <th className="h-9 px-2.5 text-left font-medium whitespace-nowrap">策略</th>
                  <th className="h-9 px-2 text-right font-medium whitespace-nowrap">权重</th>
                  <th className="h-9 px-2 text-right font-medium whitespace-nowrap">风险贡献</th>
                  <th className="h-9 px-2 text-right font-medium whitespace-nowrap">年化</th>
                  <th className="h-9 px-2 text-right font-medium whitespace-nowrap">总夏普</th>
                  <th className="h-9 px-2.5 text-right font-medium whitespace-nowrap">最大回撤</th>
                </tr>
              </thead>
              <tbody>
                <tr className="h-9 border-b border-border bg-pos/[0.08] font-semibold">
                  <td className="px-2.5 py-1.5 text-primary whitespace-nowrap">
                    <span
                      className="mr-1.5 inline-block h-2.5 w-2.5 rounded-full"
                      style={{ backgroundColor: CHART_COLORS.stageB }}
                    />
                    合并组合
                  </td>
                  <td className="px-2 py-1.5 text-right font-mono text-primary whitespace-nowrap">100%</td>
                  <td className="px-2 py-1.5 text-right font-mono text-primary whitespace-nowrap">100%</td>
                  <td className="px-2 py-1.5 text-right font-mono text-pos whitespace-nowrap">{fmtPctVal(cm?.cagr_pct, 1, true)}</td>
                  <td className="px-2 py-1.5 text-right font-mono text-primary whitespace-nowrap">{fmtFixed(cm?.hac_sharpe, 2, true)}</td>
                  <td className="px-2.5 py-1.5 text-right font-mono text-neg whitespace-nowrap">
                    {cm ? `-${Math.abs(cm.max_dd_pct).toFixed(1)}%` : '—'}
                  </td>
                </tr>
                {combineData.strategies.map((st, idx) => {
                  const im = combineData.individual_metrics?.[st.key]
                  const rawW = combineData.latest_weights?.[st.key]
                  const rawRc = combineData.risk_contributions_pct?.[st.key]
                  return (
                    <tr key={st.strategy_id} className="h-9 border-b border-border last:border-b-0">
                      <td className="max-w-[144px] truncate px-2.5 py-1.5 text-primary" title={`${st.name} (${st.key})`}>
                        <span
                          className="mr-1.5 inline-block h-2.5 w-2.5 rounded-full"
                          style={{ backgroundColor: CATEGORICAL_8[(idx + 1) % CATEGORICAL_8.length] }}
                        />
                        <span className="font-medium">{st.name || st.key}</span>
                      </td>
                      <td className="px-2 py-1.5 text-right font-mono text-primary whitespace-nowrap">
                        {isFiniteNum(rawW) ? `${(rawW <= 1.01 ? rawW * 100 : rawW).toFixed(1)}%` : '—'}
                      </td>
                      <td className="px-2 py-1.5 text-right font-mono text-secondary whitespace-nowrap">
                        {isFiniteNum(rawRc) ? `${rawRc.toFixed(1)}%` : '—'}
                      </td>
                      <td
                        className={cn(
                          'px-2 py-1.5 text-right font-mono whitespace-nowrap',
                          im?.cagr_pct == null ? 'text-muted' : im.cagr_pct > 0 ? 'text-pos' : im.cagr_pct < 0 ? 'text-neg' : 'text-primary',
                        )}
                      >
                        {fmtPctVal(im?.cagr_pct, 1, true)}
                      </td>
                      <td className="px-2 py-1.5 text-right font-mono whitespace-nowrap">{fmtFixed(im?.hac_sharpe, 2, true)}</td>
                      <td className="px-2.5 py-1.5 text-right font-mono text-neg whitespace-nowrap">
                        {im ? `-${Math.abs(im.max_dd_pct).toFixed(1)}%` : '—'}
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          ) : (
            <table className="w-full min-w-[440px] border-collapse text-xs tabular-nums" aria-label="多策略核心指标并排表">
              <thead className="border-b border-border bg-surface text-xs text-secondary">
                <tr>
                  <th className="h-9 px-2.5 text-left font-medium whitespace-nowrap">策略</th>
                  <th className="h-9 px-2 text-right font-medium whitespace-nowrap">年化 CAGR</th>
                  <th className="h-9 px-2 text-right font-medium whitespace-nowrap">超额收益</th>
                  <th className="h-9 px-2 text-right font-medium whitespace-nowrap">总夏普</th>
                  <th className="h-9 px-2.5 text-right font-medium whitespace-nowrap">最大回撤</th>
                </tr>
              </thead>
              <tbody>
                {(compareQuery.data?.items ??
                  ids
                    .map((id) => rowMap.get(id))
                    .filter((r): r is EnrichedStrategyRow => r != null)
                    .map((r) => ({
                      strategy_id: r.rec.id,
                      strategy_key: r.group.key,
                      version: r.rec.version,
                      cagr_b_pct: r.cagrBPct,
                      active_cagr_pp: r.activeCagrPp,
                      hac_sharpe_b: r.sharpeB,
                      mdd_b_pct: r.mddBPct,
                    }))
                ).map((it, idx) => (
                  <tr key={it.strategy_id} className="h-9 border-b border-border last:border-b-0">
                    <td className="max-w-[150px] truncate px-2.5 py-1.5 font-mono text-primary whitespace-nowrap">
                      <span
                        className="mr-1.5 inline-block h-2.5 w-2.5 rounded-full"
                        style={{ backgroundColor: CATEGORICAL_8[idx % CATEGORICAL_8.length] }}
                      />
                      {it.strategy_key} v{it.version}
                    </td>
                    <td
                      className={cn(
                        'px-2 py-1.5 text-right font-mono whitespace-nowrap',
                        it.cagr_b_pct == null
                          ? 'text-muted'
                          : it.cagr_b_pct > 0
                            ? 'text-pos'
                            : it.cagr_b_pct < 0
                              ? 'text-neg'
                              : 'text-primary',
                      )}
                    >
                      {fmtPctVal(it.cagr_b_pct, 2, true)}
                    </td>
                    <td className="px-2 py-1.5 text-right font-mono whitespace-nowrap">{fmtPpVal(it.active_cagr_pp, 2, true)}</td>
                    <td className="px-2 py-1.5 text-right font-mono whitespace-nowrap">{fmtFixed(it.hac_sharpe_b, 2, true)}</td>
                    <td className="px-2.5 py-1.5 text-right font-mono text-neg whitespace-nowrap">
                      {it.mdd_b_pct != null ? `-${Math.abs(it.mdd_b_pct).toFixed(1)}%` : '—'}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>

        {/* Ledoit-Wolf Shrunk Correlation Heatmap */}
        {corrInfo && corrInfo.matrix && corrInfo.matrix.length >= 2 && (
          <div
            aria-label="策略相关性热力矩阵"
            className="tb-porcelain min-w-0 flex flex-col gap-2 p-3"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <span className="font-semibold text-primary">
                  {corrInfo.isLegacy ? '策略相关性矩阵' : 'Ledoit-Wolf 策略相关性热力图'}
                </span>
                {isFiniteNum(corrInfo.shrinkageDelta) && (
                  <span className="font-mono text-muted">δ={corrInfo.shrinkageDelta.toFixed(2)}</span>
                )}
              </div>
              {corrInfo.hasToggle &&
                (corrInfo.isLegacy ? (
                  <Segmented
                    ariaLabel="相关性矩阵口径"
                    value={legacyCorrBasis}
                    options={LEGACY_CORR_OPTIONS}
                    onChange={setLegacyCorrBasis}
                    size="xs"
                  />
                ) : (
                  <Segmented
                    ariaLabel="相关性收缩口径"
                    value={corrMethod}
                    options={CORR_METHOD_OPTIONS}
                    onChange={setCorrMethod}
                    size="xs"
                  />
                ))}
            </div>

            <div className="overflow-x-auto">
              <table
                className="w-full border-separate border-spacing-1 font-mono text-xs tabular-nums"
                aria-label="策略相关性矩阵表"
              >
                <thead>
                  <tr className="text-secondary">
                    <th className="px-2 py-1 text-left font-normal" />
                    {corrInfo.keys.map((lb) => (
                      <th key={lb} className="max-w-[100px] truncate px-2 py-1 text-right font-normal" title={lb}>
                        {lb}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {corrInfo.keys.map((lb, rIdx) => (
                    <tr key={lb}>
                      <td className="max-w-[100px] truncate px-2 py-1 text-secondary" title={lb}>
                        {lb}
                      </td>
                      {corrInfo.keys.map((_, cIdx) => {
                        const rho = corrInfo.matrix[rIdx]?.[cIdx] ?? null
                        return (
                          <td
                            key={`${rIdx}-${cIdx}`}
                            style={darkCorrCellStyle(rho, rIdx === cIdx)}
                            className="rounded px-2 py-1.5 text-right"
                          >
                            {rIdx === cIdx ? '1.00' : rho != null && Number.isFinite(rho) ? rho.toFixed(2) : '—'}
                          </td>
                        )
                      })}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}
      </div>
    </section>
    </DraggableContextBlock>
  )
}
