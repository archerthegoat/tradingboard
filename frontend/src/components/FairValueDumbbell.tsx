import { price } from '@/lib/format'
import { cn } from '@/lib/utils'

const isFin = (v: number | null | undefined): v is number => typeof v === 'number' && Number.isFinite(v)
const clamp = (v: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, v))

function fmtDollar(v: number | null | undefined, compact: boolean): string {
  if (!isFin(v)) return '—'
  if (compact) return v >= 100 ? `$${v.toFixed(1)}` : `$${v.toFixed(2)}`
  return `$${price(v)}`
}

function buildDumbbellGeometry(params: {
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
  const lo = params.compact ? rawLo * 0.94 : Math.max(0, rawLo - Math.max((rawHi - rawLo) * 0.14, rawLo * 0.05, 1))
  const hi = params.compact ? rawHi * 1.06 : rawHi + Math.max((rawHi - rawLo) * 0.14, rawLo * 0.05, 1)
  const span = Math.max(1e-6, hi - lo)
  const minPct = params.compact ? 3 : 2
  const maxPct = params.compact ? 97 : 98
  const pct = (v: number | null | undefined) => (isFin(v) ? clamp(((v - lo) / span) * 100, minPct, maxPct) : null)

  return {
    bearPct: pct(params.bear),
    basePct: pct(params.base),
    bullPct: pct(params.bull),
    oldBasePct: pct(params.oldBase),
    currPct: pct(params.currentPrice),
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
 * `QuickFactDrawer` (`variant="detailed"`) and `PendingDossierReviewStrip` (`variant="compact"`).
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
    const deltaPct = isFin(oldBase) && isFin(base) && oldBase > 0 ? ((base - oldBase) / oldBase) * 100 : null
    return (
      <div aria-label={ariaLabel} className="flex flex-col gap-1.5 tabular-nums">
        <div className="flex flex-wrap items-center justify-between gap-2 font-mono text-xs">
          <span className="text-secondary">
            旧锚 {fmtDollar(oldBase, true)} → <strong className="text-primary">新锚 {fmtDollar(base, true)}</strong>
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
  return (
    <div aria-label={ariaLabel} className="space-y-2 tabular-nums">
      <div className="grid grid-cols-3 gap-2 font-mono text-xs">
        <div>
          <div className="font-sans text-muted">Bear 悲观</div>
          <div className="font-semibold text-neg">{fmtDollar(bear, false)}</div>
        </div>
        <div className="text-center">
          <div className="font-sans text-muted">Base 基准</div>
          <div className="font-semibold text-primary">{fmtDollar(base, false)}</div>
        </div>
        <div className="text-right">
          <div className="font-sans text-muted">Bull 乐观</div>
          <div className="font-semibold text-pos">{fmtDollar(bull, false)}</div>
        </div>
      </div>
      <div className="relative flex h-6 items-center">
        <div className="h-1.5 w-full rounded-full bg-canvas" />
        <div
          className="absolute h-2 rounded-full bg-accent-violet/30 ring-1 ring-accent-violet/45"
          style={{
            left: `${Math.min(rangeLeft, rangeRight)}%`,
            width: `${Math.max(4, Math.abs(rangeRight - rangeLeft))}%`,
          }}
        />
        {geom.oldBasePct != null && (
          <div
            title={`旧基准 ${fmtDollar(oldBase, false)}`}
            className="absolute h-3 w-3 -translate-x-1/2 rounded-full border border-dashed border-secondary bg-surface"
            style={{ left: `${geom.oldBasePct}%` }}
          />
        )}
        {geom.basePct != null && (
          <div
            title={`Base 目标 ${fmtDollar(base, false)}`}
            className="absolute h-3.5 w-3.5 -translate-x-1/2 rounded-full border-2 border-accent-violet bg-elevated"
            style={{ left: `${geom.basePct}%` }}
          />
        )}
        {geom.currPct != null && (
          <div
            data-testid="dossier-current-price-marker"
            title={`现价 ${fmtDollar(currentPrice, false)}`}
            className="absolute h-4 w-[2.5px] -translate-x-1/2 rounded bg-info"
            style={{ left: `${geom.currPct}%` }}
          />
        )}
      </div>
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted">
        <span className="inline-flex items-center gap-1.5">
          <span className="h-2.5 w-[2.5px] rounded bg-info" aria-hidden="true" />
          <span>现价 {fmtDollar(currentPrice, false)}</span>
        </span>
        {isFin(oldBase) && (
          <span className="inline-flex items-center gap-1.5 font-mono">
            <span className="h-2.5 w-2.5 rounded-full border border-dashed border-secondary" aria-hidden="true" />
            <span>旧 Base {fmtDollar(oldBase, false)}</span>
          </span>
        )}
      </div>
    </div>
  )
}
