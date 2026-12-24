import { useMemo, useState } from 'react'
import type {
  FedFuturesNodeModel,
  FedRatePathModel,
  RateCurveNodeModel,
} from '@/api/queries'
import type { components } from '@/api/schema'

type FedHorizonDistributionModel = components['schemas']['FedHorizonDistributionModel']
type RateStepProbabilityModel = components['schemas']['RateStepProbabilityModel']
import { Segmented, type SegmentedOption, StatusBadge, type StatusBadgeTone } from '@/components/Primitives'
import { TelemetryPlate } from '@/components/TelemetryPlate'
import { cn } from '@/lib/utils'
import { isNum } from './marketFormat'

type ProbabilityView = 'single' | 'matrix'

const VIEW_OPTIONS: readonly SegmentedOption<ProbabilityView>[] = [
  { value: 'single', label: '单次期限概率分布' },
  { value: 'matrix', label: '全路径概率矩阵' },
]

const HOLD_BAND_BP = 12.5

const EXPLAINER_STEPS: readonly string[] = [
  '离散概率分布参考 CME FedWatch 口径：基于联邦基金期货（ZQ）隐含利率按相邻 25bp 档位线性拆解（ZQ 暂缺时回退至美债短端收益率曲线 3M/6M/1Y 估算）。',
  '加权预期利率 = Σ(区间中枢 × 概率)；「未来 12M 定价变动」按基准利率 − 12 个月隐含终点计算，正值代表降息预期，负值代表加息预期。',
  '「单次期限概率分布」展示单个远期节点的 25bp 档位概率柱与众数高亮；「全路径概率矩阵」将全部远期期限并列对比以观察路径迁移。',
]

const DEFAULT_SOURCE_META: { label: string; tone: StatusBadgeTone } = { label: '暂无定价源', tone: 'neutral' }
const PRICING_SOURCE_META: Record<string, { label: string; tone: StatusBadgeTone }> = {
  zq_futures: { label: 'ZQ 期货隐含', tone: 'info' },
  ust_curve_fallback: { label: '美债短端估算', tone: 'warn' },
  unavailable: DEFAULT_SOURCE_META,
}

function fmtRate(v: number | null | undefined, digits = 2): string {
  return isNum(v) ? `${v.toFixed(digits)}%` : '—'
}

function fmtSignedBp(v: number | null | undefined, digits = 0): string {
  if (!isNum(v)) return '—'
  const rounded = digits === 0 ? Math.round(v) : Number(v.toFixed(digits))
  if (rounded === 0) return '0 bp'
  return `${rounded > 0 ? '+' : ''}${digits === 0 ? rounded : rounded.toFixed(digits)} bp`
}

function fmtTargetRange(lower: number | null | undefined, upper: number | null | undefined): string {
  if (isNum(lower) && isNum(upper)) {
    return `${lower.toFixed(2)}%–${upper.toFixed(2)}%`
  }
  if (isNum(lower)) return `${lower.toFixed(2)}%`
  if (isNum(upper)) return `${upper.toFixed(2)}%`
  return '—'
}

function fmtStepDeltaBp(deltaBp: number): string {
  if (deltaBp === 0) return '持平 0bp'
  return deltaBp < 0 ? `${deltaBp}bp` : `+${deltaBp}bp`
}

function fmtPricedChange(bp: number | null | undefined, steps: number | null | undefined): {
  primary: string
  meta: string
  cls: string
} {
  if (!isNum(bp)) {
    return { primary: '—', meta: '暂无 12M 定价样本', cls: 'text-muted' }
  }
  const absBp = Math.abs(bp)
  const absSteps = isNum(steps) ? Math.abs(steps) : null
  if (absBp < HOLD_BAND_BP) {
    const deltaBp = -bp
    const signedDelta =
      deltaBp === 0 ? '0 bp' : `变动 ${deltaBp > 0 ? '+' : ''}${deltaBp.toFixed(0)} bp`
    const dirLabel = bp > 0 ? '约降息' : bp < 0 ? '约加息' : '约'
    return {
      primary: signedDelta,
      meta: absSteps != null ? `${dirLabel} ${absSteps.toFixed(2)} ×25bp（基本持平）` : '基本持平',
      cls: 'text-primary',
    }
  }
  if (bp > 0) {
    return {
      primary: `降息 ${absBp.toFixed(0)} bp`,
      meta: absSteps != null ? `隐含 ${absSteps.toFixed(2)} ×25bp` : '偏宽松定价',
      cls: 'text-pos',
    }
  }
  return {
    primary: `加息 ${absBp.toFixed(0)} bp`,
    meta: absSteps != null ? `隐含 ${absSteps.toFixed(2)} ×25bp` : '偏紧缩定价',
    cls: 'text-warn',
  }
}

