import { type KeyboardEvent, memo, useMemo, useState } from 'react'
import type {
  RotationExcludedCandidateModel,
  RotationExcludedSectorModel,
  RotationPullbackCandidateModel,
  RotationPullbacksScreen,
} from '@/api/queries'
import { Disclosure, StatusBadge } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { cn } from '@/lib/utils'
import { ToggleChip } from '@/pages/market/marketUi'

const ANCHOR_LABEL: Record<string, string> = {
  ema20: 'EMA20',
  sma50: 'SMA50',
  both: 'EMA20 / SMA50',
}

const VOLUME_META: Record<RotationPullbackCandidateModel['volume_contraction'], { label: string; cls: string }> = {
  dry_up: { label: '缩量', cls: 'text-pos font-medium' },
  elevated: { label: '放量', cls: 'text-warn' },
  unavailable: { label: '暂缺', cls: 'text-muted' },
}

const FLOW_META: Record<RotationPullbackCandidateModel['flow_status'], { label: string; cls: string }> = {
  inflow: { label: '净流入', cls: 'text-pos' },
  neutral: { label: '中性', cls: 'text-secondary' },
  outflow_warning: { label: '流出警示', cls: 'text-neg font-medium' },
}

const STABILIZATION_META: Record<
  RotationPullbackCandidateModel['stabilization_hint'],
  { label: string; cls: string }
> = {
  reclaimed_ema20: { label: '收复 EMA20', cls: 'text-pos' },
  inside_day_tight: { label: '内包收敛', cls: 'text-info' },
  higher_low_touch: { label: '抬高触线', cls: 'text-info' },
  still_pulling_back: { label: '回调中', cls: 'text-secondary' },
}

const EXCLUDED_SECTOR_REASON_ZH: Record<RotationExcludedSectorModel['exclude_reason'], string> = {
  group_excluded: '非目标分组',
  coverage_unavailable: '覆盖缺失',
  coverage_insufficient: '覆盖不足',
  local_hype: '窄涨失真',
  hype_share_high: '情绪占比过高',
  hype_unverified_basket: '篮子窄涨未验',
  rrg_insufficient_history: 'RRG 历史不足',
  not_in_rotation_bucket: '非轮动目标象限',
  breadth_weak: '内部广度偏弱',
}

function scrubHypeKeys(text: string): string {
  return text
    .replace(/\bhype_share_1w\b/gi, '1W 情绪股贡献')
    .replace(/\bhype_unverified_basket\b/gi, '篮子窄涨未验')
    .replace(/\bhype_unverified\b/gi, '篮子窄涨未验')
}

const EXCLUDED_CANDIDATE_REASON_ZH: Record<RotationExcludedCandidateModel['exclude_reason'], string> = {
  non_us_listed: '非美股标的',
  insufficient_bars: 'K线样本不足',
  stale_bars: '行情滞后',
  invalid_ohlc_or_atr: '价格/ATR 异常',
  low_liquidity: '流动性不足',
  tier_unknown: '层级未识别',
  event_gap: '事件跳空',
  trend_broken: '趋势破坏',
  deep_breakdown: '深度破位',
  heavy_distribution: '重度派发',
  pullback_outside_window: '偏离回撤窗口',
  no_anchor_touch: '未回踩均线锚点',
}

function fmtSignedAtr(v: number | null | undefined): string {
  if (v == null || !Number.isFinite(v)) return '—'
  return `${v > 0 ? '+' : ''}${v.toFixed(2)}`
}

function renderTierCell(tier: string) {
  if (tier === 'leader') {
    return <StatusBadge tone="pos">龙头</StatusBadge>
  }
  if (tier === 'speculative') {
    return <StatusBadge tone="warn">高波弱基本面</StatusBadge>
  }
  if (tier === 'core_mid') {
    return <span className="text-secondary">核心</span>
  }
  return <span className="text-muted">—</span>
}

