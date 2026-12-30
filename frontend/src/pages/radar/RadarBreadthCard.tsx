import { ArrowRight, GripVertical } from 'lucide-react'
import { useCallback, useMemo } from 'react'
import { Link } from 'react-router'
import type { BreadthHistoryPoint, BreadthScreen } from '@/api/queries'
import { DRAG_TOOLTIP, useDshDrag } from '@/components/dshDrag'
import { StatusBadge, type StatusBadgeTone } from '@/components/Primitives'
import { cn } from '@/lib/utils'
import { isNum } from '@/pages/market/marketFormat'

type BreadthDivergenceMeta = {
  tone: StatusBadgeTone
  label: string
}

const BREADTH_BADGE_META: Record<BreadthScreen['breadth_state'], BreadthDivergenceMeta> = {
  structural_narrowing: { tone: 'warn', label: '结构收窄警报' },
  breadth_thrust: { tone: 'pos', label: '广度推力 · 偏强' },
  capitulation_washout: { tone: 'info', label: '恐慌出清 · 冰点' },
  short_term_crowded: { tone: 'neutral', label: '短线偏挤 · 中性' },
  balanced: { tone: 'neutral', label: '广度均衡' },
  unknown: { tone: 'stale', label: '状态暂缺' },
}

function buildPolyline(
  points: readonly BreadthHistoryPoint[],
  getValue: (pt: BreadthHistoryPoint) => number | null | undefined,
  width: number,
  height: number,
  padX: number,
  padY: number,
  yMin: number,
  yMax: number,
): string {
  if (points.length < 2) return ''
  const xSpan = Math.max(1, width - padX * 2)
  const ySpan = Math.max(1e-6, yMax - yMin)
  const coords: string[] = []
  for (let i = 0; i < points.length; i += 1) {
    const val = getValue(points[i]!)
    if (!isNum(val)) continue
    const x = padX + (i / (points.length - 1)) * xSpan
    const clamped = Math.max(yMin, Math.min(yMax, val))
    const y = padY + (1 - (clamped - yMin) / ySpan) * (height - padY * 2)
    coords.push(`${x.toFixed(1)},${y.toFixed(1)}`)
  }
  return coords.length >= 2 ? coords.join(' ') : ''
}

function formatRatio(val: number | null | undefined): string {
  return isNum(val) ? val.toFixed(4) : '—'
}

function formatSignedPct(val: number | null | undefined, digits = 1): string {
  if (!isNum(val)) return '—'
  const clean = Math.abs(val) < 0.05 ? 0 : val
  return `${clean > 0 ? '+' : ''}${clean.toFixed(digits)}%`
}

function formatSignedInt(val: number | null | undefined): string {
  if (!isNum(val)) return '—'
  const rounded = Math.round(val)
  return `${rounded > 0 ? '+' : ''}${rounded}`
}

function pctToneClass(val: number | null | undefined): string {
  if (!isNum(val)) return 'text-muted'
  if (val >= 65) return 'text-pos'
  if (val <= 30) return 'text-neg'
  return 'text-primary'
}

function pctBarClass(val: number | null | undefined): string {
  if (!isNum(val)) return 'bg-border-strong'
  if (val >= 65) return 'bg-pos/80'
  if (val <= 30) return 'bg-neg/80'
  return 'bg-info/75'
}

