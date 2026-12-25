import { useQuery } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import { Link } from 'react-router'
import {
  type SpxPathCompactSummaryModel,
  type SpxPathDayModel,
  type SpxWeeklyPriorsResponse,
  spxWeeklyPriorsQuery,
} from '@/api/queries'
import { DraggableContextBlock, ModuleCard } from '@/components/ModuleCard'
import { StatusBadge } from '@/components/Primitives'
import { cn } from '@/lib/utils'
import { isNum } from '@/pages/market/marketFormat'

const EVENT_LABELS: Record<string, string> = {
  FOMC: 'FOMC',
  CPI: 'CPI',
  PCE: 'PCE',
  NFP: 'NFP',
  OPEX: 'OpEx',
  QUAD_OPEX: 'QuadOpEx',
  QUADOPEX: 'QuadOpEx',
  EARLY_1300: '半日市',
}

function formatEventTag(raw: string): string {
  const key = raw.trim().toUpperCase()
  return EVENT_LABELS[key] ?? raw.trim()
}

function fmtSpx(v: number | null | undefined, digits = 0): string {
  if (!isNum(v)) return '—'
  return v.toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits })
}

function fmtPctProb(v: number | null | undefined): string {
  if (!isNum(v)) return '—'
  return `${(v * 100).toFixed(0)}%`
}

function formatShortDay(iso: string): string {
  return iso.length >= 10 ? iso.slice(5, 10) : iso
}

