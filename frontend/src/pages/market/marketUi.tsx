import { Check, Minus, X } from 'lucide-react'
import { type ReactNode, useId, useState } from 'react'
import { CHART_COLORS } from '@/components/charts/chartTheme'
import { ResponsiveSvgChart, SvgChartAxes, type SvgTooltipState } from '@/components/charts/ResponsiveSvgChart'
import { WarRoomSvgDefs } from '@/components/charts/warRoomSvg'
import { StatusBadge } from '@/components/Primitives'
import { cn } from '@/lib/utils'
import {
  COLLATERAL_STATE_META,
  type CollateralStateModel,
  isNum,
  type PostcloseConfirmationModel,
  VOL_TERM_STATE_META,
  type VolTermHysteresisModel,
} from './marketFormat'

export function ToggleChip({
  active,
  onClick,
  children,
  tone = 'info',
}: {
  active: boolean
  onClick: () => void
  children: ReactNode
  tone?: 'info' | 'neg' | 'warn'
}) {
  const onCls =
    tone === 'neg'
      ? 'border-rose-500/35 bg-rose-500/12 font-medium text-neg'
      : tone === 'warn'
        ? 'border-amber-500/35 bg-amber-500/14 font-medium text-warn'
        : 'border-sky-500/35 bg-sky-500/12 font-medium text-info'
  return (
    <button
      type="button"
      aria-pressed={active}
      onClick={onClick}
      className={cn(
        'inline-flex items-center gap-1 rounded border px-2 py-0.5 text-xs whitespace-nowrap transition-colors',
        active ? onCls : 'border-border bg-canvas text-secondary hover:text-primary',
      )}
    >
      {children}
    </button>
  )
}

export function DivergingBar({
  value,
  maxAbs,
  heightClass = 'h-2.5',
}: {
  value: number | null | undefined
  maxAbs: number
  heightClass?: string
}) {
  const halfPct = isNum(value) ? Math.min(50, (Math.abs(value) / Math.max(0.01, maxAbs)) * 50) : 0
  return (
    <div className={cn('relative overflow-hidden rounded-full bg-canvas', heightClass)}>
      <span aria-hidden="true" className="absolute inset-y-0 left-1/2 w-px bg-border-strong" />
      {isNum(value) && (
        <div
          className={cn('absolute inset-y-0 rounded-full', value >= 0 ? 'bg-emerald-400/80' : 'bg-rose-400/80')}
          style={
            value >= 0
              ? { left: '50%', width: `${Math.max(3, halfPct)}%` }
              : { left: `${50 - Math.max(3, halfPct)}%`, width: `${Math.max(3, halfPct)}%` }
          }
        />
      )}
    </div>
  )
}

/**
 * Collateral 3-State Machine badge (`State 1 常规避险` / `State 2 四杀向心清算` pulsing rose / `State 3 宏观出清`).
 * Strictly reserves stress glow & pulse animation for `state_2_centripetal`.
 */