function formatContractLabel(raw: string): string {
  const m = raw.match(/^(\d{4})[-/]?(\d{2})$/)
  if (m) return `${m[1]!.slice(2)}/${m[2]}`
  return raw
}

function bucketBarTone(deltaBp: number): {
  bar: string
  track: string
  text: string
  modalCell: string
} {
  if (deltaBp < 0) {
    return {
      bar: 'bg-emerald-600',
      track: 'bg-emerald-500/12',
      text: 'text-pos',
      modalCell: 'bg-emerald-500/14 text-pos font-semibold ring-1 ring-inset ring-emerald-600/35',
    }
  }
  if (deltaBp > 0) {
    return {
      bar: deltaBp >= 50 ? 'bg-rose-600' : 'bg-amber-600',
      track: deltaBp >= 50 ? 'bg-rose-500/12' : 'bg-amber-500/14',
      text: deltaBp >= 50 ? 'text-neg' : 'text-warn',
      modalCell:
        deltaBp >= 50
          ? 'bg-rose-500/14 text-neg font-semibold ring-1 ring-inset ring-rose-600/35'
          : 'bg-amber-500/16 text-warn font-semibold ring-1 ring-inset ring-amber-600/35',
    }
  }
  return {
    bar: 'bg-slate-600',
    track: 'bg-slate-200/80',
    text: 'text-secondary',
    modalCell: 'bg-slate-200/85 text-primary font-semibold ring-1 ring-inset ring-slate-500/35',
  }
}

function computeWeightedRate(horizon: FedHorizonDistributionModel): number {
  const buckets = horizon.buckets ?? []
  if (buckets.length === 0) return horizon.implied_rate
  const sum = buckets.reduce((acc, b) => acc + b.midpoint * (b.probability_pct / 100), 0)
  return Number.isFinite(sum) ? sum : horizon.implied_rate
}

