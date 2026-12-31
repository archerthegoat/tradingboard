import { price } from '@/lib/format'
import { cn } from '@/lib/utils'

const isFin = (v: number | null | undefined): v is number => typeof v === 'number' && Number.isFinite(v)
const clamp = (v: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, v))

function fmtDollar(v: number | null | undefined, compact: boolean): string {
  if (!isFin(v)) return '—'
  if (compact) return v >= 100 ? `$${v.toFixed(1)}` : `$${v.toFixed(2)}`
  return `$${price(v)}`
}

function fmtAxisTickDollar(val: number, step: number): string {
  if (step >= 1 && Math.abs(val - Math.round(val)) < 1e-6) {
    return `$${Math.round(val).toLocaleString('en-US')}`
  }
  if (step >= 0.1) {
    return `$${val.toFixed(1)}`
  }
  return `$${val.toFixed(2)}`
}

export type DumbbellAxisTick = {
  value: number
  pct: number
  label: string
}

export function buildNiceAxisTicks(lo: number, hi: number): DumbbellAxisTick[] {
  const span = hi - lo
  if (!Number.isFinite(span) || span <= 1e-6) return []

  const chooseStep = (targetIntervals: number) => {
    const rough = span / targetIntervals
    const mag = 10 ** Math.floor(Math.log10(rough))
    const norm = rough / mag
    const mult = norm <= 1.2 ? 1 : norm <= 2.35 ? 2 : norm <= 3.2 ? 2.5 : norm <= 6 ? 5 : 10
    return mult * mag
  }

  for (const target of [4, 3, 5]) {
    const step = chooseStep(target)
    const first = Math.ceil((lo - 1e-9) / step) * step
    const ticks: DumbbellAxisTick[] = []
    for (let k = 0; k < 12; k += 1) {
      const val = Number((first + k * step).toFixed(6))
      if (val > hi + 1e-9) break
      const pct = ((val - lo) / span) * 100
      if (pct >= 2 && pct <= 98) {
        ticks.push({ value: val, pct: Number(pct.toFixed(2)), label: fmtAxisTickDollar(val, step) })
      }
    }
    if (ticks.length >= 3 && ticks.length <= 5) {
      return ticks
    }
  }

  // Deterministic 4-tick fallback inside [6%, 94%] when span straddles awkward nice boundaries
  const fallbackPcts = [8, 36, 64, 92]
  const fallbackStep = span / 3
  return fallbackPcts.map((p) => {
    const val = lo + (p / 100) * span
    return {
      value: Number(val.toFixed(2)),
      pct: p,
      label: fmtAxisTickDollar(val, fallbackStep >= 2 ? 1 : 0.1),
    }
  })
}

export function buildDumbbellGeometry(params: {
  bear?: number | null
  base?: number | null
  bull?: number | null
  oldBase?: number | null
  currentPrice?: number | null
  compact: boolean
}) {
  const pts = [params.bear, params.base, params.bull, params.oldBase, params.currentPrice].filter(
    (v): v is number => isFin(v) && (!params.compact || v > 0),
  )
  if (pts.length < 2) return null
  const rawLo = Math.min(...pts)
  const rawHi = Math.max(...pts)
  const lo = params.compact
    ? rawLo * 0.94
    : Math.max(0, rawLo - Math.max((rawHi - rawLo) * 0.14, rawLo * 0.05, 1))
  const hi = params.compact
    ? rawHi * 1.06
    : rawHi + Math.max((rawHi - rawLo) * 0.14, rawHi * 0.05, 1)
  const span = Math.max(1e-6, hi - lo)
  const minPct = params.compact ? 3 : 2
  const maxPct = params.compact ? 97 : 98
  const pct = (v: number | null | undefined) =>
    isFin(v) ? clamp(((v - lo) / span) * 100, minPct, maxPct) : null

  return {
    lo,
    hi,
    bearPct: pct(params.bear),
    basePct: pct(params.base),
    bullPct: pct(params.bull),
    oldBasePct: pct(params.oldBase),
    currPct: pct(params.currentPrice),
    ticks: params.compact ? [] : buildNiceAxisTicks(lo, hi),
  }
}

type ScenarioLabelEntry = {
  key: 'bear' | 'base' | 'bull'
  title: string
  valueText: string
  toneClass: string
  pct: number
  tier: number
}