export function CollateralStateBadge({
  collateral,
  compact = false,
  className,
}: {
  collateral: CollateralStateModel
  compact?: boolean
  className?: string
}) {
  const meta = COLLATERAL_STATE_META[collateral.state_code] ?? COLLATERAL_STATE_META.unknown
  const isState2 = collateral.state_code === 'state_2_centripetal'
  const signals = collateral.cashification_signals ?? []
  const tipParts = [
    collateral.summary_zh,
    signals.length > 0 ? `现金化信号：${signals.join('、')}` : null,
    isNum(collateral.gold_silver_decoupling)
      ? `金银背离 ${collateral.gold_silver_decoupling > 0 ? '+' : ''}${collateral.gold_silver_decoupling.toFixed(1)}pp`
      : null,
  ].filter(Boolean)

  return (
    <div
      data-testid="collateral-state-badge"
      data-state-code={collateral.state_code}
      title={tipParts.join(' · ')}
      className={cn(
        'inline-flex flex-wrap items-center gap-2 rounded-md border px-2.5 py-1 text-xs tabular-nums',
        isState2
          ? 'tb-glow-stress border-rose-400/50 bg-rose-500/12 text-primary'
          : collateral.state_code === 'state_3_macro_washout'
            ? 'border-amber-400/35 bg-amber-500/10 text-primary'
            : collateral.state_code === 'state_1_normal_hedge'
              ? 'border-emerald-400/25 bg-emerald-500/[0.07] text-primary'
              : 'border-border bg-canvas/80 text-secondary',
        className,
      )}
    >
      <span className="inline-flex items-center gap-1.5 font-medium whitespace-nowrap">
        <span
          aria-hidden="true"
          className={cn('h-2 w-2 shrink-0 rounded-full', meta.dot, meta.pulse && 'tb-pulse-redline')}
        />
        <span className={isState2 ? 'text-neg' : collateral.state_code === 'state_3_macro_washout' ? 'text-warn' : collateral.state_code === 'state_1_normal_hedge' ? 'text-pos' : 'text-secondary'}>
          {meta.badge}
        </span>
      </span>
      {!compact && signals.length > 0 && (
        <span className="text-secondary whitespace-nowrap">· {signals.slice(0, 2).join(' / ')}</span>
      )}
      {!compact && isNum(collateral.gold_silver_decoupling) && Math.abs(collateral.gold_silver_decoupling) >= 1.5 && (
        <span className="font-mono text-muted whitespace-nowrap">
          金银差 {collateral.gold_silver_decoupling > 0 ? '+' : ''}{collateral.gold_silver_decoupling.toFixed(1)}pp
        </span>
      )}
    </div>
  )
}

/**
 * `vol_term` 2-Day Hysteresis Pointer Gauge:
 * Visualizes `VIX / VIX3M` across `contango (<0.95)` / `flat (0.95–1.00)` / `backwardation (>1.00)`
 * alongside explicit `0/2`, `1/2`, `2/2` hysteresis unlock progress.
 */
export function VolTermHysteresisGauge({
  hysteresis,
  compact = false,
  className,
}: {
  hysteresis: VolTermHysteresisModel
  compact?: boolean
  className?: string
}) {
  const meta = VOL_TERM_STATE_META[hysteresis.term_state] ?? VOL_TERM_STATE_META.missing
  const required = Math.max(1, hysteresis.unlock_required || 2)
  const streak = Math.max(0, Math.min(required, hysteresis.contango_streak))
  const streakLabel = hysteresis.streak_label || `${streak}/${required}`

  // Map ratio across [0.80, 1.15] so 0.95 sits at ~43% and 1.00 sits at ~57%.
  const pointerPct = isNum(hysteresis.ratio)
    ? Math.max(4, Math.min(96, ((hysteresis.ratio - 0.8) / 0.35) * 100))
    : null
  const stressed = hysteresis.throttle_active || hysteresis.term_state === 'backwardation'

  return (
    <div
      data-testid="vol-term-hysteresis-gauge"
      data-term-state={hysteresis.term_state}
      data-throttle={hysteresis.throttle_active ? 'active' : 'idle'}
      title={hysteresis.summary_zh}
      className={cn(
        'inline-flex flex-wrap items-center gap-2.5 rounded-md border px-2.5 py-1 text-xs tabular-nums',
        stressed
          ? 'tb-glow-stress border-rose-400/40 bg-rose-500/10'
          : hysteresis.term_state === 'flat'
            ? 'border-amber-400/30 bg-amber-500/[0.08]'
            : 'border-border bg-canvas/80',
        className,
      )}
    >
      <span className="font-medium text-secondary whitespace-nowrap">波动期限</span>
      <span className="font-mono font-semibold text-primary whitespace-nowrap">
        {isNum(hysteresis.ratio) ? `${hysteresis.ratio.toFixed(3)}×` : '—'}
      </span>

      <div
        aria-hidden="true"
        className="relative flex h-2 w-24 shrink-0 overflow-visible rounded-full border border-border-strong bg-surface"
      >
        <span className="h-full w-[43%] rounded-l-full bg-emerald-500/35" />
        <span className="h-full w-[14%] bg-amber-400/40" />
        <span className="h-full w-[43%] rounded-r-full bg-rose-500/40" />
        {pointerPct != null && (
          <span
            data-testid="vol-term-pointer"
            className="absolute top-1/2 h-3.5 w-1.5 -translate-x-1/2 -translate-y-1/2 rounded-full border border-canvas shadow"
            style={{
              left: `${pointerPct.toFixed(1)}%`,
              backgroundColor: meta.color,
              boxShadow: stressed ? `0 0 8px ${meta.color}` : undefined,
            }}
          />
        )}
      </div>

      <StatusBadge tone={meta.tone}>
        <span>{meta.zh}</span>
        <span className="font-mono opacity-80">{meta.en}</span>
      </StatusBadge>

      <span
        aria-label={`滞回解锁进度 ${streakLabel}`}
        className="inline-flex items-center gap-1.5 font-mono text-secondary whitespace-nowrap"
      >
        <span className="inline-flex items-center gap-1" aria-hidden="true">
          {Array.from({ length: required }, (_, i) => (
            <span
              key={i}
              className={cn(
                'h-2 w-2 rounded-full border',
                i < streak
                  ? 'border-emerald-400/80 bg-emerald-400'
                  : 'border-border-strong bg-surface',
              )}
            />
          ))}
        </span>
        <span className={streak >= required ? 'text-pos font-semibold' : 'text-primary'}>{streakLabel}</span>
      </span>

      {!compact && hysteresis.throttle_active && (
        <StatusBadge tone="neg">节流锁定</StatusBadge>
      )}
      {!compact && hysteresis.missing_fail_closed && (
        <StatusBadge tone="warn">缺失保护</StatusBadge>
      )}
    </div>
  )
}