function FanConeSvg({
  spot,
  days,
  compact = false,
}: {
  spot: number
  days: readonly SpxPathDayModel[]
  compact?: boolean
}) {
  const [hoveredStep, setHoveredStep] = useState<number | null>(null)
  const width = compact ? 520 : 720
  const height = compact ? 156 : 244
  const padL = 56
  const padR = 24
  const padT = compact ? 18 : 26
  const padB = compact ? 30 : 44
  const plotW = width - padL - padR
  const plotH = height - padT - padB

  const allValues = useMemo(() => {
    const vals: number[] = [spot]
    for (const d of days) {
      vals.push(d.band_90.low, d.band_90.high, d.band_68.low, d.band_68.high, d.median)
    }
    return vals.filter(isNum)
  }, [days, spot])

  const minRaw = Math.min(...allValues)
  const maxRaw = Math.max(...allValues)
  const span = Math.max(spot * 0.015, maxRaw - minRaw)
  const yMin = minRaw - span * 0.12
  const yMax = maxRaw + span * 0.12
  const yDenom = yMax - yMin || 1

  const totalNodes = days.length + 1
  const xAt = (idx: number) => (totalNodes <= 1 ? padL + plotW / 2 : padL + (plotW / (totalNodes - 1)) * idx)
  const yAt = (val: number) => padT + ((yMax - val) / yDenom) * plotH

  const upper90 = [`${xAt(0).toFixed(1)},${yAt(spot).toFixed(1)}`, ...days.map((d, i) => `${xAt(i + 1).toFixed(1)},${yAt(d.band_90.high).toFixed(1)}`)]
  const lower90 = [...days].reverse().map((d, i) => `${xAt(days.length - i).toFixed(1)},${yAt(d.band_90.low).toFixed(1)}`)
  const poly90 = [...upper90, ...lower90, `${xAt(0).toFixed(1)},${yAt(spot).toFixed(1)}`].join(' ')

  const upper68 = [`${xAt(0).toFixed(1)},${yAt(spot).toFixed(1)}`, ...days.map((d, i) => `${xAt(i + 1).toFixed(1)},${yAt(d.band_68.high).toFixed(1)}`)]
  const lower68 = [...days].reverse().map((d, i) => `${xAt(days.length - i).toFixed(1)},${yAt(d.band_68.low).toFixed(1)}`)
  const poly68 = [...upper68, ...lower68, `${xAt(0).toFixed(1)},${yAt(spot).toFixed(1)}`].join(' ')

  const medianLine = [`${xAt(0).toFixed(1)},${yAt(spot).toFixed(1)}`, ...days.map((d, i) => `${xAt(i + 1).toFixed(1)},${yAt(d.median).toFixed(1)}`)].join(' ')

  const yTicks = [0, 0.5, 1].map((t) => ({
    y: padT + t * plotH,
    label: fmtSpx(yMax - t * yDenom, 0),
  }))

  const activeDay = hoveredStep != null ? days.find((d) => d.step === hoveredStep) ?? null : null
  const colW = totalNodes > 1 ? plotW / (totalNodes - 1) : plotW

  return (
    <div className="relative flex flex-col gap-2">
      <svg
        data-testid="spx-path-cone-svg"
        viewBox={`0 0 ${width} ${height}`}
        role="img"
        aria-label="SPX 每日 68% 与 90% 概率扇形推演锥"
        className="h-auto w-full select-none"
      >
        {/* Y gridlines & labels (>=12px) */}
        {yTicks.map((tick) => (
          <g key={tick.y.toFixed(1)}>
            <line
              x1={padL}
              y1={tick.y}
              x2={width - padR}
              y2={tick.y}
              stroke="rgba(15, 23, 42, 0.08)"
              strokeWidth={1}
            />
            <text
              x={padL - 8}
              y={tick.y + 4}
              textAnchor="end"
              fontSize={12}
              fill="#475569"
              style={{ fontVariantNumeric: 'tabular-nums' }}
            >
              {tick.label}
            </text>
          </g>
        ))}

        {/* Spot baseline */}
        <line
          x1={padL}
          y1={yAt(spot)}
          x2={width - padR}
          y2={yAt(spot)}
          stroke="rgba(100, 116, 139, 0.45)"
          strokeWidth={1}
          strokeDasharray="4 4"
        />

        {/* 90% & 68% cones */}
        <polygon points={poly90} fill="rgba(37, 99, 235, 0.11)" stroke="rgba(37, 99, 235, 0.25)" strokeWidth={1} />
        <polygon points={poly68} fill="rgba(37, 99, 235, 0.22)" stroke="rgba(37, 99, 235, 0.48)" strokeWidth={1.25} />
        <polyline points={medianLine} fill="none" stroke="#1D4ED8" strokeWidth={2} strokeLinejoin="round" />

        {/* Origin dot */}
        <circle cx={xAt(0)} cy={yAt(spot)} r={4} fill="#0F172A" stroke="#FFFFFF" strokeWidth={1.5} />
        <text
          x={xAt(0)}
          y={height - (compact ? 10 : 24)}
          textAnchor="middle"
          fontSize={12}
          fill="#475569"
        >
          今日
        </text>

        {/* Daily interactive points & event badges */}
        {days.map((d, i) => {
          const cx = xAt(i + 1)
          const cy = yAt(d.median)
          const isHovered = hoveredStep === d.step
          const isEarly = d.session_type === 'early_1300'
          const hasEvents = d.events.length > 0 || isEarly
          return (
            <g
              key={d.date}
              data-testid={`spx-cone-day-${d.step}`}
              className="cursor-pointer"
              onMouseEnter={() => setHoveredStep(d.step)}
              onMouseLeave={() => setHoveredStep(null)}
            >
              <rect
                x={cx - colW / 2}
                y={padT}
                width={colW}
                height={plotH}
                fill={isHovered ? 'rgba(37, 99, 235, 0.06)' : 'transparent'}
              />
              {hasEvents && (
                <line
                  x1={cx}
                  y1={padT}
                  x2={cx}
                  y2={padT + plotH}
                  stroke={d.events.length > 0 ? 'rgba(180, 83, 9, 0.45)' : 'rgba(100, 116, 139, 0.35)'}
                  strokeWidth={1}
                  strokeDasharray="3 3"
                />
              )}
              <circle
                cx={cx}
                cy={yAt(d.band_68.high)}
                r={isHovered ? 3.5 : 2.5}
                fill="#2563EB"
              />
              <circle
                cx={cx}
                cy={yAt(d.band_68.low)}
                r={isHovered ? 3.5 : 2.5}
                fill="#2563EB"
              />
              <circle
                cx={cx}
                cy={cy}
                r={isHovered ? 4.5 : 3.2}
                fill="#FFFFFF"
                stroke="#1D4ED8"
                strokeWidth={1.8}
              />
              <text
                x={cx}
                y={height - (compact ? 10 : 24)}
                textAnchor={i === days.length - 1 ? 'end' : 'middle'}
                fontSize={12}
                fill={hasEvents ? '#B45309' : '#475569'}
                fontWeight={hasEvents ? 600 : 400}
              >
                {formatShortDay(d.date)}
              </text>
              {!compact && hasEvents && (
                <text
                  x={cx}
                  y={height - 6}
                  textAnchor={i === days.length - 1 ? 'end' : 'middle'}
                  fontSize={12}
                  fill="#B45309"
                  fontWeight={500}
                >
                  {d.events.length > 0 ? formatEventTag(d.events[0]!) : '半日市'}
                </text>
              )}
            </g>
          )
        })}
      </svg>

      {/* Crisp inline hover readout bar (avoids viewport clipping) */}
      <div
        data-testid="spx-cone-readout"
        className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-border bg-elevated/80 px-3 py-1.5 text-xs tabular-nums"
      >
        {activeDay ? (
          <>
            <span className="font-mono font-semibold text-primary">
              D+{activeDay.step} · {activeDay.date}
              {activeDay.session_type === 'early_1300' ? '（半日市）' : ''}
            </span>
            <span className="font-mono text-secondary">
              68%: {fmtSpx(activeDay.band_68.low)}–{fmtSpx(activeDay.band_68.high)} · 90%: {fmtSpx(activeDay.band_90.low)}–{fmtSpx(activeDay.band_90.high)}
            </span>
            <span className="font-mono text-muted">
              {isNum(activeDay.cum_sigma_pct) ? `累计 σ ±${activeDay.cum_sigma_pct.toFixed(2)}%` : ''}
              {isNum(activeDay.variance_mult) && activeDay.variance_mult !== 1 ? ` · 方差倍率 ${activeDay.variance_mult.toFixed(2)}×` : ''}
            </span>
          </>
        ) : (
          <>
            <span className="text-secondary">悬停路径节点查看每日 68% / 90% 推演带与事件方差倍率</span>
            <span className="font-mono text-muted">
              浅蓝 90% 尾部带 · 深蓝 68% 主体带
            </span>
          </>
        )}
      </div>
    </div>
  )
}

