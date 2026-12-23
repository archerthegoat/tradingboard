import { memo, useMemo, useState } from 'react'
import type { SectorRow } from '@/api/queries'
import { type ObsidianBadgeTone, Segmented, StatusBadge } from '@/components/Primitives'
import { TelemetryPlate } from '@/components/TelemetryPlate'
import { changeColor, money } from '@/lib/format'
import { cn } from '@/lib/utils'
import { isNum } from '@/pages/market/marketFormat'
import {
  describeAssetClassBadge,
  describeFlowSource,
  FLOW_REGIME_META,
  type FlowRegimeKey,
  formatBasketTooltip,
  formatSectorIdentity,
  isCoverageIncomplete,
  resolveAssetClass,
  resolveFlowRegime,
} from './sectorDisplay'

export type FlowWindowMode = 'dual' | '1d' | '5d'
type RegimeFilter = 'all' | Exclude<FlowRegimeKey, 'unavailable'>

const WINDOW_OPTIONS: readonly { value: FlowWindowMode; label: string }[] = [
  { value: '1d', label: '1D 当日' },
  { value: '5d', label: '5D 累计' },
  { value: 'dual', label: '双窗对比' },
]

const REGIME_FILTER_OPTIONS: readonly { value: RegimeFilter; label: string }[] = [
  { value: 'all', label: '全部' },
  { value: 'sustained_inflow', label: '持续流入 1D+5D+' },
  { value: 'short_bounce', label: '短线回流 1D+5D−' },
  { value: 'distribution', label: '高位派发 1D−5D+' },
  { value: 'sustained_outflow', label: '持续流出 1D−5D−' },
]

const FLOW_EXPLAINER_STEPS = [
  '与价格轮动完全解耦：本视图仅追踪长桥盘中大单主动净流向，与 RRG / 1M×3M 价格强弱分开判读，避免单日资金噪声污染中周期轮动趋势。',
  '四态资金流向体制：持续流入 (1D+5D+) = 当日与 5 日同步承接；短线回流 (1D+5D−) = 单日试探翻红；高位派发 (1D−5D+) = 5 日累计为正但当日转负，留意逢高兑现；持续流出 (1D−5D−) = 主动抛压延续。',
  '来源透明标注：实盘 ETF 标注「ETF 实盘大单」，自建篮子按成分采集比例标注「篮子覆盖率 xx%」；缺失快照严格留灰标注「无快照（不补零）」，不代表一级市场官方申赎。',
] as const

function DivergingBar({
  value,
  maxAbs,
  label,
  subText,
  compact = false,
}: {
  value: number | null | undefined
  maxAbs: number
  label: string
  subText?: string | null
  compact?: boolean
}) {
  const valid = isNum(value)
  const isPos = valid && value >= 0
  const halfPct = valid && maxAbs > 0 ? Math.min(50, Math.max(value === 0 ? 0 : 2.5, (Math.abs(value) / maxAbs) * 50)) : 0

  return (
    <div className={cn('grid items-center gap-2', compact ? 'grid-cols-[26px_1fr_114px]' : 'grid-cols-[30px_1fr_126px]')}>
      <span className="font-mono text-xs text-muted">{label}</span>
      <div className="relative h-3.5 w-full overflow-hidden rounded bg-canvas ring-1 ring-inset ring-border">
        <span aria-hidden="true" className="absolute inset-y-0 left-1/2 w-px bg-border-strong" />
        {valid ? (
          halfPct > 0 && (
            <div
              aria-hidden="true"
              data-bar-dir={isPos ? 'pos' : 'neg'}
              className={cn(
                'absolute inset-y-0.5 rounded-sm transition-[width,left] duration-200',
                isPos ? 'bg-emerald-400/80' : 'bg-rose-400/80',
              )}
              style={
                isPos
                  ? { left: '50%', width: `${halfPct.toFixed(1)}%` }
                  : { left: `${(50 - halfPct).toFixed(1)}%`, width: `${halfPct.toFixed(1)}%` }
              }
            />
          )
        ) : (
          <div className="flex h-full items-center justify-center text-xs text-muted">
            <span className="px-1">无快照</span>
          </div>
        )}
      </div>
      <div className="flex items-baseline justify-end gap-1.5 font-mono text-xs tabular-nums whitespace-nowrap">
        <span className={cn('font-medium', valid ? changeColor(value) : 'text-muted')}>
          {valid ? money(value) : '—'}
        </span>
        {subText && <span className="text-muted">{subText}</span>}
      </div>
    </div>
  )
}