function PullbackCandidatesTable({
  rows,
  onOpenQuickFact,
  emptyText,
}: {
  rows: readonly RotationPullbackCandidateModel[]
  onOpenQuickFact: (symbol: string) => void
  emptyText: string
}) {
  const handleKeyDown = (e: KeyboardEvent<HTMLTableRowElement>, symbol: string) => {
    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault()
      onOpenQuickFact(symbol)
    }
  }

  if (rows.length === 0) {
    return (
      <p className="rounded-md border border-dashed border-border bg-canvas/50 px-3 py-6 text-center text-xs text-muted">
        {emptyText}
      </p>
    )
  }

  return (
    <div className="overflow-x-auto rounded-md border border-border">
      <table className="w-full border-collapse text-xs tabular-nums">
        <thead className="sticky top-0 z-10 bg-surface/95 text-xs text-muted backdrop-blur-md">
          <tr className="border-b border-border">
            <th className="h-9 px-3 text-left font-medium whitespace-nowrap">标的</th>
            <th className="h-9 px-2 text-left font-medium whitespace-nowrap">所属板块</th>
            <th className="h-9 px-2 text-left font-medium whitespace-nowrap">层级</th>
            <th className="h-9 px-2 text-left font-medium whitespace-nowrap">回撤锚点</th>
            <th className="h-9 px-2 text-right font-medium whitespace-nowrap">距 EMA20 ATR</th>
            <th className="h-9 px-2 text-left font-medium whitespace-nowrap">量能</th>
            <th className="h-9 px-2 text-left font-medium whitespace-nowrap">资金流</th>
            <th className="h-9 px-2 text-left font-medium whitespace-nowrap">企稳提示</th>
            <th className="h-9 px-3 text-right font-medium whitespace-nowrap">抗跌度 RR</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => {
            const displayName = row.name?.trim() || row.symbol
            const showSubName = displayName !== row.symbol
            const volMeta = VOLUME_META[row.volume_contraction]
            const flowMeta = FLOW_META[row.flow_status]
            const stabMeta = STABILIZATION_META[row.stabilization_hint]
            const anchorText = row.pullback_anchor ? (ANCHOR_LABEL[row.pullback_anchor] ?? row.pullback_anchor) : '—'

            return (
              <tr
                key={`${row.primary_sector}-${row.symbol}`}
                data-pullback-symbol={row.symbol}
                tabIndex={0}
                title={`点击打开 ${displayName} 标的速览`}
                onClick={() => onOpenQuickFact(row.symbol)}
                onKeyDown={(e) => handleKeyDown(e, row.symbol)}
                className="group h-10 cursor-pointer border-b border-border last:border-b-0 transition-colors hover:bg-hover/65 focus-visible:bg-hover/65 focus-visible:outline-none"
              >
                <td className="px-3 py-2 whitespace-nowrap">
                  <div className="flex items-baseline gap-1.5">
                    <span className="font-mono font-medium text-primary group-hover:text-info">{row.symbol}</span>
                    {showSubName && (
                      <span className="max-w-[140px] truncate text-xs text-muted">{displayName}</span>
                    )}
                  </div>
                </td>
                <td className="px-2 py-2 whitespace-nowrap font-mono text-secondary">{row.primary_sector}</td>
                <td className="px-2 py-2 whitespace-nowrap">{renderTierCell(row.tier)}</td>
                <td className="px-2 py-2 whitespace-nowrap font-mono text-secondary">{anchorText}</td>
                <td
                  className={cn(
                    'px-2 py-2 text-right font-mono whitespace-nowrap',
                    row.dist_ema20_atr >= 0 ? 'text-pos' : row.dist_ema20_atr >= -1 ? 'text-secondary' : 'text-warn',
                  )}
                >
                  {fmtSignedAtr(row.dist_ema20_atr)}
                </td>
                <td className={cn('px-2 py-2 whitespace-nowrap', volMeta.cls)}>{volMeta.label}</td>
                <td className={cn('px-2 py-2 whitespace-nowrap', flowMeta.cls)}>{flowMeta.label}</td>
                <td className={cn('px-2 py-2 whitespace-nowrap', stabMeta.cls)}>{stabMeta.label}</td>
                <td
                  className={cn(
                    'px-3 py-2 text-right font-mono whitespace-nowrap',
                    row.rr != null && row.rr >= 1.5 ? 'font-medium text-pos' : 'text-secondary',
                  )}
                >
                  {row.rr != null && Number.isFinite(row.rr) ? `${row.rr.toFixed(2)}×` : '—'}
                </td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}

function summarizeReasons<T extends string>(
  items: readonly { exclude_reason: T }[],
  labels: Readonly<Record<T, string>>,
): Array<{ key: T; label: string; count: number }> {
  const counts = new Map<T, number>()
  for (const item of items) {
    counts.set(item.exclude_reason, (counts.get(item.exclude_reason) ?? 0) + 1)
  }
  return [...counts.entries()]
    .map(([key, count]) => ({ key, label: labels[key] ?? key, count }))
    .sort((a, b) => b.count - a.count)
}

export const RotationPullbacksPanel = memo(function RotationPullbacksPanel({
  data,
  isPending,
  isError,
  errorMessage,
  onSelectSector,
}: {
  data: RotationPullbacksScreen | null | undefined
  isPending: boolean
  isError: boolean
  errorMessage?: string
  onSelectSector: (symbol: string) => void
}) {
  const { openQuickFact } = useQuickFact()
  const [leadersOnly, setLeadersOnly] = useState(false)
  const [dryUpOnly, setDryUpOnly] = useState(false)

  const candidates = useMemo(() => data?.candidates ?? [], [data?.candidates])
  const filteredCandidates = useMemo(
    () =>
      candidates.filter((row) => {
        if (leadersOnly && row.tier !== 'leader') return false
        if (dryUpOnly && row.volume_contraction !== 'dry_up') return false
        return true
      }),
    [candidates, dryUpOnly, leadersOnly],
  )

  const targetSectors = data?.target_sectors ?? []
  const overextended = data?.overextended_leaders ?? []
  const speculativeWatchlist = data?.speculative_watchlist ?? []
  const excludedSectors = useMemo(() => data?.excluded_sectors ?? [], [data?.excluded_sectors])
  const excludedCandidates = useMemo(() => data?.excluded_candidates ?? [], [data?.excluded_candidates])

  const excludedSectorSummary = useMemo(
    () => summarizeReasons(excludedSectors, EXCLUDED_SECTOR_REASON_ZH),
    [excludedSectors],
  )
  const excludedCandidateSummary = useMemo(
    () => summarizeReasons(excludedCandidates, EXCLUDED_CANDIDATE_REASON_ZH),
    [excludedCandidates],
  )

  if (isPending) {
    return (
      <section aria-label="轮动回调扫描" className="tb-plate flex flex-col gap-3 p-4">
        <div className="h-6 w-52 animate-pulse rounded bg-elevated/70" />
        <div className="h-9 animate-pulse rounded bg-elevated/55" />
        <div className="h-44 animate-pulse rounded bg-surface/80" />
      </section>
    )
  }

  if (isError) {
    return (
      <section aria-label="轮动回调扫描" className="rounded-lg border border-dashed border-border bg-surface p-4 text-table text-neg">
        {errorMessage ?? '轮动回调扫描读取失败'}
      </section>
    )
  }

  if (!data) {
    return (
      <section aria-label="轮动回调扫描" className="rounded-lg border border-dashed border-border bg-surface p-6 text-center text-xs text-muted">
        当前环境暂未启用轮动回调扫描接口（无可用快照）
      </section>
    )
  }

  return (
    <section
      aria-label="轮动回调扫描"
      data-testid="rotation-pullbacks-panel"
      className="tb-plate flex flex-col gap-3 p-4"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border pb-2.5">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="text-table font-semibold text-primary">轮动回调扫描</h3>
          <StatusBadge tone="neutral">仅供研究观察</StatusBadge>
          {data.as_of && <span className="font-mono text-xs text-muted">截至 {data.as_of}</span>}
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          <ToggleChip active={leadersOnly} onClick={() => setLeadersOnly((v) => !v)} tone="info">
            仅龙头
          </ToggleChip>
          <ToggleChip active={dryUpOnly} onClick={() => setDryUpOnly((v) => !v)} tone="info">
            仅缩量
          </ToggleChip>
        </div>
      </div>

      {data.warnings && data.warnings.length > 0 && (
        <div className="rounded-md border border-warn/30 bg-warn/10 px-3 py-1.5 text-xs text-warn">
          {data.warnings.map(scrubHypeKeys).join(' · ')}
        </div>
      )}

      {/* Compact 1-line target sectors strip */}
      <div className="flex flex-col gap-1.5">
        <span className="text-xs text-muted">目标轮动板块</span>
        {targetSectors.length === 0 ? (
          <span className="text-xs text-muted">当前无满足条件的轮动目标板块</span>
        ) : (
          <div
            data-testid="pullback-target-sectors"
            className="flex flex-nowrap items-center gap-1.5 overflow-x-auto pb-1"
          >
            {targetSectors.map((sector) => {
              const bucketLabel = sector.rotation_bucket === 'persistent_leader' ? '持续领涨' : '后排复苏'
              const bucketCls =
                sector.rotation_bucket === 'persistent_leader'
                  ? 'border-pos/35 bg-pos/12 text-pos'
                  : 'border-warn/35 bg-warn/12 text-warn'
              return (
                <button
                  key={sector.symbol}
                  type="button"
                  data-target-sector={sector.symbol}
                  onClick={() => onSelectSector(sector.symbol)}
                  title={`${sector.label} (${sector.symbol}) · ${bucketLabel} · 点击滑出成分抽屉`}
                  className="inline-flex shrink-0 items-center gap-1.5 rounded-full border border-border bg-surface/80 px-2.5 py-1 text-xs whitespace-nowrap transition-colors hover:border-warn/50 hover:bg-hover"
                >
                  <span className="font-medium text-primary">{sector.label || sector.symbol}</span>
                  <span className="font-mono text-muted">{sector.symbol}</span>
                  <span className={cn('rounded border px-1.5 py-0 text-xs', bucketCls)}>{bucketLabel}</span>
                  {sector.stretch_warning && (
                    <span className="text-xs text-warn" title="板块乖离偏高">
                      偏热
                    </span>
                  )}
                </button>
              )
            })}
          </div>
        )}
      </div>

      {/* Main filterable healthy pullback candidates table */}
      <div className="flex flex-col gap-1.5">
        <div className="flex items-center justify-between text-xs text-secondary tabular-nums">
          <span>
            健康回调候选 <strong className="font-mono text-primary">{filteredCandidates.length}</strong>
            {filteredCandidates.length !== candidates.length && (
              <span className="text-muted"> / {candidates.length}</span>
            )}
          </span>
          <span className="text-muted">点击行打开标的速览</span>
        </div>
        <PullbackCandidatesTable
          rows={filteredCandidates}
          onOpenQuickFact={openQuickFact}
          emptyText={
            candidates.length === 0
              ? '当前无满足健康回撤条件的候选标的'
              : '当前筛选条件（仅龙头 / 仅缩量）下暂无匹配候选'
          }
        />
      </div>

      {/* Default-collapsed disclosures */}
      <div className="flex flex-col gap-2">
        <Disclosure
          ariaLabel="超涨偏离龙头"
          label="超涨偏离龙头（不纳入回撤买点）"
          summary={`${overextended.length} 只`}
          defaultOpen={false}
        >
          <PullbackCandidatesTable
            rows={overextended}
            onOpenQuickFact={openQuickFact}
            emptyText="当前无超涨偏离龙头"
          />
        </Disclosure>

        <div
          data-testid="speculative-watchlist-isolation"
          className="rounded-md border border-border-strong bg-surface/70 p-0.5"
        >
          <Disclosure
            ariaLabel="投机隔离池"
            label="投机隔离池（物理隔离 · 不计入健康回调候选）"
            summary={`${speculativeWatchlist.length} 只`}
            defaultOpen={false}
          >
            <PullbackCandidatesTable
              rows={speculativeWatchlist}
              onOpenQuickFact={openQuickFact}
              emptyText="当前投机隔离池为空"
            />
          </Disclosure>
        </div>

        <Disclosure
          ariaLabel="已排除原因汇总"
          label="已排除板块与标的汇总"
          summary={`板块 ${excludedSectors.length} · 标的 ${excludedCandidates.length}`}
          defaultOpen={false}
        >
          <div className="flex flex-col gap-3 text-xs">
            <div className="flex flex-col gap-1.5">
              <span className="font-medium text-secondary">已排除板块 ({excludedSectors.length})</span>
              {excludedSectorSummary.length === 0 ? (
                <span className="text-muted">无排除板块</span>
              ) : (
                <div className="flex flex-wrap gap-1.5">
                  {excludedSectorSummary.map((item) => (
                    <span
                      key={item.key}
                      className="rounded border border-border bg-canvas px-2 py-0.5 text-secondary tabular-nums"
                    >
                      {item.label} <strong className="font-mono text-primary">{item.count}</strong>
                    </span>
                  ))}
                </div>
              )}
              {excludedSectors.length > 0 && (
                <div className="flex flex-wrap gap-x-3 gap-y-1 text-muted">
                  {excludedSectors.slice(0, 12).map((s) => (
                    <span key={`${s.symbol}-${s.exclude_reason}`} className="font-mono">
                      {s.symbol} ({EXCLUDED_SECTOR_REASON_ZH[s.exclude_reason] ?? s.exclude_reason})
                    </span>
                  ))}
                  {excludedSectors.length > 12 && <span>等共 {excludedSectors.length} 项</span>}
                </div>
              )}
            </div>

            <div className="flex flex-col gap-1.5">
              <span className="font-medium text-secondary">已排除标的 ({excludedCandidates.length})</span>
              {excludedCandidateSummary.length === 0 ? (
                <span className="text-muted">无排除标的</span>
              ) : (
                <div className="flex flex-wrap gap-1.5">
                  {excludedCandidateSummary.map((item) => (
                    <span
                      key={item.key}
                      className="rounded border border-border bg-canvas px-2 py-0.5 text-secondary tabular-nums"
                    >
                      {item.label} <strong className="font-mono text-primary">{item.count}</strong>
                    </span>
                  ))}
                </div>
              )}
            </div>
          </div>
        </Disclosure>
      </div>
    </section>
  )
})
