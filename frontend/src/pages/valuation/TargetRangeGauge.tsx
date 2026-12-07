import { Archive } from 'lucide-react'
import { useState } from 'react'
import type { DossierSummaryItem, DossierViewResponse, ValuationFactsRow } from '@/api/queries'
import { changeColor, price } from '@/lib/format'
import { cn } from '@/lib/utils'
import { fmtSignedPct, freshnessLabel } from './helpers'

function clamp(v: number, lo: number, hi: number): number {
  return Math.max(lo, Math.min(hi, v))
}

function baseTickPct(bear: number | null, base: number | null, bull: number | null): number {
  if (bear == null || base == null || bull == null || bull <= bear) return 50
  return clamp(((base - bear) / (bull - bear)) * 100, 8, 92)
}

export function TargetRangeMiniGauge({
  summary,
}: {
  summary: DossierSummaryItem | undefined
}) {
  if (!summary) {
    return <span className="text-[11px] text-muted-foreground">—</span>
  }
  const { bear_target: bear, base_target: base, bull_target: bull, range_position_pct: pos, freshness_state } = summary
  const hasRange = bear != null && bull != null && bull > bear && pos != null
  const basePct = baseTickPct(bear, base, bull)
  const clampedPos = pos != null ? clamp(pos, 0, 100) : null
  const belowBear = pos != null && pos < 0
  const aboveBull = pos != null && pos > 100
  const fresh = freshnessLabel(freshness_state)
  const tooltip = hasRange
    ? `Bear ${price(bear)} · 现价 ${price(summary.price)} · Base ${price(base)} · Bull ${price(bull)}（区间位置 ${pos.toFixed(0)}%）`
    : '目标价区间不可用（缺少实时现价或股本数据）'

  return (
    <div className="inline-flex items-center gap-1.5" title={tooltip}>
      {hasRange && clampedPos != null ? (
        <div className="relative flex h-4 w-24 items-center">
          <div className="h-[2px] w-full rounded bg-neutral-300" />
          {/* Bear & Bull end caps */}
          <div className="absolute left-0 h-2 w-[1.5px] bg-neutral-400" />
          <div className="absolute right-0 h-2 w-[1.5px] bg-neutral-400" />
          {/* Base tick */}
          <div
            className="absolute h-2.5 w-[2px] -translate-x-1/2 bg-neutral-600"
            style={{ left: `${basePct}%` }}
          />
          {/* Live price marker */}
          <div
            className={cn(
              'absolute h-2.5 w-2.5 -translate-x-1/2 rounded-full border border-white shadow-xs',
              belowBear
                ? 'bg-emerald-600'
                : aboveBull
                  ? 'bg-red-600'
                  : (summary.base_upside_pct ?? 0) >= 0
                    ? 'bg-emerald-600'
                    : 'bg-amber-600',
            )}
            style={{ left: `${clampedPos}%` }}
          />
          {belowBear && (
            <span className="absolute -left-2 text-[9px] font-bold text-emerald-700" aria-label="低于 Bear">
              ◀
            </span>
          )}
          {aboveBull && (
            <span className="absolute -right-2 text-[9px] font-bold text-red-600" aria-label="高于 Bull">
              ▶
            </span>
          )}
        </div>
      ) : (
        <span className="text-[11px] text-muted-foreground">数据缺</span>
      )}
      {freshness_state !== 'fresh' && (
        <span className={cn('rounded border px-1 py-0 text-[10px] whitespace-nowrap', fresh.cls)}>
          {fresh.text}
        </span>
      )}
    </div>
  )
}