function BranchProbBar({
  bear,
  range,
  bull,
  sampleCount,
}: {
  bear: number
  range: number
  bull: number
  sampleCount?: number | null
}) {
  const total = Math.max(0.0001, bear + range + bull)
  const bPct = (bear / total) * 100
  const rPct = (range / total) * 100
  const uPct = (bull / total) * 100

  return (
    <div data-testid="spx-branch-probs" className="flex flex-col gap-1.5 text-xs tabular-nums">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="font-medium text-secondary">三分支条件先验概率</span>
        {isNum(sampleCount) && <span className="font-mono text-muted">历史样本 n={sampleCount}</span>}
      </div>
      <div className="flex h-3 w-full overflow-hidden rounded-full border border-border bg-elevated">
        <span style={{ width: `${bPct.toFixed(1)}%` }} className="h-full bg-neg/75" title={`偏弱 ${bPct.toFixed(1)}%`} />
        <span style={{ width: `${rPct.toFixed(1)}%` }} className="h-full bg-slate-400/70" title={`震荡 ${rPct.toFixed(1)}%`} />
        <span style={{ width: `${uPct.toFixed(1)}%` }} className="h-full bg-pos/75" title={`偏强 ${uPct.toFixed(1)}%`} />
      </div>
      <div className="flex flex-wrap items-center justify-between gap-2 font-mono">
        <span className="text-neg">偏弱 {fmtPctProb(bear)}</span>
        <span className="text-secondary">震荡 {fmtPctProb(range)}</span>
        <span className="text-pos">偏强 {fmtPctProb(bull)}</span>
      </div>
    </div>
  )
}