/**
 * Compact Post-Close 4-Column Structure Confirmation summary pills.
 */
export function PostcloseConfirmationPills({
  confirmation,
  className,
}: {
  confirmation: PostcloseConfirmationModel
  className?: string
}) {
  const cols = confirmation.columns ?? []
  return (
    <div
      data-testid="postclose-confirmation-strip"
      title={confirmation.summary_zh}
      className={cn('inline-flex flex-wrap items-center gap-1.5 text-xs tabular-nums', className)}
    >
      <StatusBadge tone={confirmation.tone}>
        <span>盘后四柱 {confirmation.verdict_label_zh}</span>
        <span className="font-mono">
          {confirmation.passed_count}/{confirmation.available_count}
        </span>
      </StatusBadge>
      {cols.map((col) => {
        const icon =
          col.passed === true ? (
            <Check className="h-3 w-3 text-pos" aria-hidden="true" />
          ) : col.passed === false ? (
            <X className="h-3 w-3 text-neg" aria-hidden="true" />
          ) : (
            <Minus className="h-3 w-3 text-muted" aria-hidden="true" />
          )
        return (
          <span
            key={col.key}
            title={`${col.label_zh}：${col.note_zh}`}
            className="inline-flex items-center gap-1 rounded border border-border bg-canvas/75 px-2 py-0.5 text-xs text-secondary whitespace-nowrap"
          >
            {icon}
            <span>{col.label_zh}</span>
            <span className="font-mono text-primary">{col.reading}</span>
          </span>
        )
      })}
    </div>
  )
}

export type TermCurveSeries = {
  id: string
  label: string
  values: readonly (number | null | undefined)[]
  color: string
  dashed?: string
  primary?: boolean
}