function BreadthMiniTrendSvg({
  history,
  rspPoints,
}: {
  history: readonly BreadthHistoryPoint[]
  rspPoints: readonly BreadthHistoryPoint[]
}) {
  const width = 420
  const height = 104
  const padX = 10
  const padY = 12

  const ma50Line = useMemo(
    () => buildPolyline(history, (p) => p.above_ma50_pct, width, height, padX, padY, 0, 100),
    [history],
  )
  const ma200Line = useMemo(
    () => buildPolyline(history, (p) => p.above_ma200_pct, width, height, padX, padY, 0, 100),
    [history],
  )

  const rspBounds = useMemo(() => {
    const vals = rspPoints.map((p) => p.rsp_spy_ratio).filter(isNum)
    if (vals.length < 2) return null
    const min = Math.min(...vals)
    const max = Math.max(...vals)
    const margin = Math.max(0.002, (max - min) * 0.12)
    return { min: min - margin, max: max + margin }
  }, [rspPoints])

  const rspLine = useMemo(
    () =>
      rspBounds
        ? buildPolyline(rspPoints, (p) => p.rsp_spy_ratio, width, height, padX, padY, rspBounds.min, rspBounds.max)
        : '',
    [rspBounds, rspPoints],
  )

  const firstDate = history[0]?.date ?? null
  const lastDate = history[history.length - 1]?.date ?? null
  const midY = padY + 0.5 * (height - padY * 2)
  const hiY = padY + 0.2 * (height - padY * 2)
  const loY = padY + 0.8 * (height - padY * 2)

  if (!ma50Line && !ma200Line && !rspLine) {
    return (
      <div
        data-testid="radar-breadth-mini-chart-empty"
        className="flex h-[104px] items-center justify-center rounded-lg border border-dashed border-border bg-elevated/60 text-xs text-muted"
      >
        暂无历史广度趋势序列
      </div>
    )
  }

  return (
    <div data-testid="radar-breadth-mini-chart" className="flex flex-col gap-1.5 rounded-lg border border-border bg-elevated/60 px-3 py-2.5">
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <div className="flex flex-wrap items-center gap-3">
          <span className="inline-flex items-center gap-1.5 text-secondary">
            <span aria-hidden="true" className="h-2 w-2 rounded-full bg-pos" />
            <span>&gt;50MA%</span>
          </span>
          <span className="inline-flex items-center gap-1.5 text-secondary">
            <span aria-hidden="true" className="h-2 w-2 rounded-full bg-warn" />
            <span>&gt;200MA%</span>
          </span>
          {rspLine && (
            <span className="inline-flex items-center gap-1.5 text-secondary">
              <span aria-hidden="true" className="h-0.5 w-3 rounded bg-info" />
              <span>RSP÷SPY</span>
            </span>
          )}
        </div>
        {firstDate && lastDate && (
          <span className="font-mono text-xs text-muted tabular-nums">
            {firstDate.slice(5)} → {lastDate.slice(5)}
          </span>
        )}
      </div>

      <svg
        viewBox={`0 0 ${width} ${height}`}
        role="img"
        aria-label="SP500 均线广度与等权相对强弱迷你趋势图"
        className="h-[104px] w-full overflow-visible"
        preserveAspectRatio="none"
      >
        <line x1={padX} y1={hiY} x2={width - padX} y2={hiY} stroke="rgba(4, 120, 87, 0.25)" strokeDasharray="3 3" strokeWidth="1" />
        <line x1={padX} y1={midY} x2={width - padX} y2={midY} stroke="rgba(15, 23, 42, 0.16)" strokeDasharray="4 4" strokeWidth="1" />
        <line x1={padX} y1={loY} x2={width - padX} y2={loY} stroke="rgba(180, 83, 9, 0.28)" strokeDasharray="3 3" strokeWidth="1" />
        {rspLine && (
          <polyline
            fill="none"
            stroke="#2563EB"
            strokeOpacity="0.65"
            strokeDasharray="4 3"
            strokeWidth="1.5"
            points={rspLine}
          />
        )}
        {ma200Line && (
          <polyline
            fill="none"
            stroke="#B45309"
            strokeWidth="1.8"
            strokeLinejoin="round"
            strokeLinecap="round"
            points={ma200Line}
          />
        )}
        {ma50Line && (
          <polyline
            fill="none"
            stroke="#047857"
            strokeWidth="2.1"
            strokeLinejoin="round"
            strokeLinecap="round"
            points={ma50Line}
          />
        )}
      </svg>
    </div>
  )
}

/**
 * Tab 1 (`/radar`) Row 2 Right (5/12): 市场广度与内部健康 (`RadarBreadthCard`).
 * Consumes `BreadthScreen` directly — zero duplication with the Sector Momentum card above it.
 */
