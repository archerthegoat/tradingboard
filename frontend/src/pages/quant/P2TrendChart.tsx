import { useId } from 'react'

export type P2PricePoint = {
  date: string
  close: number
}

export type P2AnchorSchedulePoint = {
  day_offset: number
  lookback_days: number
  trigger_price: number
}

export type P2VoteWithSigma = {
  lookback_days: number
  active: boolean | null
  flip_price: number | null
  distance_pct: number | null
  distance_sigma?: number | null
  action_hint_zh: string
}

export type P2FlipPoint = {
  date: string
  symbol: string
  from_votes_on: number
  to_votes_on: number
  from_rung: number
  to_rung: number
  close: number
}

export type P2TrendChartProps = {
  symbol: string
  priceSeries: readonly P2PricePoint[]
  votes: readonly P2VoteWithSigma[]
  anchorSchedule: readonly P2AnchorSchedulePoint[]
  recentFlips: readonly P2FlipPoint[]
  close: number | null
}

const VIEW_W = 560
const VIEW_H = 190
const PAD_L = 46
const PAD_R = 44
const PAD_T = 16
const PAD_B = 28
const PLOT_W = VIEW_W - PAD_L - PAD_R
const PLOT_H = VIEW_H - PAD_T - PAD_B
const LEFT_W = Math.round(PLOT_W * 0.85)
const RIGHT_W = PLOT_W - LEFT_W
const TODAY_X = PAD_L + LEFT_W
const PLOT_BOTTOM = PAD_T + PLOT_H

const LOOKBACK_META: Record<number, { color: string; label: string }> = {
  21: { color: 'var(--tb-info)', label: '21D' },
  63: { color: 'var(--tb-warn)', label: '63D' },
  252: { color: 'var(--tb-text-secondary)', label: '252D' },
}

const LOOKBACK_ORDER = [21, 63, 252] as const

function isFiniteNum(v: unknown): v is number {
  return typeof v === 'number' && Number.isFinite(v)
}

function fmtAxisPrice(v: number): string {
  if (Math.abs(v) >= 1000) return Math.round(v).toLocaleString('en-US')
  return v.toFixed(0)
}

function fmtShortDate(iso: string): string {
  if (iso.length >= 10) return iso.slice(5, 10)
  return iso
}

function decollideLabels(
  items: Array<{ lookback: number; label: string; color: string; rawY: number }>,
): Array<{ lookback: number; label: string; color: string; y: number }> {
  const minGap = 13
  const sorted = [...items].sort((a, b) => a.rawY - b.rawY)
  const placed: Array<{ lookback: number; label: string; color: string; y: number }> = []
  for (const item of sorted) {
    const prev = placed[placed.length - 1]
    const clamped = Math.max(PAD_T + 8, Math.min(PLOT_BOTTOM - 2, item.rawY))
    const y = prev && clamped - prev.y < minGap ? Math.min(PLOT_BOTTOM - 2, prev.y + minGap) : clamped
    placed.push({ lookback: item.lookback, label: item.label, color: item.color, y })
  }
  for (let i = placed.length - 2; i >= 0; i -= 1) {
    const curr = placed[i]!
    const next = placed[i + 1]!
    if (next.y - curr.y < minGap) {
      curr.y = Math.max(PAD_T + 8, next.y - minGap)
    }
  }
  return placed
}

