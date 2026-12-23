import type { FedFuturesNodeModel, FedRatePathModel, RateCurveNodeModel } from '@/api/queries'
import { StatusBadge } from '@/components/Primitives'
import { TelemetryPlate } from '@/components/TelemetryPlate'
import { cn } from '@/lib/utils'
import { isNum } from './marketFormat'

const EXPLAINER_STEPS: readonly string[] = [
  '曲线由联邦基金期货（ZQ）月度合约隐含利率（100 − 结算价）连接而成；水平虚线标注当前基准利率（优先 EFFR，其次目标区间中枢）。',
  '「未来 12M 定价变动」按基准利率 − 12 个月隐含终点计算：正值代表市场隐含降息，负值代表市场隐含加息，每 25bp 折算 1 次常规操作。',
  '短端利率锚（EFFR / SOFR / IORB 与 3M–2Y 美债收益率）用于对照市场前沿定价与现货资金利率的背离，仅作客观定价观测。',
]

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

const HOLD_BAND_BP = 12.5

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
  // Turn "2027-06" or "202706" into compact "27/06" when helpful so axis stays crisp.
  const m = raw.match(/^(\d{4})[-/]?(\d{2})$/)
  if (m) return `${m[1]!.slice(2)}/${m[2]}`
  return raw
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
    <div className="rounded-lg border border-white/[0.07] bg-[#08080A]/50 p-3">
      <svg
        data-testid="fed-futures-curve-svg"
        viewBox={`0 0 ${width} ${height}`}
        role="img"
        aria-label="ZQ 联邦基金期货隐含利率曲线"
        className="h-auto w-full select-none"
      >
        <defs>
          <linearGradient id="tb-zq-curve-fill" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="rgba(222, 192, 138, 0.22)" />
            <stop offset="100%" stopColor="rgba(222, 192, 138, 0.01)" />
          </linearGradient>
        </defs>

        {yTicks.map((tick) => (
          <g key={`y-${tick.y.toFixed(1)}`}>
            <line
              x1={padL}
              y1={tick.y}
              x2={width - padR}
              y2={tick.y}
              stroke="rgba(255, 255, 255, 0.07)"
              strokeWidth={1}
            />
            <text
              x={padL - 8}
              y={tick.y + 4}
              textAnchor="end"
              fontSize={12}
              fill="#94A3B8"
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
              stroke="rgba(94, 234, 212, 0.65)"
              strokeWidth={1.25}
              strokeDasharray="5 4"
            />
            <text
              x={width - padR}
              y={baselineY > padT + 16 ? baselineY - 6 : baselineY + 14}
              textAnchor="end"
              fontSize={12}
              fill="#6AE5BC"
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
          stroke="#F0C67B"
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
                fill="#0B1019"
                stroke="#F0C67B"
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
                  fill="#94A3B8"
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

function ShortEndCurveStrip({ nodes }: { nodes: readonly RateCurveNodeModel[] }) {
  if (nodes.length === 0) return null
  return (
    <div className="flex flex-col gap-2">
      <div className="flex items-center justify-between gap-2">
        <span className="text-xs font-medium uppercase tracking-[0.06em] text-muted">
          短端利率锚与国债前沿（Curve Nodes）
        </span>
      </div>
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4 lg:grid-cols-7">
        {nodes.map((node) => (
          <div
            key={node.key}
            title={`${node.label}${node.as_of ? ` · 截至 ${node.as_of}` : ''}`}
            className="flex flex-col gap-0.5 rounded-md border border-white/[0.07] bg-[#08080A]/50 px-3 py-2 tabular-nums"
          >
            <span className="text-xs text-muted">{node.label || node.key}</span>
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
  const hasAsOf = Boolean(fedRatePath?.as_of)
  const curveNodes = fedRatePath?.curve_nodes ?? []
  const futuresStrip = (fedRatePath?.futures_strip ?? []).filter((n) => isNum(n.implied_rate))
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
        curveNodes.some((n) => isNum(n.rate))),
  )

  const subtitle =
    fedRatePath && (hasAsOf || fedRatePath.stance_label_zh)
      ? `${hasAsOf ? `截至 ${fedRatePath.as_of}` : '暂未同步'}${fedRatePath.stance_label_zh ? ` · ${fedRatePath.stance_label_zh}` : ''}`
      : '暂未同步'

  const priced = fmtPricedChange(fedRatePath?.priced_cuts_12m_bp, fedRatePath?.priced_cuts_12m_steps)
  const invBp = fedRatePath?.front_curve_inversion_bp
  const invCls = !isNum(invBp) ? 'text-muted' : invBp < -25 ? 'text-neg' : invBp < 0 ? 'text-warn' : 'text-pos'

  const badgeTone = !isNum(fedRatePath?.priced_cuts_12m_bp)
    ? 'neutral'
    : fedRatePath!.priced_cuts_12m_bp! >= HOLD_BAND_BP
      ? 'pos'
      : fedRatePath!.priced_cuts_12m_bp! <= -HOLD_BAND_BP
        ? 'warn'
        : 'neutral'

  return (
    <div data-testid="fed-rate-path-card">
      <TelemetryPlate
        title="美联储利率路径与 ZQ 期货定价"
        ariaLabel="美联储利率路径与 ZQ 期货定价"
        subtitle={subtitle}
        explainerTitle="美联储利率路径与 ZQ 期货定价 · 怎么看"
        explainerSteps={EXPLAINER_STEPS}
        actions={
          hasAnyNumeric && fedRatePath?.stance_label_zh ? (
            <StatusBadge tone={badgeTone}>
              {isNum(fedRatePath.priced_cuts_12m_bp) && fedRatePath.priced_cuts_12m_bp >= HOLD_BAND_BP
                ? '偏宽松定价'
                : isNum(fedRatePath.priced_cuts_12m_bp) && fedRatePath.priced_cuts_12m_bp <= -HOLD_BAND_BP
                  ? '偏紧缩定价'
                  : '定价持平'}
            </StatusBadge>
          ) : undefined
        }
      >
        {!hasAnyNumeric ? (
          <div className="rounded-lg border border-white/[0.07] bg-[#08080A]/50 px-4 py-6 text-center text-xs text-muted">
            暂无联邦基金利率与 ZQ 期货路径数据，待宏观数据同步后自动展示。
          </div>
        ) : (
          <div className="flex flex-col gap-4">
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-5 tabular-nums">
              <div className="flex flex-col gap-1 rounded-lg border border-white/[0.07] bg-[#08080A]/50 px-3.5 py-2.5">
                <span className="text-xs text-muted">目标区间</span>
                <span
                  className={cn(
                    'font-mono text-table font-semibold',
                    isNum(fedRatePath?.target_lower) || isNum(fedRatePath?.target_upper) ? 'text-primary' : 'text-muted',
                  )}
                >
                  {fmtTargetRange(fedRatePath?.target_lower, fedRatePath?.target_upper)}
                </span>
                <span className="font-mono text-xs text-secondary">
                  中枢 {fmtRate(fedRatePath?.target_mid)}
                </span>
              </div>

              <div className="flex flex-col gap-1 rounded-lg border border-white/[0.07] bg-[#08080A]/50 px-3.5 py-2.5">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs text-muted">基准利率</span>
                  {fedRatePath?.baseline_source && (
                    <span className="rounded border border-white/[0.09] bg-white/[0.03] px-1.5 font-mono text-xs text-secondary">
                      {fedRatePath.baseline_source}
                    </span>
                  )}
                </div>
                <span className={cn('font-mono text-table font-semibold', isNum(fedRatePath?.baseline_rate) ? 'text-primary' : 'text-muted')}>
                  {fmtRate(fedRatePath?.baseline_rate)}
                </span>
                <span className="font-mono text-xs text-secondary">
                  SOFR {fmtRate(fedRatePath?.sofr)} · IORB {fmtRate(fedRatePath?.iorb)}
                </span>
              </div>

              <div className="flex flex-col gap-1 rounded-lg border border-white/[0.07] bg-[#08080A]/50 px-3.5 py-2.5">
                <span className="text-xs text-muted">6M / 12M 隐含终点</span>
                <span
                  className={cn(
                    'font-mono text-table font-semibold',
                    isNum(fedRatePath?.terminal_6m_rate) || isNum(fedRatePath?.terminal_12m_rate) ? 'text-primary' : 'text-muted',
                  )}
                >
                  {fmtRate(fedRatePath?.terminal_6m_rate)} / {fmtRate(fedRatePath?.terminal_12m_rate)}
                </span>
                <span className="font-mono text-xs text-secondary">
                  EFFR {fmtRate(fedRatePath?.effr)}
                </span>
              </div>

              <div className="flex flex-col gap-1 rounded-lg border border-white/[0.07] bg-[#08080A]/50 px-3.5 py-2.5">
                <span className="text-xs text-muted">未来 12M 隐含降/加息</span>
                <span className={cn('font-mono text-table font-semibold', priced.cls)}>
                  {priced.primary}
                </span>
                <span className="font-mono text-xs text-secondary">{priced.meta}</span>
              </div>

              <div className="flex flex-col gap-1 rounded-lg border border-white/[0.07] bg-[#08080A]/50 px-3.5 py-2.5">
                <span className="text-xs text-muted">2Y − 基准利差</span>
                <span className={cn('font-mono text-table font-semibold', invCls)}>
                  {fmtSignedBp(invBp)}
                </span>
                <span className="text-xs text-secondary">
                  {!isNum(invBp) ? '缺 2Y 或基准利率' : invBp < 0 ? '短端倒挂定价宽松' : '曲线正斜率'}
                </span>
              </div>
            </div>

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
              <div className="rounded-lg border border-white/[0.07] bg-[#08080A]/50 px-4 py-5 text-center text-xs text-muted">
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