function FedFuturesCurveSvg({
  nodes,
  baselineRate,
  baselineSource,
}: {
  nodes: readonly FedFuturesNodeModel[]
  baselineRate: number | null | undefined
  baselineSource: string | null | undefined
}) {
  const width = 640
  const height = 220
  const padL = 56
  const padR = 24
  const padT = 26
  const padB = 34
  const plotW = width - padL - padR
  const plotH = height - padT - padB

  const rateValues = nodes.map((n) => n.implied_rate).filter(isNum)
  if (isNum(baselineRate)) rateValues.push(baselineRate)

  const rawMin = Math.min(...rateValues)
  const rawMax = Math.max(...rateValues)
  const span = Math.max(0.25, rawMax - rawMin)
  const yMin = rawMin - span * 0.18
  const yMax = rawMax + span * 0.18
  const yDenom = yMax - yMin || 1

  const xAt = (idx: number) =>
    nodes.length <= 1 ? padL + plotW / 2 : padL + (plotW / (nodes.length - 1)) * idx
  const yAt = (val: number) => padT + ((yMax - val) / yDenom) * plotH

  const linePoints = nodes.map((n, i) => `${xAt(i).toFixed(1)},${yAt(n.implied_rate).toFixed(1)}`).join(' ')
  const areaPath =
    nodes.length >= 2
      ? `M ${xAt(0).toFixed(1)},${(padT + plotH).toFixed(1)} ` +
        nodes.map((n, i) => `L ${xAt(i).toFixed(1)},${yAt(n.implied_rate).toFixed(1)}`).join(' ') +
        ` L ${xAt(nodes.length - 1).toFixed(1)},${(padT + plotH).toFixed(1)} Z`
      : ''

  const yTickCount = 4
  const yTicks = Array.from({ length: yTickCount }, (_, i) => {
    const ratio = i / (yTickCount - 1)
    const val = yMax - ratio * yDenom
    return { y: padT + ratio * plotH, label: `${val.toFixed(2)}%` }
  })

  const maxLabels = 8
  const xStep = nodes.length <= maxLabels ? 1 : Math.ceil((nodes.length - 1) / (maxLabels - 1))
  const baselineY = isNum(baselineRate) ? yAt(baselineRate) : null

  return (
    <div className="tb-porcelain p-3">
      <svg
        data-testid="fed-futures-curve-svg"
        viewBox={`0 0 ${width} ${height}`}
        role="img"
        aria-label="ZQ 联邦基金期货隐含利率曲线"
        className="h-auto w-full select-none"
      >
        <defs>
          <linearGradient id="tb-zq-curve-fill" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="rgba(37, 99, 235, 0.16)" />
            <stop offset="100%" stopColor="rgba(37, 99, 235, 0.01)" />
          </linearGradient>
        </defs>

        {yTicks.map((tick) => (
          <g key={`y-${tick.y.toFixed(1)}`}>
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

        {baselineY != null && (
          <g>
            <line
              x1={padL}
              y1={baselineY}
              x2={width - padR}
              y2={baselineY}
              stroke="rgba(4, 120, 87, 0.65)"
              strokeWidth={1.25}
              strokeDasharray="5 4"
            />
            <text
              x={width - padR}
              y={baselineY > padT + 16 ? baselineY - 6 : baselineY + 14}
              textAnchor="end"
              fontSize={12}
              fill="#047857"
              style={{ fontVariantNumeric: 'tabular-nums' }}
            >
              基准{baselineSource ? ` (${baselineSource})` : ''} {baselineRate!.toFixed(2)}%
            </text>
          </g>
        )}

        {areaPath && <path d={areaPath} fill="url(#tb-zq-curve-fill)" />}

        <polyline
          points={linePoints}
          fill="none"
          stroke="#2563EB"
          strokeWidth={2.25}
          strokeLinejoin="round"
          strokeLinecap="round"
        />

        {nodes.map((node, i) => {
          const cx = xAt(i)
          const cy = yAt(node.implied_rate)
          const showXLabel = i === 0 || i === nodes.length - 1 || i % xStep === 0
          const deltaLabel = isNum(node.delta_vs_current_bp)
            ? ` · 较基准 ${node.delta_vs_current_bp > 0 ? '+' : ''}${node.delta_vs_current_bp.toFixed(1)}bp`
            : ''
          const cutsLabel = isNum(node.implied_cuts_25bp)
            ? node.implied_cuts_25bp === 0
              ? ' · 隐含持平'
              : node.implied_cuts_25bp > 0
                ? ` · 隐含降息 ${Math.abs(node.implied_cuts_25bp).toFixed(2)}×25bp`
                : ` · 隐含加息 ${Math.abs(node.implied_cuts_25bp).toFixed(2)}×25bp`
            : ''
          return (
            <g key={`${node.series_key}-${node.contract_month}`}>
              <circle
                cx={cx}
                cy={cy}
                r={4.2}
                fill="#FFFFFF"
                stroke="#2563EB"
                strokeWidth={2}
              >
                <title>
                  {`${node.contract_month} (${node.series_key})：${node.implied_rate.toFixed(2)}%${deltaLabel}${cutsLabel} · 截至 ${node.obs_date}`}
                </title>
              </circle>
              {showXLabel && (
                <text
                  x={cx}
                  y={height - 10}
                  textAnchor={i === 0 ? 'start' : i === nodes.length - 1 ? 'end' : 'middle'}
                  fontSize={12}
                  fill="#475569"
                  style={{ fontVariantNumeric: 'tabular-nums' }}
                >
                  {formatContractLabel(node.contract_month)}
                </text>
              )}
            </g>
          )
        })}
      </svg>
    </div>
  )
}

function ProbabilityMatrixTable({ horizons }: { horizons: readonly FedHorizonDistributionModel[] }) {
  const rowDefs = useMemo(() => {
    const map = new Map<number, RateStepProbabilityModel>()
    for (const h of horizons) {
      for (const b of h.buckets ?? []) {
        if (!map.has(b.delta_bp)) {
          map.set(b.delta_bp, b)
        }
      }
    }
    return [...map.values()].sort((a, b) => a.delta_bp - b.delta_bp)
  }, [horizons])

  return (
    <div data-testid="fed-prob-matrix" className="tb-porcelain overflow-x-auto">
      <table className="w-full border-collapse text-table tabular-nums">
        <thead>
          <tr className="border-b border-border bg-elevated text-xs text-secondary">
            <th className="h-9 px-3 text-left font-medium whitespace-nowrap">目标利率区间 (变动)</th>
            {horizons.map((h) => (
              <th key={h.horizon_key} className="h-9 px-3 text-right font-medium whitespace-nowrap">
                <div className="flex flex-col items-end leading-tight">
                  <span className="font-semibold text-primary">
                    {h.horizon_key.toUpperCase()} · {h.label_zh}
                  </span>
                  {h.target_date && (
                    <span className="font-mono text-xs font-normal text-muted">{h.target_date}</span>
                  )}
                </div>
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rowDefs.map((rowMeta) => {
            const tone = bucketBarTone(rowMeta.delta_bp)
            return (
              <tr key={rowMeta.delta_bp} className="border-b border-border last:border-b-0">
                <td className="px-3 py-2 whitespace-nowrap">
                  <div className="flex items-center gap-2">
                    <span className={cn('font-mono text-xs font-medium', tone.text)}>
                      {fmtStepDeltaBp(rowMeta.delta_bp)}
                    </span>
                    <span className="font-mono text-xs text-primary">
                      {rowMeta.target_lower.toFixed(2)}%–{rowMeta.target_upper.toFixed(2)}%
                    </span>
                    <span className="text-xs text-muted">{rowMeta.label_zh}</span>
                  </div>
                </td>
                {horizons.map((h) => {
                  const bucket = (h.buckets ?? []).find((b) => b.delta_bp === rowMeta.delta_bp)
                  const isModal = Boolean(bucket && rowMeta.delta_bp === h.modal_step_bp)
                  return (
                    <td
                      key={`${h.horizon_key}-${rowMeta.delta_bp}`}
                      data-modal={isModal ? 'true' : 'false'}
                      className={cn(
                        'px-3 py-2 text-right font-mono text-xs whitespace-nowrap',
                        !bucket
                          ? 'text-muted'
                          : isModal
                            ? tone.modalCell
                            : bucket.probability_pct > 0
                              ? 'text-primary'
                              : 'text-muted',
                      )}
                    >
                      {bucket ? `${bucket.probability_pct.toFixed(1)}%` : '—'}
                    </td>
                  )
                })}
              </tr>
            )
          })}
        </tbody>
        <tfoot>
          <tr className="border-t border-border-strong bg-elevated/80 text-xs">
            <td className="px-3 py-2 font-medium text-secondary whitespace-nowrap">加权预期利率 (Δbp)</td>
            {horizons.map((h) => (
              <td key={`w-${h.horizon_key}`} className="px-3 py-2 text-right font-mono whitespace-nowrap">
                <span className="font-semibold text-primary">{computeWeightedRate(h).toFixed(2)}%</span>
                <span className="ml-1.5 text-muted">({fmtSignedBp(h.delta_vs_current_bp, 1)})</span>
              </td>
            ))}
          </tr>
        </tfoot>
      </table>
    </div>
  )
}

function ShortEndCurveStrip({ nodes }: { nodes: readonly RateCurveNodeModel[] }) {
  if (nodes.length === 0) return null
  return (
    <div className="flex flex-col gap-2">
      <div className="flex items-center justify-between gap-2">
        <span className="text-xs font-medium tracking-[0.04em] text-muted">
          短端利率锚与国债前沿（Curve Nodes）
        </span>
      </div>
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4 lg:grid-cols-7">
        {nodes.map((node) => (
          <div
            key={node.key}
            title={`${node.label}${node.as_of ? ` · 截至 ${node.as_of}` : ''}`}
            className="tb-porcelain flex flex-col gap-0.5 px-3 py-2 tabular-nums"
          >
            <span className="truncate text-xs text-muted">{node.label || node.key}</span>
            <span className={cn('font-mono text-table font-medium', isNum(node.rate) ? 'text-primary' : 'text-muted')}>
              {fmtRate(node.rate)}
            </span>
            <span className="font-mono text-xs text-muted">{node.as_of ?? '—'}</span>
          </div>
        ))}
      </div>
    </div>
  )
}

export function FedRatePathCard({ fedRatePath }: { fedRatePath?: FedRatePathModel | null }) {
  const [probView, setProbView] = useState<ProbabilityView>('single')
  const [selectedHorizonKey, setSelectedHorizonKey] = useState<string | null>(null)

  const hasAsOf = Boolean(fedRatePath?.as_of)
  const curveNodes = fedRatePath?.curve_nodes ?? []
  const futuresStrip = (fedRatePath?.futures_strip ?? []).filter((n) => isNum(n.implied_rate))
  const horizons = useMemo(() => fedRatePath?.horizon_distributions ?? [], [fedRatePath?.horizon_distributions])
  const pricingSource = fedRatePath?.pricing_source ?? 'unavailable'
  const pricingSourceNote = fedRatePath?.pricing_source_note_zh?.trim() ?? ''
  const sourceMeta = PRICING_SOURCE_META[pricingSource] ?? DEFAULT_SOURCE_META

  const activeHorizon = useMemo(() => {
    if (horizons.length === 0) return null
    if (selectedHorizonKey) {
      const hit = horizons.find((h) => h.horizon_key === selectedHorizonKey)
      if (hit) return hit
    }
    return horizons.find((h) => h.horizon_key === '3m') ?? horizons[0] ?? null
  }, [horizons, selectedHorizonKey])

  const h3m = horizons.find((h) => h.horizon_key === '3m') ?? horizons[0] ?? null
  const h6m = horizons.find((h) => h.horizon_key === '6m') ?? null
  const h12m = horizons.find((h) => h.horizon_key === '12m') ?? null

  const hasAnyNumeric = Boolean(
    fedRatePath &&
      (isNum(fedRatePath.target_lower) ||
        isNum(fedRatePath.target_upper) ||
        isNum(fedRatePath.baseline_rate) ||
        isNum(fedRatePath.terminal_6m_rate) ||
        isNum(fedRatePath.terminal_12m_rate) ||
        isNum(fedRatePath.priced_cuts_12m_bp) ||
        isNum(fedRatePath.front_curve_inversion_bp) ||
        futuresStrip.length > 0 ||
        horizons.length > 0 ||
        curveNodes.some((n) => isNum(n.rate))),
  )

  const subtitle =
    fedRatePath && (hasAsOf || fedRatePath.stance_label_zh)
      ? `${hasAsOf ? `截至 ${fedRatePath.as_of}` : '暂未同步'}${fedRatePath.stance_label_zh ? ` · ${fedRatePath.stance_label_zh}` : ''}`
      : '暂未同步'

  const priced = fmtPricedChange(fedRatePath?.priced_cuts_12m_bp, fedRatePath?.priced_cuts_12m_steps)
  const has12mPricedBp = isNum(fedRatePath?.priced_cuts_12m_bp)
  const invBp = fedRatePath?.front_curve_inversion_bp
  const badgeTone: StatusBadgeTone = !isNum(fedRatePath?.priced_cuts_12m_bp)
    ? 'neutral'
    : fedRatePath!.priced_cuts_12m_bp! >= HOLD_BAND_BP
      ? 'pos'
      : fedRatePath!.priced_cuts_12m_bp! <= -HOLD_BAND_BP
        ? 'warn'
        : 'neutral'

  const stanceTagText = !isNum(fedRatePath?.priced_cuts_12m_bp)
    ? null
    : fedRatePath!.priced_cuts_12m_bp! >= HOLD_BAND_BP
      ? '偏宽松定价'
      : fedRatePath!.priced_cuts_12m_bp! <= -HOLD_BAND_BP
        ? '偏紧缩定价'
        : '定价持平'

  const activeWeightedRate = activeHorizon ? computeWeightedRate(activeHorizon) : null
  const sortedBuckets = useMemo(
    () =>
      activeHorizon
        ? [...(activeHorizon.buckets ?? [])].sort((a, b) => a.delta_bp - b.delta_bp)
        : [],
    [activeHorizon],
  )

  return (
    <div data-testid="fed-rate-path-card">
      <TelemetryPlate
        title="美联储利率路径与 FedWatch 概率分布"
        ariaLabel="美联储利率路径与 FedWatch 概率分布"
        subtitle={subtitle}
        explainerTitle="美联储利率路径与 FedWatch 概率分布 · 怎么看"
        explainerSteps={EXPLAINER_STEPS}
        actions={
          <div className="flex flex-wrap items-center gap-2">
            {hasAnyNumeric && (
              <StatusBadge tone={sourceMeta.tone}>{sourceMeta.label}</StatusBadge>
            )}
            {hasAnyNumeric && stanceTagText && (
              <StatusBadge tone={badgeTone}>{stanceTagText}</StatusBadge>
            )}
          </div>
        }
      >
        {!hasAnyNumeric ? (
          <div className="tb-porcelain flex flex-col gap-1.5 px-4 py-6 text-center text-xs text-muted">
            <p className="font-medium text-secondary">
              {pricingSourceNote || '暂无联邦基金利率与 ZQ 期货路径数据，待宏观数据同步后自动展示。'}
            </p>
          </div>
        ) : (
          <div className="flex flex-col gap-4">
            {/* Top 4-Cell Porcelain Comparison Strip */}
            <div
              data-testid="fed-comparison-strip"
              className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4 tabular-nums"
            >
              <div className="tb-porcelain flex flex-col gap-1 px-3.5 py-2.5">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs text-muted">当前政策中枢</span>
                  {fedRatePath?.baseline_source && (
                    <span className="rounded border border-border bg-elevated px-1.5 font-mono text-xs text-secondary">
                      {fedRatePath.baseline_source}
                    </span>
                  )}
                </div>
                <span
                  className={cn(
                    'font-mono text-table font-semibold',
                    isNum(fedRatePath?.target_lower) || isNum(fedRatePath?.target_upper) || isNum(fedRatePath?.baseline_rate)
                      ? 'text-primary'
                      : 'text-muted',
                  )}
                >
                  {isNum(fedRatePath?.target_lower) || isNum(fedRatePath?.target_upper)
                    ? fmtTargetRange(fedRatePath?.target_lower, fedRatePath?.target_upper)
                    : fmtRate(fedRatePath?.baseline_rate)}
                </span>
                <span className="font-mono text-xs text-secondary">
                  中枢 {fmtRate(fedRatePath?.target_mid ?? fedRatePath?.baseline_rate)}
                  {isNum(fedRatePath?.effr) ? ` · EFFR ${fmtRate(fedRatePath?.effr)}` : ''}
                </span>
              </div>

              <div className="tb-porcelain flex flex-col gap-1 px-3.5 py-2.5">
                <span className="text-xs text-muted">
                  {h3m ? `${h3m.horizon_key.toUpperCase()} / 近期加权预期` : '3M / 近期加权预期'}
                </span>
                <div className="flex flex-wrap items-baseline gap-2">
                  <span
                    className={cn(
                      'font-mono text-table font-semibold',
                      h3m ? 'text-primary' : 'text-muted',
                    )}
                  >
                    {h3m ? fmtRate(computeWeightedRate(h3m)) : '—'}
                  </span>
                  {h3m && (
                    <span
                      className={cn(
                        'font-mono text-xs font-medium',
                        h3m.delta_vs_current_bp < 0 ? 'text-pos' : h3m.delta_vs_current_bp > 0 ? 'text-warn' : 'text-secondary',
                      )}
                    >
                      {fmtSignedBp(h3m.delta_vs_current_bp, 1)}
                    </span>
                  )}
                </div>
                <span className="font-mono text-xs text-secondary">
                  {h3m?.target_date
                    ? `合约 ${formatContractLabel(h3m.target_date)}`
                    : isNum(invBp)
                      ? `2Y−基准 ${fmtSignedBp(invBp)}`
                      : 'SOFR / IORB 短端锚'}
                </span>
              </div>

              <div className="tb-porcelain flex flex-col gap-1 px-3.5 py-2.5">
                <span className="text-xs text-muted">6M 加权预期</span>
                <div className="flex flex-wrap items-baseline gap-2">
                  <span
                    className={cn(
                      'font-mono text-table font-semibold',
                      h6m || isNum(fedRatePath?.terminal_6m_rate) ? 'text-primary' : 'text-muted',
                    )}
                  >
                    {h6m ? fmtRate(computeWeightedRate(h6m)) : fmtRate(fedRatePath?.terminal_6m_rate)}
                  </span>
                  {h6m && (
                    <span
                      className={cn(
                        'font-mono text-xs font-medium',
                        h6m.delta_vs_current_bp < 0 ? 'text-pos' : h6m.delta_vs_current_bp > 0 ? 'text-warn' : 'text-secondary',
                      )}
                    >
                      {fmtSignedBp(h6m.delta_vs_current_bp, 1)}
                    </span>
                  )}
                </div>
                <span className="font-mono text-xs text-secondary">
                  {h6m?.target_date
                    ? `合约 ${formatContractLabel(h6m.target_date)}`
                    : isNum(fedRatePath?.terminal_6m_rate) && isNum(fedRatePath?.terminal_12m_rate)
                      ? `6M/12M ${fmtRate(fedRatePath?.terminal_6m_rate)} / ${fmtRate(fedRatePath?.terminal_12m_rate)}`
                      : '半年远期隐含终点'}
                </span>
              </div>

              <div className="tb-porcelain flex flex-col gap-1 px-3.5 py-2.5">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs text-muted">12M 加权预期</span>
                  {stanceTagText && (
                    <span className={cn('text-xs font-medium', priced.cls)}>{stanceTagText}</span>
                  )}
                </div>
                <div className="flex flex-wrap items-baseline gap-2">
                  <span
                    className={cn(
                      'font-mono text-table font-semibold',
                      h12m || isNum(fedRatePath?.terminal_12m_rate) ? 'text-primary' : 'text-muted',
                    )}
                  >
                    {h12m ? fmtRate(computeWeightedRate(h12m)) : fmtRate(fedRatePath?.terminal_12m_rate)}
                  </span>
                  {has12mPricedBp && h12m ? (
                    <span
                      className={cn(
                        'font-mono text-xs font-medium',
                        h12m.delta_vs_current_bp < 0 ? 'text-pos' : h12m.delta_vs_current_bp > 0 ? 'text-warn' : 'text-secondary',
                      )}
                    >
                      {fmtSignedBp(h12m.delta_vs_current_bp, 1)}
                    </span>
                  ) : (
                    <span className={cn('font-mono text-xs font-medium', priced.cls)}>{priced.primary}</span>
                  )}
                </div>
                <span className="font-mono text-xs text-secondary">{priced.meta}</span>
              </div>
            </div>

            {/* Honest Pricing Source Note */}
            {pricingSourceNote && (
              <div
                data-testid="fed-pricing-source-note"
                data-pricing-source={pricingSource}
                className={cn(
                  'tb-porcelain flex flex-wrap items-center gap-2 px-3.5 py-2 text-xs',
                  pricingSource === 'ust_curve_fallback'
                    ? 'border-l-2 border-l-amber-600 text-warn'
                    : pricingSource === 'unavailable'
                      ? 'border-l-2 border-l-slate-400 text-muted'
                      : 'border-l-2 border-l-info text-secondary',
                )}
              >
                <span className="font-medium shrink-0">{sourceMeta.label}</span>
                <span>{pricingSourceNote}</span>
              </div>
            )}

            {/* Discrete 25bp Probability Distribution / Full Path Matrix */}
            {horizons.length > 0 && (
              <div className="flex flex-col gap-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <Segmented
                    ariaLabel="利率概率视图切换"
                    value={probView}
                    options={VIEW_OPTIONS}
                    onChange={setProbView}
                    size="xs"
                  />
                  {probView === 'single' && (
                    <div role="group" aria-label="概率分布期限选择" className="flex flex-wrap items-center gap-1.5">
                      {horizons.map((h) => {
                        const active = activeHorizon?.horizon_key === h.horizon_key
                        return (
                          <button
                            key={h.horizon_key}
                            type="button"
                            aria-pressed={active}
                            onClick={() => setSelectedHorizonKey(h.horizon_key)}
                            className={cn(
                              'rounded-full border px-2.5 py-1 font-mono text-xs transition-colors',
                              active
                                ? 'border-info/45 bg-info/10 font-semibold text-info'
                                : 'border-border bg-surface text-secondary hover:border-border-strong hover:text-primary',
                            )}
                          >
                            {h.horizon_key.toUpperCase()}
                          </button>
                        )
                      })}
                    </div>
                  )}
                </div>

                {probView === 'single' && activeHorizon ? (
                  <div data-testid="fed-prob-distribution" className="tb-porcelain flex flex-col gap-3 p-4">
                    <div className="flex flex-wrap items-baseline justify-between gap-2 border-b border-border pb-2 text-xs tabular-nums">
                      <div className="flex flex-wrap items-baseline gap-2">
                        <span className="font-semibold text-primary">
                          {activeHorizon.horizon_key.toUpperCase()} · {activeHorizon.label_zh}
                        </span>
                        {activeHorizon.target_date && (
                          <span className="font-mono text-muted">目标合约 {activeHorizon.target_date}</span>
                        )}
                      </div>
                      <span className="font-mono text-secondary">
                        隐含变动 {fmtSignedBp(activeHorizon.delta_vs_current_bp, 1)}
                      </span>
                    </div>

                    <div className="flex flex-col gap-2">
                      {sortedBuckets.map((bucket) => {
                        const tone = bucketBarTone(bucket.delta_bp)
                        const isModal = bucket.delta_bp === activeHorizon.modal_step_bp
                        const widthPct = Math.max(0, Math.min(100, bucket.probability_pct))
                        return (
                          <div
                            key={bucket.delta_bp}
                            data-bucket-bp={bucket.delta_bp}
                            data-modal={isModal ? 'true' : 'false'}
                            className={cn(
                              'grid grid-cols-1 items-center gap-2 rounded-lg px-2.5 py-1.5 text-xs tabular-nums sm:grid-cols-[200px_1fr_84px]',
                              isModal ? 'bg-elevated ring-1 ring-inset ring-info/35' : 'bg-transparent',
                            )}
                          >
                            <div className="flex items-center justify-between gap-2 sm:justify-start">
                              <span className={cn('font-mono font-medium', tone.text)}>
                                {bucket.target_lower.toFixed(2)}%–{bucket.target_upper.toFixed(2)}%
                              </span>
                              <span className="text-muted">{bucket.label_zh}</span>
                            </div>

                            <div className={cn('h-3 w-full overflow-hidden rounded-full', tone.track)}>
                              <div
                                className={cn('h-full rounded-full transition-[width] duration-300', tone.bar)}
                                style={{ width: `${widthPct.toFixed(1)}%` }}
                              />
                            </div>

                            <div className="flex items-center justify-end gap-1.5 font-mono">
                              {isModal && (
                                <span className="rounded bg-info/12 px-1.5 py-0.5 font-sans text-xs font-medium text-info">
                                  众数
                                </span>
                              )}
                              <span className={cn('font-semibold', isModal ? 'text-primary' : 'text-secondary')}>
                                {bucket.probability_pct.toFixed(1)}%
                              </span>
                            </div>
                          </div>
                        )
                      })}
                    </div>

                    {activeWeightedRate != null && (
                      <div
                        data-testid="fed-weighted-formula"
                        className="flex flex-wrap items-center justify-between gap-2 border-t border-border pt-2.5 text-xs tabular-nums"
                      >
                        <span className="text-secondary">
                          加权预期利率 = Σ(区间中枢 × 概率) ={' '}
                          <strong className="font-mono font-semibold text-primary">
                            {activeWeightedRate.toFixed(2)}%
                          </strong>
                        </span>
                        <span className="font-mono text-muted">
                          众数档位 {fmtStepDeltaBp(activeHorizon.modal_step_bp)}
                        </span>
                      </div>
                    )}
                  </div>
                ) : (
                  <ProbabilityMatrixTable horizons={horizons} />
                )}
              </div>
            )}

            {/* Daylight ZQ Futures Forward Curve */}
            {futuresStrip.length >= 2 ? (
              <div className="flex flex-col gap-1.5">
                <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted">
                  <span>ZQ 联邦基金期货远期隐含利率曲线</span>
                  <span className="font-mono tabular-nums">{futuresStrip.length} 个活跃合约节点 · 悬停圆点查看合约详情</span>
                </div>
                <FedFuturesCurveSvg
                  nodes={futuresStrip}
                  baselineRate={fedRatePath?.baseline_rate}
                  baselineSource={fedRatePath?.baseline_source}
                />
              </div>
            ) : (
              <div className="tb-porcelain px-4 py-5 text-center text-xs text-muted">
                暂无 ZQ 联邦基金期货曲线数据
              </div>
            )}

            <ShortEndCurveStrip nodes={curveNodes} />
          </div>
        )}
      </TelemetryPlate>
    </div>
  )
}