/** Shared Obsidian multi-line term curve SVG (Yield Curve 3M–30Y & CBOE IV VIX9D–VIX6M) with luminous glow & >=12px ticks. */
export function TermCurveSvg({
  xLabels,
  curves,
  height = 280,
  ariaLabel,
  ySuffix = '',
  yDecimals = 1,
  valDecimals = 2,
}: {
  xLabels: readonly string[]
  curves: readonly TermCurveSeries[]
  height?: number
  ariaLabel: string
  ySuffix?: string
  yDecimals?: number
  valDecimals?: number
}) {
  const uid = useId().replace(/:/g, '')
  const [tooltip, setTooltip] = useState<SvgTooltipState | null>(null)
  const [hoveredIdx, setHoveredIdx] = useState<number | null>(null)
  const primary = curves.find((c) => c.primary) ?? curves[0]
  const allVals = curves.flatMap((c) => c.values).filter(isNum)

  return (
    <div className="p-2">
      <ResponsiveSvgChart height={height} defaultWidth={580} minWidth={260} ariaLabel={ariaLabel} tooltip={tooltip}>
        {({ width, height: h }) => {
          const [padL, padR, padT, padB] = [50, 26, 28, 34]
          const inset = xLabels.length <= 4 ? Math.max(24, Math.min(44, Math.round(width * 0.06))) : 0
          const left = padL + inset
          const plotW = Math.max(60, width - padL - padR - inset * 2)
          const plotH = Math.max(60, h - padT - padB)
          const minV = allVals.length ? Math.min(...allVals) : 0
          const maxV = allVals.length ? Math.max(...allVals) : 10
          const span = Math.max(0.5, maxV - minV)
          const yMin = Math.max(0, minV - span * 0.18)
          const yMax = maxV + span * 0.22
          const xAt = (i: number) => (xLabels.length <= 1 ? left + plotW / 2 : left + (plotW / (xLabels.length - 1)) * i)
          const yAt = (v: number) => padT + ((yMax - v) / (yMax - yMin || 1)) * plotH
          const poly = (vals: readonly (number | null | undefined)[]) =>
            vals.map((v, i) => (isNum(v) ? `${xAt(i).toFixed(1)},${yAt(v).toFixed(1)}` : null)).filter(Boolean).join(' ')
          const colW = xLabels.length > 1 ? plotW / (xLabels.length - 1) : plotW

          return (
            <>
              <WarRoomSvgDefs prefix={uid} />
              <SvgChartAxes
                x1={padL}
                x2={width - padR}
                axisY={padT + plotH}
                yTicks={[0, 0.5, 1].map((t) => ({ y: padT + t * plotH, label: `${(yMax - t * (yMax - yMin)).toFixed(yDecimals)}${ySuffix}` }))}
                xTicks={xLabels.map((label, i) => ({ x: xAt(i), label }))}
              />
              {curves.map((c) => {
                const pts = poly(c.values)
                return pts ? (
                  <polyline
                    key={c.id}
                    data-curve={c.id}
                    points={pts}
                    fill="none"
                    stroke={c.color}
                    strokeWidth={c.primary ? 2.5 : 1.5}
                    strokeDasharray={c.dashed}
                    strokeLinejoin="round"
                    filter={c.primary ? `url(#${uid}-glow-cyan)` : undefined}
                  />
                ) : null
              })}
              {xLabels.map((label, idx) => {
                const cx = xAt(idx)
                const pv = primary?.values[idx]
                const cy = isNum(pv) ? yAt(pv) : null
                const active = hoveredIdx === idx
                return (
                  <g
                    key={label}
                    className="cursor-pointer"
                    onMouseEnter={() => {
                      setHoveredIdx(idx)
                      setTooltip({
                        x: cx,
                        y: cy ?? padT + plotH / 2,
                        content: (
                          <div className="space-y-0.5 font-mono">
                            <div className="font-sans font-semibold text-primary">{label}</div>
                            {curves.map((c) => (
                              <div key={c.id} className={c.primary ? 'text-primary' : 'text-secondary'}>
                                {c.label}：{isNum(c.values[idx]) ? `${c.values[idx]!.toFixed(valDecimals)}${ySuffix}` : '—'}
                              </div>
                            ))}
                          </div>
                        ),
                      })
                    }}
                    onMouseLeave={() => {
                      setHoveredIdx(null)
                      setTooltip(null)
                    }}
                  >
                    <rect x={cx - colW / 2} y={padT} width={colW} height={plotH} fill={active ? 'rgba(56, 189, 248, 0.08)' : 'transparent'} />
                    {cy != null && (
                      <>
                        <circle cx={cx} cy={cy} r={active ? 5 : 4} fill={primary?.color ?? CHART_COLORS.info} stroke={CHART_COLORS.canvas} strokeWidth="1.5" />
                        <text x={cx} y={cy - 10} textAnchor="middle" fontSize="12" fontWeight="600" fill={CHART_COLORS.primaryText}>
                          {pv!.toFixed(valDecimals)}
                        </text>
                      </>
                    )}
                  </g>
                )
              })}
            </>
          )
        }}
      </ResponsiveSvgChart>
    </div>
  )
}