export function assignStaggeredLabelTiers(
  rawEntries: ReadonlyArray<Omit<ScenarioLabelEntry, 'tier'>>,
  minGapPct = 12,
): { entries: ScenarioLabelEntry[]; maxTier: number } {
  const sorted = [...rawEntries].sort((a, b) => a.pct - b.pct)
  const lastPctByTier: number[] = []
  const placed: ScenarioLabelEntry[] = []
  for (const item of sorted) {
    let tier = 0
    while (tier < lastPctByTier.length) {
      const prevPct = lastPctByTier[tier]
      if (prevPct === undefined || Math.abs(item.pct - prevPct) >= minGapPct) break
      tier += 1
    }
    lastPctByTier[tier] = item.pct
    placed.push({ ...item, tier })
  }
  const maxTier = placed.reduce((acc, it) => Math.max(acc, it.tier), 0)
  return { entries: placed, maxTier }
}

function buildPriceFlagAndOutNote(params: {
  currentPrice?: number | null
  bear?: number | null
  bull?: number | null
}): { flagText: string | null; outOfRangeNote: string | null; isOutOfRange: boolean } {
  const { currentPrice, bear, bull } = params
  if (!isFin(currentPrice)) {
    return { flagText: null, outOfRangeNote: null, isOutOfRange: false }
  }
  const pxTxt = fmtDollar(currentPrice, false)
  if (isFin(bull) && bull > 0 && currentPrice > bull) {
    const diffPct = ((currentPrice - bull) / bull) * 100
    return {
      flagText: `现价 ${pxTxt} · 高于乐观 +${diffPct.toFixed(1)}%`,
      outOfRangeNote: `现价位于估值区间右侧（高于乐观上限 +${diffPct.toFixed(1)}%）`,
      isOutOfRange: true,
    }
  }
  if (isFin(bear) && bear > 0 && currentPrice < bear) {
    const diffPct = ((currentPrice - bear) / bear) * 100
    return {
      flagText: `现价 ${pxTxt} · 低于悲观 ${diffPct.toFixed(1)}%`,
      outOfRangeNote: `现价位于估值区间左侧（低于悲观下限 ${diffPct.toFixed(1)}%）`,
      isOutOfRange: true,
    }
  }
  return {
    flagText: `现价 ${pxTxt}`,
    outOfRangeNote: null,
    isOutOfRange: false,
  }
}

export type FairValueDumbbellProps = {
  bear?: number | null
  base?: number | null
  bull?: number | null
  oldBase?: number | null
  currentPrice?: number | null
  ariaLabel?: string
  variant?: 'detailed' | 'compact'
}

/**
 * Shared Bear / Base / Bull fair-value range dumbbell used by both
 * `ValuationDeskBlocks`, `QuickFactDrawer` (`variant="detailed"`), and
 * `PendingDossierReviewStrip` (`variant="compact"`).
 */