export function P2TrendChart({
  symbol,
  priceSeries,
  votes,
  anchorSchedule,
  recentFlips,
  close,
}: P2TrendChartProps) {
  const gradId = `p2-fill-${useId().replace(/[^a-zA-Z0-9_-]/g, '')}`
  const validSeries = priceSeries.filter((p) => p && typeof p.date === 'string' && isFiniteNum(p.close))

  if (validSeries.length < 2) {
    return (
      <div
        data-testid={`p2-trend-chart-empty-${symbol}`}
        className="rounded-md border border-dashed border-border bg-surface px-3 py-4 text-center text-xs text-muted"
      >
        暂无足够近 1 年价格序列以绘制锚点路径
      </div>
    )
  }

  const voteByLookback = new Map<number, { flip_price: number }>()
  for (const v of votes) {
    if (isFiniteNum(v.lookback_days) && isFiniteNum(v.flip_price)) {
      voteByLookback.set(v.lookback_days, { flip_price: v.flip_price })
    }
  }

  const scheduleByLookback = new Map<number, P2AnchorSchedulePoint[]>()
  for (const pt of anchorSchedule) {
    if (
      isFiniteNum(pt.lookback_days) &&
      isFiniteNum(pt.day_offset) &&
      pt.day_offset >= 1 &&
      pt.day_offset <= 5 &&
      isFiniteNum(pt.trigger_price)
    ) {
      const list = scheduleByLookback.get(pt.lookback_days) ?? []
      list.push(pt)
      scheduleByLookback.set(pt.lookback_days, list)
    }
  }
  for (const list of scheduleByLookback.values()) {
    list.sort((a, b) => a.day_offset - b.day_offset)
  }

  const values: number[] = validSeries.map((p) => p.close)
  if (isFiniteNum(close)) values.push(close)
  for (const v of voteByLookback.values()) values.push(v.flip_price)
  for (const list of scheduleByLookback.values()) {
    for (const pt of list) values.push(pt.trigger_price)
  }

  let minV = Math.min(...values)
  let maxV = Math.max(...values)
  const span = maxV - minV
  if (span <= 0) {
    const pad = Math.max(Math.abs(minV) * 0.02, 1)
    minV -= pad
    maxV += pad
  } else {
    minV -= span * 0.08
    maxV += span * 0.08
  }
  const safeSpan = maxV - minV

  const xHist = (idx: number): number =>
    PAD_L + (idx / (validSeries.length - 1)) * LEFT_W
  const xFuture = (offset: number): number =>
    TODAY_X + (offset / 5) * RIGHT_W
  const yOf = (price: number): number =>
    PAD_T + ((maxV - price) / safeSpan) * PLOT_H

  const linePath = validSeries
    .map((p, i) => `${i === 0 ? 'M' : 'L'}${xHist(i).toFixed(1)},${yOf(p.close).toFixed(1)}`)
    .join(' ')
  const areaPath = `${linePath} L${TODAY_X.toFixed(1)},${PLOT_BOTTOM.toFixed(1)} L${PAD_L.toFixed(1)},${PLOT_BOTTOM.toFixed(1)} Z`

  const lastPoint = validSeries[validSeries.length - 1]!
  const lastCloseY = yOf(isFiniteNum(close) ? close : lastPoint.close)

  const indexByDate = new Map<string, number>()
  validSeries.forEach((p, idx) => indexByDate.set(p.date, idx))

  const flipDots = recentFlips
    .map((fl) => {
      const idx = indexByDate.get(fl.date)
      if (idx === undefined) return null
      const pt = validSeries[idx]!
      const dotColor =
        fl.to_votes_on > fl.from_votes_on
          ? 'var(--tb-pos)'
          : fl.to_votes_on < fl.from_votes_on
            ? 'var(--tb-neg)'
            : 'var(--tb-warn)'
      return {
        key: `${fl.date}-${fl.from_votes_on}-${fl.to_votes_on}`,
        cx: xHist(idx),
        cy: yOf(pt.close),
        color: dotColor,
        title: `${fl.date} · ${fl.from_votes_on}→${fl.to_votes_on} 票 · 收 ${fmtAxisPrice(fl.close)}`,
      }
    })
    .filter((d): d is NonNullable<typeof d> => d !== null)

  const midV = (minV + maxV) / 2
  const yTicks = [
    { val: maxV, y: PAD_T + 4 },
    { val: midV, y: PAD_T + PLOT_H / 2 },
    { val: minV, y: PLOT_BOTTOM },
  ]

  const endLabelCandidates: Array<{ lookback: number; label: string; color: string; rawY: number }> = []
  const anchorPaths = LOOKBACK_ORDER.map((lb) => {
    const meta = LOOKBACK_META[lb]!
    const vote = voteByLookback.get(lb)
    const sched = scheduleByLookback.get(lb) ?? []
    const pts: Array<{ x: number; y: number; offset: number; price: number }> = []
    if (vote) {
      pts.push({ x: TODAY_X, y: yOf(vote.flip_price), offset: 0, price: vote.flip_price })
    }
    for (const sp of sched) {
      pts.push({ x: xFuture(sp.day_offset), y: yOf(sp.trigger_price), offset: sp.day_offset, price: sp.trigger_price })
    }
    if (pts.length === 0) return null
    const endPt = pts[pts.length - 1]!
    endLabelCandidates.push({
      lookback: lb,
      label: meta.label,
      color: meta.color,
      rawY: endPt.y + 4,
    })
    return {
      lookback: lb,
      color: meta.color,
      label: meta.label,
      todayFlipY: vote ? yOf(vote.flip_price) : null,
      futurePath:
        pts.length >= 2
          ? pts.map((p, i) => `${i === 0 ? 'M' : 'L'}${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(' ')
          : null,
      markers: pts.filter((p) => p.offset >= 1),
    }
  }).filter((item): item is NonNullable<typeof item> => item !== null)

  const placedEndLabels = decollideLabels(endLabelCandidates)

  return (
    <div className="flex flex-col gap-1.5 rounded-md border border-border bg-surface p-2.5">
      <svg
        viewBox={`0 0 ${VIEW_W} ${VIEW_H}`}
        role="img"
        aria-label={`${symbol} 近 1 年价格与已知 5 日锚点路径`}
        data-testid={`p2-trend-chart-${symbol}`}
        className="block h-auto w-full overflow-visible"
      >
        <defs>
          <linearGradient id={gradId} x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="var(--tb-info)" stopOpacity="0.12" />
            <stop offset="100%" stopColor="var(--tb-info)" stopOpacity="0" />
          </linearGradient>
        </defs>

        {/* Known future 5-session anchor schedule backdrop */}
        <rect
          x={TODAY_X}
          y={PAD_T}
          width={RIGHT_W}
          height={PLOT_H}
          fill="var(--tb-hover)"
          fillOpacity="0.7"
          rx="2"
        />

        {/* Horizontal gridlines & Y ticks */}
        {yTicks.map((tk) => (
          <g key={tk.y}>
            <line
              x1={PAD_L}
              y1={tk.y}
              x2={PAD_L + PLOT_W}
              y2={tk.y}
              stroke="var(--tb-border)"
              strokeWidth="1"
            />
            <text
              x={PAD_L - 6}
              y={tk.y + 4}
              textAnchor="end"
              fontSize="12"
              fill="var(--tb-text-muted)"
              className="font-mono tabular-nums"
            >
              {fmtAxisPrice(tk.val)}
            </text>
          </g>
        ))}

        {/* Dashed horizontal reference lines at today's flip prices */}
        {anchorPaths.map((ap) =>
          ap.todayFlipY !== null ? (
            <line
              key={`ref-${ap.lookback}`}
              x1={PAD_L}
              y1={ap.todayFlipY}
              x2={TODAY_X}
              y2={ap.todayFlipY}
              stroke={ap.color}
              strokeWidth="1"
              strokeDasharray="4 3"
              strokeOpacity="0.65"
            />
          ) : null,
        )}

        {/* Trailing 1Y close area & line */}
        <path d={areaPath} fill={`url(#${gradId})`} />
        <path
          d={linePath}
          fill="none"
          stroke="var(--tb-text-primary)"
          strokeWidth="1.6"
          strokeLinejoin="round"
          strokeLinecap="round"
        />

        {/* Vertical dashed "今日" divider */}
        <line
          x1={TODAY_X}
          y1={PAD_T}
          x2={TODAY_X}
          y2={PLOT_BOTTOM}
          stroke="var(--tb-border-strong)"
          strokeWidth="1.2"
          strokeDasharray="3 3"
        />

        {/* Historical flip markers matching dates in priceSeries */}
        {flipDots.map((dot) => (
          <circle
            key={dot.key}
            cx={dot.cx}
            cy={dot.cy}
            r="3"
            fill={dot.color}
            stroke="var(--tb-surface)"
            strokeWidth="1"
            data-testid={`p2-flip-dot-${symbol}`}
          >
            <title>{dot.title}</title>
          </circle>
        ))}

        {/* Current close marker */}
        <circle
          cx={TODAY_X}
          cy={lastCloseY}
          r="3"
          fill="var(--tb-text-primary)"
          stroke="var(--tb-surface)"
          strokeWidth="1.2"
        />

        {/* Known next-5-session anchor path (+1d..+5d) */}
        {anchorPaths.map((ap) => (
          <g key={`sched-${ap.lookback}`}>
            {ap.futurePath && (
              <path
                d={ap.futurePath}
                fill="none"
                stroke={ap.color}
                strokeWidth="1.6"
                strokeLinejoin="round"
                strokeLinecap="round"
                data-testid={`p2-anchor-path-${symbol}-${ap.lookback}`}
              />
            )}
            {ap.markers.map((m) => (
              <circle
                key={`${ap.lookback}-${m.offset}`}
                cx={m.x}
                cy={m.y}
                r="2"
                fill={ap.color}
              >
                <title>{`${ap.label} +${m.offset}d 锚点 ${fmtAxisPrice(m.price)}`}</title>
              </circle>
            ))}
          </g>
        ))}

        {/* Subtle end labels for 21D / 63D / 252D */}
        {placedEndLabels.map((lbl) => (
          <text
            key={`lbl-${lbl.lookback}`}
            x={PAD_L + PLOT_W + 5}
            y={lbl.y}
            textAnchor="start"
            fontSize="12"
            fontWeight="500"
            fill={lbl.color}
            className="font-mono"
          >
            {lbl.label}
          </text>
        ))}

        {/* X-axis labels */}
        <text
          x={PAD_L}
          y={VIEW_H - 6}
          textAnchor="start"
          fontSize="12"
          fill="var(--tb-text-muted)"
          className="font-mono tabular-nums"
        >
          {fmtShortDate(validSeries[0]!.date)}
        </text>
        <text
          x={TODAY_X}
          y={VIEW_H - 6}
          textAnchor="middle"
          fontSize="12"
          fill="var(--tb-text-secondary)"
        >
          今日
        </text>
        <text
          x={PAD_L + PLOT_W}
          y={VIEW_H - 6}
          textAnchor="end"
          fontSize="12"
          fill="var(--tb-text-muted)"
          className="font-mono"
        >
          +5d
        </text>
      </svg>

      <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 px-1 text-xs text-muted">
        <span>虚线右侧 = 已知未来 5 日窗口滚出锚点 · 零未来函数；圆点 = 历史换档</span>
        <span className="inline-flex items-center gap-2 font-mono">
          <span className="inline-flex items-center gap-1 text-info">
            <span className="inline-block h-0.5 w-2.5 bg-info" aria-hidden="true" />
            21D
          </span>
          <span className="inline-flex items-center gap-1 text-warn">
            <span className="inline-block h-0.5 w-2.5 bg-warn" aria-hidden="true" />
            63D
          </span>
          <span className="inline-flex items-center gap-1 text-secondary">
            <span className="inline-block h-0.5 w-2.5 bg-secondary" aria-hidden="true" />
            252D
          </span>
        </span>
      </div>
    </div>
  )
}