export const SectorCapitalFlowPanel = memo(function SectorCapitalFlowPanel({
  rows,
  groupLabel,
  flowsConnected,
  hovered,
  selected,
  onHover,
  onSelect,
  className,
}: {
  rows: readonly SectorRow[]
  groupLabel: string
  flowsConnected: boolean
  hovered?: string | null
  selected?: string | null
  onHover?: (symbol: string | null) => void
  onSelect: (symbol: string) => void
  className?: string
}) {
  const [mode, setMode] = useState<FlowWindowMode>('dual')
  const [regimeFilter, setRegimeFilter] = useState<RegimeFilter>('all')

  const enriched = useMemo(
    () =>
      rows.map((row) => {
        const assetClass = resolveAssetClass(row)
        const regime = resolveFlowRegime(row)
        const source = describeFlowSource({ ...row, asset_class: assetClass })
        const identity = formatSectorIdentity(row.symbol, row.label, row.short_label)
        return { row, assetClass, regime, source, identity }
      }),
    [rows],
  )

  const counts = useMemo(() => {
    const c: Record<FlowRegimeKey, number> = {
      sustained_inflow: 0,
      short_bounce: 0,
      distribution: 0,
      sustained_outflow: 0,
      unavailable: 0,
    }
    for (const item of enriched) c[item.regime] += 1
    return c
  }, [enriched])

  const filtered = useMemo(() => {
    const list =
      regimeFilter === 'all' ? enriched : enriched.filter((item) => item.regime === regimeFilter)
    return [...list].sort((a, b) => {
      const av = mode === '1d' ? a.row.large_net : mode === '5d' ? a.row.large_net_5d : (a.row.large_net_5d ?? a.row.large_net)
      const bv = mode === '1d' ? b.row.large_net : mode === '5d' ? b.row.large_net_5d : (b.row.large_net_5d ?? b.row.large_net)
      if (av == null && bv == null) return a.row.symbol.localeCompare(b.row.symbol)
      if (av == null) return 1
      if (bv == null) return -1
      return bv - av
    })
  }, [enriched, mode, regimeFilter])

  const maxAbs1d = useMemo(
    () => Math.max(1_000_000, ...enriched.map((i) => (isNum(i.row.large_net) ? Math.abs(i.row.large_net) : 0))),
    [enriched],
  )
  const maxAbs5d = useMemo(
    () => Math.max(1_000_000, ...enriched.map((i) => (isNum(i.row.large_net_5d) ? Math.abs(i.row.large_net_5d) : 0))),
    [enriched],
  )

  const verdict = useMemo<{ headline: string; tone: ObsidianBadgeTone }>(() => {
    const activeTotal =
      counts.sustained_inflow + counts.short_bounce + counts.distribution + counts.sustained_outflow
    if (activeTotal === 0) {
      return {
        headline: flowsConnected
          ? `${groupLabel} 暂无有效 1D/5D 大单快照（严格留空不补零）`
          : `长桥盘中大单代理未连接，${groupLabel} 暂不展示伪造资金流`,
        tone: 'stale',
      }
    }
    const suffix = counts.unavailable > 0 ? ` · ${counts.unavailable} 项无快照` : ''
    const summary = `${groupLabel}：持续流入 ${counts.sustained_inflow} · 短线回流 ${counts.short_bounce} · 高位派发 ${counts.distribution} · 持续流出 ${counts.sustained_outflow}${suffix}`
    if (counts.sustained_inflow > counts.sustained_outflow && counts.sustained_inflow >= counts.distribution) {
      return { headline: summary, tone: 'pos' }
    }
    if (counts.sustained_outflow > counts.sustained_inflow) {
      return { headline: summary, tone: 'neg' }
    }
    if (counts.distribution > 0) {
      return { headline: summary, tone: 'warn' }
    }
    return { headline: summary, tone: 'info' }
  }, [counts, flowsConnected, groupLabel])

  const topInflow = useMemo(() => {
    const pos = enriched
      .filter((i) => isNum(i.row.large_net_5d) && i.row.large_net_5d > 0)
      .sort((a, b) => (b.row.large_net_5d ?? 0) - (a.row.large_net_5d ?? 0))[0]
    return pos ? `${pos.identity.dual} ${money(pos.row.large_net_5d)}` : null
  }, [enriched])

  const topOutflow = useMemo(() => {
    const neg = enriched
      .filter((i) => isNum(i.row.large_net_5d) && i.row.large_net_5d < 0)
      .sort((a, b) => (a.row.large_net_5d ?? 0) - (b.row.large_net_5d ?? 0))[0]
    return neg ? `${neg.identity.dual} ${money(neg.row.large_net_5d)}` : null
  }, [enriched])

  return (
    <TelemetryPlate
      title="板块大单资金流（1D 当日 vs 5D 累计）"
      subtitle="长桥盘中大单代理 · 非官方申赎"
      ariaLabel="板块资金流对比"
      verdictHeadline={verdict.headline}
      verdictTone={verdict.tone}
      explainerTitle="板块 1D vs 5D 资金流 · 怎么看"
      explainerSteps={FLOW_EXPLAINER_STEPS}
      chartFocus={{
        chartId: 'sectors-capital-flow',
        title: `板块大单资金流对比（${groupLabel}）`,
        summaryMetrics: {
          group: groupLabel,
          flows_connected: flowsConnected ? 'connected' : 'disconnected',
          sustained_inflow: counts.sustained_inflow,
          short_bounce: counts.short_bounce,
          distribution: counts.distribution,
          sustained_outflow: counts.sustained_outflow,
          unavailable: counts.unavailable,
          top_5d_inflow: topInflow,
          top_5d_outflow: topOutflow,
        },
      }}
      actions={
        <Segmented<FlowWindowMode>
          ariaLabel="资金流时间窗口"
          value={mode}
          options={WINDOW_OPTIONS}
          onChange={setMode}
          size="xs"
        />
      }
      className={className}
    >
      <div className="flex flex-col gap-3">
        <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
          <div role="group" aria-label="资金流体制筛选" className="flex flex-wrap items-center gap-1.5">
            {REGIME_FILTER_OPTIONS.map((opt) => {
              const cnt = opt.value === 'all' ? enriched.length : counts[opt.value]
              const active = regimeFilter === opt.value
              return (
                <button
                  key={opt.value}
                  type="button"
                  aria-pressed={active}
                  onClick={() => setRegimeFilter(opt.value)}
                  className={cn(
                    'inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-xs whitespace-nowrap transition-colors',
                    active
                      ? 'border-sky-400/50 bg-sky-500/15 font-medium text-sky-200'
                      : 'border-border bg-canvas/70 text-secondary hover:text-primary',
                  )}
                >
                  <span>{opt.label}</span>
                  <span className="font-mono tabular-nums opacity-75">{cnt}</span>
                </button>
              )
            })}
          </div>
          <span className="text-muted">中轴 = 0 · 右绿净流入 / 左红净流出</span>
        </div>

        {!flowsConnected && (
          <div className="rounded-md border border-dashed border-border-strong bg-canvas/80 px-3 py-2 text-xs text-secondary">
            长桥盘中大单流向服务当前未连接；下方如实展示已有缓存或无快照标注，绝不以 0 替代缺失数据。
          </div>
        )}

        {filtered.length === 0 ? (
          <div className="flex h-28 items-center justify-center rounded-md border border-dashed border-border bg-canvas text-xs text-muted">
            当前筛选体制下暂无板块记录
          </div>
        ) : (
          <div
            data-testid="sector-capital-flow-list"
            data-flow-mode={mode}
            className="flex flex-col divide-y divide-border rounded-lg border border-border bg-canvas/55"
          >
            {filtered.map(({ row, assetClass, regime, source, identity }) => {
              const regimeMeta = FLOW_REGIME_META[regime]
              const classBadge = describeAssetClassBadge(assetClass)
              const isSelected = selected === row.symbol
              const isHovered = hovered === row.symbol
              const pctDvText = isNum(row.large_net_pct_dv)
                ? `${row.large_net_pct_dv > 0 ? '+' : ''}${row.large_net_pct_dv.toFixed(1)}%DV`
                : null
              const days5Text =
                isNum(row.large_net_5d) && isNum(row.large_net_5d_days)
                  ? `(${Math.round(row.large_net_5d_days)}/5日)`
                  : null

              return (
                <div
                  key={row.symbol}
                  data-flow-symbol={row.symbol}
                  data-flow-regime={regime}
                  onMouseEnter={() => onHover?.(row.symbol)}
                  onMouseLeave={() => onHover?.(null)}
                  onClick={() => onSelect(row.symbol)}
                  className={cn(
                    'flex cursor-pointer flex-col gap-1.5 px-3 py-2.5 transition-colors',
                    isSelected
                      ? 'bg-hover ring-1 ring-inset ring-sky-400/40'
                      : isHovered
                        ? 'bg-hover/70'
                        : 'hover:bg-hover/45',
                  )}
                >
                  <div className="flex min-w-0 flex-wrap items-center justify-between gap-1.5">
                    <div className="flex min-w-0 flex-wrap items-center gap-1.5">
                      <span
                        className="inline-flex items-baseline gap-1.5 text-table"
                        title={assetClass === 'basket' ? formatBasketTooltip(row.symbol, row.label) : identity.dual}
                      >
                        <span className="font-medium text-primary">{identity.name}</span>
                        <span className="text-xs text-muted">·</span>
                        <span className="font-mono text-xs text-secondary">{identity.code}</span>
                      </span>
                      <StatusBadge tone={classBadge.tone} title={classBadge.title}>
                        {classBadge.label}
                      </StatusBadge>
                      {isCoverageIncomplete(row) && (
                        <span
                          data-incomplete="true"
                          aria-label={`覆盖${row.bar_coverage_pct != null ? `${Math.round(row.bar_coverage_pct)}%` : '不足'}`}
                          title={`K线覆盖不足 · 当前覆盖 ${row.bar_coverage_pct != null ? `${Math.round(row.bar_coverage_pct)}%` : '—'}`}
                          className="font-mono text-xs text-muted tabular-nums"
                        >
                          覆盖{row.bar_coverage_pct != null ? `${Math.round(row.bar_coverage_pct)}%` : '—'}
                        </span>
                      )}
                    </div>
                    <div className="flex flex-wrap items-center gap-1.5">
                      <StatusBadge tone={regimeMeta.tone} title={regimeMeta.desc}>
                        {regimeMeta.badge}
                      </StatusBadge>
                      <StatusBadge tone={source.tone} title={source.title}>
                        {source.label}
                      </StatusBadge>
                    </div>
                  </div>

                  <div className="flex min-w-0 flex-col gap-1">
                    {(mode === 'dual' || mode === '1d') && (
                      <DivergingBar
                        value={row.large_net}
                        maxAbs={maxAbs1d}
                        label="1D"
                        subText={pctDvText}
                        compact={mode === 'dual'}
                      />
                    )}
                    {(mode === 'dual' || mode === '5d') && (
                      <DivergingBar
                        value={row.large_net_5d}
                        maxAbs={maxAbs5d}
                        label="5D"
                        subText={days5Text}
                        compact={mode === 'dual'}
                      />
                    )}
                  </div>
                </div>
              )
            })}
          </div>
        )}
      </div>
    </TelemetryPlate>
  )
})