export function RadarBreadthCard({ breadth = null }: { breadth?: BreadthScreen | null }) {
  const gatePassed = breadth?.internal?.coverage ? breadth.internal.coverage.gate_passed !== false : true
  const ema20 = gatePassed && isNum(breadth?.internal?.above_ema20_pct) ? breadth!.internal.above_ema20_pct! : null
  const ma50 = gatePassed && isNum(breadth?.internal?.above_ma50_pct) ? breadth!.internal.above_ma50_pct! : null
  const ma200 = gatePassed && isNum(breadth?.internal?.above_ma200_pct) ? breadth!.internal.above_ma200_pct! : null
  const net52w = gatePassed && isNum(breadth?.internal?.net_new_high_52w) ? breadth!.internal.net_new_high_52w! : null

  const rspRatioRow = useMemo(
    () => (breadth?.divergence_ratios ?? []).find((r) => r.key.trim().toUpperCase() === 'RSP_SPY') ?? null,
    [breadth?.divergence_ratios],
  )

  const recentHistory = useMemo(() => {
    const raw = Array.isArray(breadth?.history) ? breadth!.history : []
    const passed = raw.filter((pt) => pt.gate_passed !== false)
    return (passed.length > 0 ? passed : raw).slice(-90)
  }, [breadth?.history])

  const rspHistoryPoints = useMemo(
    () => recentHistory.filter((pt) => isNum(pt.rsp_spy_ratio)),
    [recentHistory],
  )

  const latestRspVal = useMemo(() => {
    if (isNum(rspRatioRow?.value)) return rspRatioRow!.value!
    for (let i = rspHistoryPoints.length - 1; i >= 0; i -= 1) {
      if (isNum(rspHistoryPoints[i]?.rsp_spy_ratio)) return rspHistoryPoints[i]!.rsp_spy_ratio!
    }
    return null
  }, [rspHistoryPoints, rspRatioRow?.value])

  const stateKey = breadth?.breadth_state ?? 'unknown'
  const fallbackMeta = BREADTH_BADGE_META[stateKey] ?? BREADTH_BADGE_META.unknown
  const badgeLabel = breadth?.breadth_state_label_zh?.trim() || fallbackMeta.label
  const badgeTone: StatusBadgeTone =
    breadth?.breadth_state_tone === 'pos' ||
    breadth?.breadth_state_tone === 'warn' ||
    breadth?.breadth_state_tone === 'neg'
      ? breadth.breadth_state_tone
      : fallbackMeta.tone

  const resolvePayload = useCallback(
    () => ({
      moduleId: 'radar:breadth-health',
      kind: 'breadth_health',
      title: '市场广度与内部健康',
      asOf: breadth?.internal?.as_of ?? breadth?.as_of ?? null,
      route: '/market?tab=sectors#breadth',
      data: {
        breadth_state: stateKey,
        above_ema20_pct: ema20,
        above_ma50_pct: ma50,
        above_ma200_pct: ma200,
        net_new_high_52w: net52w,
        rsp_spy_ratio: latestRspVal,
        rsp_spy_1w_pct: isNum(rspRatioRow?.change_1w) ? rspRatioRow!.change_1w! : null,
      },
    }),
    [breadth?.as_of, breadth?.internal?.as_of, ema20, latestRspVal, ma200, ma50, net52w, rspRatioRow?.change_1w, stateKey],
  )

  const dragProps = useDshDrag(resolvePayload, {
    moduleId: 'radar:breadth-health',
  })

  const maRows = [
    { key: 'ema20', label: '>20EMA', value: ema20 },
    { key: 'ma50', label: '>50MA', value: ma50 },
    { key: 'ma200', label: '>200MA', value: ma200 },
  ]

  return (
    <article
      {...dragProps}
      data-testid="radar-breadth-card"
      data-breadth-state={stateKey}
      className="tb-plate flex min-w-0 flex-col gap-4 p-5 text-xs tabular-nums sm:p-6"
    >
      <header className="flex cursor-grab flex-wrap items-center justify-between gap-2 select-none active:cursor-grabbing">
        <div className="flex min-w-0 items-center gap-1.5">
          <span title={DRAG_TOOLTIP} className="inline-flex shrink-0 items-center text-muted">
            <GripVertical className="h-3.5 w-3.5" aria-hidden="true" />
          </span>
          <h2 className="text-sm font-semibold tracking-tight text-primary">市场广度与内部健康</h2>
        </div>
        <span data-testid="radar-breadth-status-badge">
          <StatusBadge tone={badgeTone}>
            {badgeLabel}
          </StatusBadge>
        </span>
      </header>

      {!gatePassed && (
        <p role="alert" className="rounded-lg border border-warn/30 bg-warn/[0.08] px-3 py-2 text-xs text-warn">
          SP500 成分覆盖率不足门禁，内部均线广度暂缓出数。
        </p>
      )}

      {/* RSP ÷ SPY + 52W High-Low Net Count */}
      <div className="grid grid-cols-2 gap-2.5">
        <div
          data-testid="radar-breadth-rsp-spy"
          className="flex flex-col gap-1 rounded-xl border border-border bg-elevated/75 px-3.5 py-2.5"
        >
          <div className="flex items-center justify-between gap-1">
            <span className="text-xs font-medium text-muted">RSP ÷ SPY 等权强弱</span>
            {rspRatioRow?.above_ma50 != null && (
              <span className={cn('text-xs font-medium', rspRatioRow.above_ma50 ? 'text-pos' : 'text-neg')}>
                {rspRatioRow.above_ma50 ? '50MA上' : '50MA下'}
              </span>
            )}
          </div>
          <strong className="font-mono text-base font-semibold text-primary">
            {formatRatio(latestRspVal)}
          </strong>
          <div className="flex flex-wrap items-center gap-2 font-mono text-xs text-secondary">
            <span>
              1W{' '}
              <strong className={cn('font-medium', isNum(rspRatioRow?.change_1w) ? (rspRatioRow!.change_1w! >= 0 ? 'text-pos' : 'text-neg') : 'text-muted')}>
                {formatSignedPct(rspRatioRow?.change_1w)}
              </strong>
            </span>
            <span className="text-border-strong">·</span>
            <span>
              1Y 分位{' '}
              <strong className="font-medium text-primary">
                {isNum(rspRatioRow?.pct_1y) ? `${Math.round(rspRatioRow!.pct_1y!)}%` : '—'}
              </strong>
            </span>
          </div>
        </div>

        <div
          data-testid="radar-breadth-net-52w"
          className="flex flex-col gap-1 rounded-xl border border-border bg-elevated/75 px-3.5 py-2.5"
        >
          <span className="text-xs font-medium text-muted">52W 新高 − 新低</span>
          <strong
            className={cn(
              'font-mono text-base font-semibold',
              net52w == null ? 'text-muted' : net52w > 0 ? 'text-pos' : net52w < 0 ? 'text-neg' : 'text-primary',
            )}
          >
            {formatSignedInt(net52w)}
          </strong>
          <span className="text-xs text-secondary">
            {net52w == null
              ? '待门禁通过'
              : net52w > 0
                ? '创新高家数占优'
                : net52w < 0
                  ? '创新低家数占优'
                  : '新高新低持平'}
          </span>
        </div>
      </div>

      {/* SP500 >20EMA / >50MA / >200MA Bars */}
      <div
        data-testid="radar-breadth-ma-bars"
        aria-label="SP500 均线广度占比"
        className="flex flex-col gap-2.5 rounded-xl border border-border bg-surface/85 px-3.5 py-3"
      >
        {maRows.map((row) => {
          const widthPct = row.value != null ? Math.max(0, Math.min(100, row.value)) : 0
          return (
            <div key={row.key} className="flex items-center gap-3">
              <span className="w-14 shrink-0 font-mono text-xs font-medium text-secondary">{row.label}</span>
              <div className="relative h-2.5 flex-1 overflow-hidden rounded-full bg-elevated">
                <span aria-hidden="true" className="absolute inset-y-0 left-1/2 w-px bg-border-strong" />
                {row.value != null && (
                  <div
                    aria-hidden="true"
                    className={cn('h-full rounded-full transition-all', pctBarClass(row.value))}
                    style={{ width: `${widthPct}%` }}
                  />
                )}
              </div>
              <span className={cn('w-12 shrink-0 text-right font-mono text-xs font-semibold', pctToneClass(row.value))}>
                {row.value != null ? `${row.value.toFixed(1)}%` : '—'}
              </span>
            </div>
          )
        })}
      </div>

      {/* Compact Mini Breadth Trend Chart */}
      <BreadthMiniTrendSvg history={recentHistory} rspPoints={recentHistory} />

      <div className="flex items-center justify-between gap-2 border-t border-border pt-2.5 text-xs">
        <span className="min-w-0 truncate text-muted">
          {breadth?.breadth_state_explainer_zh?.trim() || 'SP500 成分股均线占比与等权背离实时跟踪'}
        </span>
        <Link
          to="/market?tab=sectors#breadth"
          data-testid="radar-breadth-detail-link"
          className="inline-flex shrink-0 items-center gap-1 font-medium text-info hover:text-primary"
        >
          <span>查看广度明细</span>
          <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
        </Link>
      </div>
    </article>
  )
}