export function TargetRangeTrackCard({
  view,
  row,
  onArchive,
  isArchiving,
}: {
  view: DossierViewResponse
  row: ValuationFactsRow
  onArchive?: () => void
  isArchiving?: boolean
}) {
  const [confirmArchive, setConfirmArchive] = useState(false)
  const { dossier, live } = view
  const bear = live.targets.bear
  const base = live.targets.base
  const bull = live.targets.bull
  const pos = live.range_position_pct
  const hasTrack = bear.target_price != null && bull.target_price != null && bull.target_price > bear.target_price && pos != null
  const basePct = baseTickPct(bear.target_price, base.target_price, bull.target_price)
  const clampedPos = pos != null ? clamp(pos, 2, 98) : 50
  const fresh = freshnessLabel(live.freshness.state)

  const freshnessReasons: string[] = []
  if (live.freshness.earnings_since_research) freshnessReasons.push('财报后未复核')
  if (live.freshness.review_overdue) freshnessReasons.push('超过复核期')
  if (live.freshness.price_drifted && live.freshness.price_drift_pct != null) {
    freshnessReasons.push(`价格漂移 ${fmtSignedPct(live.freshness.price_drift_pct, 1)}`)
  }

  return (
    <section
      aria-label="目标价轨道"
      className="flex flex-col gap-2.5 rounded-lg border bg-background p-3.5 text-xs"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="text-xs font-semibold text-foreground">目标价轨道（实时：TB 现价 vs 已发布档案）</h3>
          <span className="rounded border bg-neutral-50 px-1.5 py-0.5 text-[10px] font-medium tabular-nums">
            档案 v{dossier.version}
          </span>
          {dossier.status === 'archived' && (
            <span className="rounded border border-neutral-300 bg-neutral-100 px-1.5 py-0.5 text-[10px] text-neutral-700">
              已归档
            </span>
          )}
          <span className={cn('rounded border px-1.5 py-0.5 text-[10px] font-medium', fresh.cls)}>
            {fresh.text}
            {freshnessReasons.length > 0 ? ` · ${freshnessReasons.join(' / ')}` : ''}
          </span>
        </div>

        {onArchive && dossier.status === 'active' && (
          <div className="flex items-center gap-1.5">
            {!confirmArchive ? (
              <button
                type="button"
                onClick={() => setConfirmArchive(true)}
                className="inline-flex items-center gap-1 rounded border border-neutral-200 px-2 py-0.5 text-[11px] text-muted-foreground hover:bg-neutral-100 hover:text-foreground"
              >
                <Archive className="h-3 w-3" aria-hidden="true" />
                <span>归档档案</span>
              </button>
            ) : (
              <div className="flex items-center gap-1 rounded border border-amber-300 bg-amber-50 px-2 py-0.5 text-[11px]">
                <span className="text-amber-950">软归档 v{dossier.version}（保留历史）？</span>
                <button
                  type="button"
                  disabled={isArchiving}
                  onClick={() => {
                    setConfirmArchive(false)
                    onArchive()
                  }}
                  className="rounded bg-foreground px-1.5 py-0 text-[10px] text-background hover:opacity-90 disabled:opacity-50"
                >
                  确认
                </button>
                <button
                  type="button"
                  onClick={() => setConfirmArchive(false)}
                  className="rounded border bg-background px-1.5 py-0 text-[10px] text-neutral-700"
                >
                  取消
                </button>
              </div>
            )}
          </div>
        )}
      </div>

      {/* Bear - Price - Base - Bull Visual Track */}
      <div className="rounded-md border bg-neutral-50/60 px-3 py-2.5">
        <div className="grid grid-cols-3 gap-2 tabular-nums">
          <div>
            <div className="text-[11px] text-muted-foreground">
              Bear ({Math.round(dossier.valuation.scenarios.bear.probability * 100)}%)
            </div>
            <div className="text-sm font-semibold">{price(bear.target_price)}</div>
            <div className={cn('text-[11px] font-medium', changeColor(bear.upside_pct))}>
              {fmtSignedPct(bear.upside_pct, 1)}
            </div>
          </div>
          <div className="text-center">
            <div className="text-[11px] text-muted-foreground">
              Base ({Math.round(dossier.valuation.scenarios.base.probability * 100)}%)
            </div>
            <div className="text-sm font-semibold">{price(base.target_price)}</div>
            <div className={cn('text-[11px] font-medium', changeColor(base.upside_pct))}>
              {fmtSignedPct(base.upside_pct, 1)}
            </div>
          </div>
          <div className="text-right">
            <div className="text-[11px] text-muted-foreground">
              Bull ({Math.round(dossier.valuation.scenarios.bull.probability * 100)}%)
            </div>
            <div className="text-sm font-semibold">{price(bull.target_price)}</div>
            <div className={cn('text-[11px] font-medium', changeColor(bull.upside_pct))}>
              {fmtSignedPct(bull.upside_pct, 1)}
            </div>
          </div>
        </div>

        <div className="mt-3">
          {hasTrack ? (
            <div className="relative flex h-6 items-center">
              <div className="h-1.5 w-full rounded-full bg-neutral-200" />
              <div
                className="absolute h-3.5 w-[2px] -translate-x-1/2 bg-neutral-700"
                style={{ left: `${basePct}%` }}
                title={`Base 目标 ${price(base.target_price)}`}
              />
              <div
                className={cn(
                  'absolute flex -translate-x-1/2 flex-col items-center',
                )}
                style={{ left: `${clampedPos}%` }}
              >
                <span
                  className={cn(
                    'h-3 w-3 rounded-full border-2 border-white shadow',
                    pos < 0 ? 'bg-emerald-600' : pos > 100 ? 'bg-red-600' : 'bg-foreground',
                  )}
                />
              </div>
            </div>
          ) : (
            <div className="py-1 text-center text-[11px] text-muted-foreground">
              实时现价或股本缺失，暂无法绘制 Bear → Bull 轨道
            </div>
          )}
          <div className="mt-0.5 flex flex-wrap items-center justify-between gap-2 text-[11px] text-muted-foreground tabular-nums">
            <span>
              现价 <strong className="font-semibold text-foreground">{price(live.price)}</strong>
              {pos != null ? `（区间位置 ${pos.toFixed(1)}%${pos < 0 ? ' · 低于 Bear' : pos > 100 ? ' · 高于 Bull' : ''}）` : ''}
            </span>
            <span>
              概率加权 <strong className="font-semibold text-foreground">{price(live.prob_weighted.target_price)}</strong>{' '}
              <span className={changeColor(live.prob_weighted.upside_pct)}>
                ({fmtSignedPct(live.prob_weighted.upside_pct, 1)})
              </span>
            </span>
          </div>
        </div>
      </div>

      {/* Metadata footer */}
      <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 text-[11px] text-muted-foreground tabular-nums">
        <div className="flex flex-wrap items-center gap-x-2.5 gap-y-0.5">
          {row.analyst_target_median != null && (
            <span>
              分析师中位 <strong className="font-medium text-foreground">{price(row.analyst_target_median)}</strong>
              <span className="ml-1 rounded border border-neutral-300 bg-background px-1 py-0 text-[10px]">非官方</span>
            </span>
          )}
          {dossier.price_at_publish != null && (
            <span>
              发布时价 {price(dossier.price_at_publish)}
              {live.freshness.price_drift_pct != null ? ` → 漂移 ${fmtSignedPct(live.freshness.price_drift_pct, 1)}` : ''}
            </span>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-x-2.5 gap-y-0.5">
          <span>研究截止 {dossier.research_as_of}</span>
          <span>复核期 {dossier.review_by}</span>
          <span>来源 {dossier.source_label}</span>
        </div>
      </div>
    </section>
  )
}