export function FairValueDumbbell({
  bear,
  base,
  bull,
  oldBase,
  currentPrice,
  ariaLabel,
  variant = 'detailed',
}: FairValueDumbbellProps) {
  const compact = variant === 'compact'
  const geom = buildDumbbellGeometry({ bear, base, bull, oldBase, currentPrice, compact })
  if (!geom) return null

  if (compact) {
    const deltaPct =
      isFin(oldBase) && isFin(base) && oldBase > 0 ? ((base - oldBase) / oldBase) * 100 : null
    return (
      <div aria-label={ariaLabel} className="flex flex-col gap-1.5 tabular-nums">
        <div className="flex flex-wrap items-center justify-between gap-2 font-mono text-xs">
          <span className="text-secondary">
            旧锚 {fmtDollar(oldBase, true)} →{' '}
            <strong className="text-primary">新锚 {fmtDollar(base, true)}</strong>
            {deltaPct != null && (
              <span className={cn('ml-1.5', deltaPct >= 0 ? 'text-pos' : 'text-neg')}>
                ({deltaPct >= 0 ? '+' : ''}
                {deltaPct.toFixed(1)}%)
              </span>
            )}
          </span>
          <span className="text-muted">
            Bear {fmtDollar(bear, true)} · Bull {fmtDollar(bull, true)}
            {isFin(currentPrice) ? ` · 现价 ${fmtDollar(currentPrice, true)}` : ''}
          </span>
        </div>
        <div className="relative h-4 w-full">
          <div className="absolute top-1/2 right-0 left-0 h-0.5 -translate-y-1/2 rounded-full bg-border-strong" />
          {geom.bearPct != null && geom.bullPct != null && (
            <div
              aria-hidden="true"
              className="absolute top-1/2 h-1.5 -translate-y-1/2 rounded-full bg-info/20"
              style={{
                left: `${Math.min(geom.bearPct, geom.bullPct)}%`,
                width: `${Math.max(4, Math.abs(geom.bullPct - geom.bearPct))}%`,
              }}
            />
          )}
          {geom.oldBasePct != null && geom.basePct != null && (
            <div
              aria-hidden="true"
              className={cn(
                'absolute top-1/2 h-0.5 -translate-y-1/2',
                (base ?? 0) >= (oldBase ?? 0) ? 'bg-pos' : 'bg-neg',
              )}
              style={{
                left: `${Math.min(geom.oldBasePct, geom.basePct)}%`,
                width: `${Math.max(2, Math.abs(geom.basePct - geom.oldBasePct))}%`,
              }}
            />
          )}
          {geom.oldBasePct != null && (
            <span
              title={`旧 Base ${fmtDollar(oldBase, true)}`}
              className="absolute top-1/2 h-2.5 w-2.5 -translate-x-1/2 -translate-y-1/2 rounded-full border border-slate-400 bg-canvas"
              style={{ left: `${geom.oldBasePct}%` }}
            />
          )}
          {geom.basePct != null && (
            <span
              title={`新 Base ${fmtDollar(base, true)}`}
              className="absolute top-1/2 h-3 w-3 -translate-x-1/2 -translate-y-1/2 rounded-full border border-surface bg-info"
              style={{ left: `${geom.basePct}%` }}
            />
          )}
          {geom.currPct != null && (
            <span
              title={`现价 ${fmtDollar(currentPrice, true)}`}
              className="absolute top-1/2 h-3.5 w-0.5 -translate-x-1/2 -translate-y-1/2 bg-warn"
              style={{ left: `${geom.currPct}%` }}
            />
          )}
        </div>
      </div>
    )
  }

  const rangeLeft = geom.bearPct ?? geom.basePct ?? 10
  const rangeRight = geom.bullPct ?? geom.basePct ?? 90
  const { flagText, outOfRangeNote, isOutOfRange } = buildPriceFlagAndOutNote({
    currentPrice,
    bear,
    bull,
  })

  const rawLabels: Array<Omit<ScenarioLabelEntry, 'tier'>> = []
  if (geom.bearPct != null && isFin(bear)) {
    rawLabels.push({
      key: 'bear',
      title: '悲观',
      valueText: fmtDollar(bear, false),
      toneClass: 'text-neg',
      pct: geom.bearPct,
    })
  }
  if (geom.basePct != null && isFin(base)) {
    rawLabels.push({
      key: 'base',
      title: '基准',
      valueText: fmtDollar(base, false),
      toneClass: 'text-primary',
      pct: geom.basePct,
    })
  }
  if (geom.bullPct != null && isFin(bull)) {
    rawLabels.push({
      key: 'bull',
      title: '乐观',
      valueText: fmtDollar(bull, false),
      toneClass: 'text-pos',
      pct: geom.bullPct,
    })
  }

  const { entries: labelEntries, maxTier } = assignStaggeredLabelTiers(rawLabels, 12)
  const labelLaneHeightPx = 36
  const labelsContainerHeightPx = rawLabels.length > 0 ? (maxTier + 1) * labelLaneHeightPx : 0

  return (
    <div aria-label={ariaLabel} className="space-y-1.5 tabular-nums">
      {/* Above-track pinned Current Price Flag */}
      {geom.currPct != null && flagText && (
        <div className="relative h-7 w-full">
          <div
            data-testid="dumbbell-price-flag"
            className={cn(
              'absolute top-0 inline-flex items-center whitespace-nowrap rounded-md px-2 py-0.5 font-mono text-xs font-semibold',
              isOutOfRange
                ? 'bg-warn/15 text-warn ring-1 ring-warn/35'
                : 'bg-info/12 text-info ring-1 ring-info/35',
            )}
            style={{
              left: `${geom.currPct}%`,
              transform: `translateX(-${geom.currPct}%)`,
            }}
          >
            {flagText}
          </div>
          <span
            aria-hidden="true"
            className={cn(
              'absolute bottom-0 h-1.5 w-px -translate-x-1/2',
              isOutOfRange ? 'bg-warn' : 'bg-info',
            )}
            style={{ left: `${geom.currPct}%` }}
          />
        </div>
      )}

      {/* Track + Bear / Base / Bull Dots + Current Price Marker */}
      <div className="relative flex h-5 items-center">
        <div className="h-1.5 w-full rounded-full bg-elevated" />
        <div
          className="absolute h-2 rounded-full bg-info/20 ring-1 ring-info/45"
          style={{
            left: `${Math.min(rangeLeft, rangeRight)}%`,
            width: `${Math.max(2, Math.abs(rangeRight - rangeLeft))}%`,
          }}
        />
        {geom.bearPct != null && (
          <div
            title={`悲观 ${fmtDollar(bear, false)}`}
            className="absolute h-2.5 w-2.5 -translate-x-1/2 rounded-full border-2 border-neg bg-surface"
            style={{ left: `${geom.bearPct}%` }}
          />
        )}
        {geom.bullPct != null && (
          <div
            title={`乐观 ${fmtDollar(bull, false)}`}
            className="absolute h-2.5 w-2.5 -translate-x-1/2 rounded-full border-2 border-pos bg-surface"
            style={{ left: `${geom.bullPct}%` }}
          />
        )}
        {geom.oldBasePct != null && (
          <div
            title={`旧基准 ${fmtDollar(oldBase, false)}`}
            className="absolute h-3 w-3 -translate-x-1/2 rounded-full border border-dashed border-secondary bg-surface"
            style={{ left: `${geom.oldBasePct}%` }}
          />
        )}
        {geom.basePct != null && (
          <div
            title={`基准目标 ${fmtDollar(base, false)}`}
            className="absolute h-3.5 w-3.5 -translate-x-1/2 rounded-full border-2 border-info bg-surface"
            style={{ left: `${geom.basePct}%` }}
          />
        )}
        {geom.currPct != null && (
          <div
            data-testid="dossier-current-price-marker"
            title={`现价 ${fmtDollar(currentPrice, false)}`}
            className={cn(
              'absolute h-4 w-[3px] -translate-x-1/2 rounded-sm',
              isOutOfRange ? 'bg-warn' : 'bg-primary',
            )}
            style={{ left: `${geom.currPct}%` }}
          />
        )}
      </div>

      {/* True-Coordinate Positioned Bear / Base / Bull Labels (staggered vertically if <12% apart) */}
      {labelEntries.length > 0 && (
        <div className="relative w-full" style={{ height: `${labelsContainerHeightPx}px` }}>
          {labelEntries.map((item) => {
            const alignClass =
              item.pct <= 16 ? 'text-left' : item.pct >= 84 ? 'text-right' : 'text-center'
            return (
              <div key={item.key}>
                {item.tier > 0 && (
                  <span
                    aria-hidden="true"
                    className="absolute top-0 w-px -translate-x-1/2 bg-border-strong/75"
                    style={{
                      left: `${item.pct}%`,
                      height: `${item.tier * labelLaneHeightPx - 2}px`,
                    }}
                  />
                )}
                <div
                  data-testid={`dumbbell-label-${item.key}`}
                  data-tier={item.tier}
                  className={cn('absolute whitespace-nowrap text-xs leading-tight', alignClass)}
                  style={{
                    left: `${item.pct}%`,
                    top: `${item.tier * labelLaneHeightPx}px`,
                    transform: `translateX(-${item.pct}%)`,
                  }}
                >
                  <div className="font-sans text-xs text-muted">{item.title}</div>
                  <div className={cn('font-mono text-xs font-semibold', item.toneClass)}>
                    {item.valueText}
                  </div>
                </div>
              </div>
            )
          })}
        </div>
      )}

      {/* Numeric Price Axis Ticks (3-5 clean ticks) */}
      {geom.ticks.length > 0 && (
        <div
          data-testid="dumbbell-axis-ticks"
          className="relative h-5 w-full border-t border-border/80 pt-1 font-mono text-xs text-muted"
        >
          {geom.ticks.map((tick) => (
            <div key={tick.value}>
              <span
                aria-hidden="true"
                className="absolute -top-px h-1.5 w-px -translate-x-1/2 bg-border-strong"
                style={{ left: `${tick.pct}%` }}
              />
              <span
                data-testid="dumbbell-axis-tick"
                className="absolute top-1.5 whitespace-nowrap text-xs text-muted"
                style={{
                  left: `${tick.pct}%`,
                  transform: `translateX(-${tick.pct}%)`,
                }}
              >
                {tick.label}
              </span>
            </div>
          ))}
        </div>
      )}

      {/* Out-of-range annotation & optional Old Base comparison legend (zero far-left current price legend) */}
      {(outOfRangeNote !== null || isFin(oldBase)) && (
        <div className="flex flex-wrap items-center justify-between gap-2 pt-0.5 text-xs text-muted">
          {outOfRangeNote ? (
            <span data-testid="dumbbell-out-of-range-note" className="text-xs text-warn">
              {outOfRangeNote}
            </span>
          ) : (
            <span />
          )}
          {isFin(oldBase) && (
            <span className="inline-flex items-center gap-1.5 font-mono text-xs">
              <span
                className="h-2.5 w-2.5 rounded-full border border-dashed border-secondary"
                aria-hidden="true"
              />
              <span>旧 Base {fmtDollar(oldBase, false)}</span>
            </span>
          )}
        </div>
      )}
    </div>
  )
}