export function SpxPathConeCard({
  compact = false,
  dataOverride,
  compactSummary,
}: {
  compact?: boolean
  dataOverride?: SpxWeeklyPriorsResponse | null
  compactSummary?: SpxPathCompactSummaryModel | null
}) {
  const query = useQuery({
    ...spxWeeklyPriorsQuery(5, 252),
    enabled: dataOverride === undefined,
  })

  const data = dataOverride !== undefined ? dataOverride : query.data
  const hasFullPath = Boolean(data && isNum(data.spot) && data.days?.length > 0)
  const fallbackSummary = !hasFullPath ? compactSummary : null

  const eventBadges = useMemo(() => {
    if (!data?.days) return []
    const out: { key: string; label: string; isEarly: boolean }[] = []
    for (const d of data.days) {
      for (const ev of d.events) {
        out.push({ key: `${d.date}-${ev}`, label: `${formatShortDay(d.date)} ${formatEventTag(ev)}`, isEarly: false })
      }
      if (d.session_type === 'early_1300') {
        out.push({ key: `${d.date}-early`, label: `${formatShortDay(d.date)} 半日市`, isEarly: true })
      }
    }
    return out
  }, [data?.days])

  const scorecard = data?.scorecard ?? null
  const branches = data?.branch_probs ?? fallbackSummary?.branch_probs ?? null
  const spotVal = hasFullPath ? data!.spot! : (fallbackSummary?.spot ?? null)
  const asOfVal = data?.as_of ?? fallbackSummary?.as_of ?? null

  const body = (
    <div className="flex flex-col gap-3.5">
      {/* Explicit non-S/R warning + metadata chips */}
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs tabular-nums">
        <div className="flex flex-wrap items-center gap-2">
          <StatusBadge tone="neutral">非支撑/阻力位</StatusBadge>
          {isNum(spotVal) && (
            <span className="font-mono font-semibold text-primary">SPX {fmtSpx(spotVal, 1)}</span>
          )}
          {(data?.vol_term_state || fallbackSummary?.vol_term_state) && (
            <span className="font-mono text-secondary">
              期限 {data?.vol_term_state ?? fallbackSummary?.vol_term_state}
            </span>
          )}
          {data?.vrp_shrinkage_factor != null && (
            <span className="font-mono text-muted">
              VRP 系数 {data.vrp_shrinkage_factor.toFixed(2)}×
            </span>
          )}
        </div>
        {compact && (
          <Link
            to="/market?tab=volatility"
            data-testid="spx-cone-detail-link"
            className="font-medium text-info hover:text-primary"
          >
            波动与路径 →
          </Link>
        )}
      </div>

      {query.isPending && dataOverride === undefined && !fallbackSummary ? (
        <div className="tb-porcelain px-4 py-6 text-center text-xs text-muted">正在加载 SPX 概率路径推演…</div>
      ) : hasFullPath && data ? (
        <>
          <div className="tb-porcelain p-3">
            <FanConeSvg spot={data.spot!} days={data.days} compact={compact} />
          </div>

          {eventBadges.length > 0 && (
            <div data-testid="spx-path-event-badges" className="flex flex-wrap items-center gap-1.5 text-xs">
              <span className="text-muted">路径事件：</span>
              {eventBadges.map((b) => (
                <StatusBadge key={b.key} tone={b.isEarly ? 'neutral' : 'warn'}>
                  {b.label}
                </StatusBadge>
              ))}
            </div>
          )}

          {branches && (
            <div className="tb-porcelain px-3.5 py-2.5">
              <BranchProbBar
                bear={branches.bear}
                range={branches.range}
                bull={branches.bull}
                sampleCount={branches.sample_count}
              />
            </div>
          )}

          {!compact && scorecard && (
            <div
              data-testid="spx-path-scorecard"
              className="grid grid-cols-2 gap-2.5 sm:grid-cols-4 text-xs tabular-nums"
            >
              <div className="tb-porcelain flex flex-col gap-0.5 px-3 py-2">
                <span className="text-muted">252D Brier</span>
                <span className="font-mono text-sm font-semibold text-primary">
                  {isNum(scorecard.brier_score) ? scorecard.brier_score.toFixed(3) : '—'}
                </span>
              </div>
              <div className="tb-porcelain flex flex-col gap-0.5 px-3 py-2">
                <span className="text-muted">BSS vs 均匀</span>
                <span
                  className={cn(
                    'font-mono text-sm font-semibold',
                    isNum(scorecard.brier_skill_vs_uniform)
                      ? scorecard.brier_skill_vs_uniform > 0
                        ? 'text-pos'
                        : 'text-neg'
                      : 'text-muted',
                  )}
                >
                  {isNum(scorecard.brier_skill_vs_uniform)
                    ? `${scorecard.brier_skill_vs_uniform > 0 ? '+' : ''}${scorecard.brier_skill_vs_uniform.toFixed(3)}`
                    : '—'}
                </span>
              </div>
              <div className="tb-porcelain flex flex-col gap-0.5 px-3 py-2">
                <span className="text-muted">68% 实际覆盖</span>
                <span className="font-mono text-sm font-semibold text-primary">
                  {isNum(scorecard.cov_68_pct) ? `${scorecard.cov_68_pct.toFixed(1)}%` : '—'}
                </span>
              </div>
              <div className="tb-porcelain flex flex-col gap-0.5 px-3 py-2">
                <span className="text-muted">90% 实际覆盖</span>
                <span className="font-mono text-sm font-semibold text-primary">
                  {isNum(scorecard.cov_90_pct) ? `${scorecard.cov_90_pct.toFixed(1)}%` : '—'}
                </span>
              </div>
            </div>
          )}

          {compact && fallbackSummary == null && data.days.length > 0 && (
            <div className="flex flex-wrap items-center justify-between gap-2 font-mono text-xs text-muted tabular-nums">
              <span>
                5D 68%：{fmtSpx(data.days[data.days.length - 1]!.band_68.low)}–{fmtSpx(data.days[data.days.length - 1]!.band_68.high)}
              </span>
              {isNum(scorecard?.cov_68_pct) && <span>252D 落带 {scorecard!.cov_68_pct!.toFixed(0)}%</span>}
            </div>
          )}
        </>
      ) : fallbackSummary ? (
        <div className="tb-porcelain flex flex-col gap-2 px-3.5 py-3 text-xs tabular-nums">
          <div className="flex flex-wrap items-center justify-between gap-2 font-mono">
            <span className="text-secondary">
              {fallbackSummary.horizon_days}D 68%：{fmtSpx(fallbackSummary.day_end_band_68?.low)}–{fmtSpx(fallbackSummary.day_end_band_68?.high)}
            </span>
            <span className="text-muted">
              90%：{fmtSpx(fallbackSummary.day_end_band_90?.low)}–{fmtSpx(fallbackSummary.day_end_band_90?.high)}
            </span>
          </div>
          {branches && (
            <BranchProbBar
              bear={branches.bear}
              range={branches.range}
              bull={branches.bull}
              sampleCount={branches.sample_count}
            />
          )}
        </div>
      ) : (
        <div className="tb-porcelain px-4 py-6 text-center text-xs text-muted">
          {query.isError
            ? `SPX 路径推演读取失败：${query.error.message}`
            : '暂无 SPX 概率路径推演数据（需日线与 VIX 序列同步后计算）。'}
        </div>
      )}

      <footer className="flex flex-wrap items-center justify-between gap-2 border-t border-border pt-2 text-xs text-muted">
        <span>FHS 因果残差重采样 · 统计学波动推演，非支撑/阻力位</span>
        <span className="font-mono">{data?.model_version ?? fallbackSummary?.model_version ?? 'spx-path-v1'}</span>
      </footer>
    </div>
  )

  if (compact) {
    return (
      <DraggableContextBlock
        moduleId="radar:spx-path-cone"
        kind="spx_path_cone"
        title="SPX 5D 概率路径推演"
        asOf={asOfVal}
        route="/radar"
        symbols={['SPX']}
        compact
        testId="spx-path-cone-compact"
        getContext={() => ({
          spot: isNum(spotVal) ? Math.round(spotVal) : null,
          horizon_days: data?.horizon_days ?? fallbackSummary?.horizon_days ?? 5,
          bear: branches ? Number(branches.bear.toFixed(2)) : null,
          range: branches ? Number(branches.range.toFixed(2)) : null,
          bull: branches ? Number(branches.bull.toFixed(2)) : null,
          is_sr_wall: false,
        })}
      >
        {body}
      </DraggableContextBlock>
    )
  }

  return (
    <ModuleCard
      moduleId="volatility:spx-path-cone"
      kind="spx_path_cone"
      title="SPX 概率路径推演锥（FHS 5D）"
      subtitle={`截至 ${asOfVal ?? '—'} · 68% / 90% 因果扇形带 · 非支撑/阻力位`}
      asOf={asOfVal}
      route="/market?tab=volatility"
      symbols={['SPX']}
      testId="spx-path-cone-card"
      getContext={() => ({
        spot: isNum(spotVal) ? Math.round(spotVal) : null,
        horizon_days: data?.horizon_days ?? 5,
        brier_score: isNum(scorecard?.brier_score) ? Number(scorecard!.brier_score!.toFixed(3)) : null,
        cov_68_pct: isNum(scorecard?.cov_68_pct) ? Number(scorecard!.cov_68_pct!.toFixed(1)) : null,
        cov_90_pct: isNum(scorecard?.cov_90_pct) ? Number(scorecard!.cov_90_pct!.toFixed(1)) : null,
        is_sr_wall: false,
      })}
    >
      {body}
    </ModuleCard>
  )
}
