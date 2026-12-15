import { useQuery } from '@tanstack/react-query'
import { Fragment, useEffect, useMemo, useState } from 'react'
import { useLocation } from 'react-router'
import {
  type CreditLiquidityCard,
  type IvPoint,
  type StatusResponse,
  type VolatilityScreen,
  statusQuery,
  volatilityQuery,
} from '@/api/queries'
import { ResponsiveSvgChart } from '@/components/charts/ResponsiveSvgChart'
import { type SyncedGroupPane, SyncedPaneGroup } from '@/components/charts/SyncedPaneGroup'
import { CHART_COLORS } from '@/components/charts/chartTheme'
import { Disclosure, MethodNote, PageSkeleton, Segmented, StaleMark } from '@/components/Primitives'
import { CHART_RANGE_OPTIONS, CHART_RANGE_STORAGE_KEY, type ChartRange } from '@/lib/chartRange'
import { delta, reading } from '@/lib/format'
import { formatShortDate, resolveStaleStatus } from '@/lib/stale'
import { useLocalStorageState } from '@/lib/urlState'
import { cn } from '@/lib/utils'
import { CrossAssetPcaPanel } from './CrossAssetPcaPanel'
import { PlumbingPanel } from './PlumbingPanel'

const REGIME_STYLE: Record<VolatilityScreen['iv_curve']['regime'], { label: string; chip: string; stroke: string }> = {
  contango: {
    label: '正向（Contango）',
    chip: 'border-emerald-500/25 bg-emerald-500/12 text-emerald-300',
    stroke: CHART_COLORS.pos,
  },
  flat: {
    label: '趋平（Flat）',
    chip: 'border-amber-500/28 bg-amber-500/14 text-amber-300',
    stroke: CHART_COLORS.warn,
  },
  backwardation: {
    label: '倒挂（Backwardation）',
    chip: 'border-rose-500/28 bg-rose-500/14 text-rose-300',
    stroke: CHART_COLORS.neg,
  },
  unknown: {
    label: '数据不足',
    chip: 'border-border bg-elevated text-muted-foreground',
    stroke: CHART_COLORS.benchB,
  },
}

const TERM_NODES = ['VIX9D', 'VIX', 'VIX3M', 'VIX6M'] as const

function signedDiff(value: number | null | undefined, digits = 2): string {
  if (value == null) return '—'
  return `${value > 0 ? '+' : ''}${value.toFixed(digits)}`
}

function pctLabel(value: number | null | undefined): string {
  return value == null ? '—' : `${value.toFixed(0)}%`
}

function pctTone(value: number | null | undefined): string {
  if (value == null) return 'bg-slate-600'
  if (value >= 85) return 'bg-rose-400'
  if (value >= 65) return 'bg-amber-400'
  return 'bg-emerald-400'
}

export function VolatilityPage({ embedded = false }: { embedded?: boolean } = {}) {
  const query = useQuery(volatilityQuery)
  const status = useQuery(statusQuery)
  const location = useLocation()
  const [range, setRange] = useLocalStorageState<ChartRange>(CHART_RANGE_STORAGE_KEY, '6M')

  const data = query.data
  useEffect(() => {
    if (!data || !location.hash) return
    const targetId = location.hash.replace(/^#/, '')
    if (!targetId) return
    const el = document.getElementById(targetId)
    el?.scrollIntoView?.({ behavior: 'smooth', block: 'start' })
  }, [data, location.hash])

  const historyPanes = useMemo<SyncedGroupPane[]>(() => {
    if (!data) return []
    const byKey = Object.fromEntries(data.iv_curve.history.map((s) => [s.key, s]))
    return [
      {
        id: 'vol-vix',
        title: 'VIX / VIX3M / VXN 历史走势',
        height: 192,
        emptyMessage: '暂无 CBOE 历史序列',
        series: ['VIX', 'VIX3M', 'VXN'].map((k) => ({
          id: k.toLowerCase(),
          label: k,
          kind: 'line' as const,
          data: (byKey[k]?.points ?? []).map((p) => ({ time: p.date, value: p.value })),
          formatValue: (v) => v.toFixed(2),
        })),
      },
      {
        id: 'vol-skew',
        title: 'CBOE SKEW 历史走势',
        height: 192,
        emptyMessage: '暂无 SKEW 历史序列',
        series: [
          {
            id: 'skew',
            label: 'SKEW',
            kind: 'line' as const,
            data: (byKey.SKEW?.points ?? []).map((p) => ({ time: p.date, value: p.value })),
            formatValue: (v) => v.toFixed(1),
          },
        ],
      },
    ]
  }, [data])

  if (query.isPending) return <PageSkeleton />
  if (query.isError) return <p className="p-6 text-sm text-rose-300">{query.error.message}</p>
  if (!data) return null

  const pointsSummary = data.iv_curve.points
    .map((p) => `${p.key} ${p.value == null ? '—' : p.value.toFixed(1)}`)
    .join(' · ')

  const content = (
    <div className={cn('flex flex-col gap-3', !embedded && 'mx-auto max-w-[1440px] p-3')}>
      <Header data={data} range={range} onRange={setRange} embedded={embedded} />

      <div className="grid items-start gap-3 lg:grid-cols-12">
        <div id="iv" className="lg:col-span-6">
          <IvTermCurvePanel data={data} />
        </div>
        <div id="credit" className="lg:col-span-6">
          <CreditLiquidityTable items={data.credit_liquidity} statusData={status.data} screenAsOf={data.as_of} />
        </div>
      </div>

      <Disclosure
        ariaLabel="CBOE IV 节点明细"
        label="CBOE IV 节点明细"
        summary={pointsSummary || '无节点数据'}
        badge={<span className="text-[11px] text-muted-foreground tabular-nums">{data.iv_curve.points.length} 节点</span>}
      >
        <IvNodesTable points={data.iv_curve.points} />
      </Disclosure>

      <section aria-label="IV 历史走势">
        <SyncedPaneGroup panes={historyPanes} range={range} layout="grid" />
      </section>

      <div id="cross-asset">
        <CrossAssetPcaPanel />
      </div>

      {data.funding_credit_leverage && <PlumbingPanel data={data.funding_credit_leverage} range={range} />}
    </div>
  )

  if (embedded) return content

  return <main className="min-h-0 flex-1 overflow-y-auto bg-canvas">{content}</main>
}

function Header({
  data,
  range,
  onRange,
  embedded = false,
}: {
  data: VolatilityScreen
  range: ChartRange
  onRange: (r: ChartRange) => void
  embedded?: boolean
}) {
  const style = REGIME_STYLE[data.iv_curve.regime]
  const Heading = embedded ? 'h2' : 'h1'
  return (
    <section
      aria-label="波动顶部"
      className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-border bg-surface px-3 py-2"
    >
      <div className="flex flex-wrap items-center gap-2 text-xs">
        <Heading className="text-base font-semibold tracking-tight text-foreground">波动、信用与期权 IV 曲线</Heading>
        <span className={cn('rounded border px-2 py-0.5 font-medium', style.chip)}>{style.label}</span>
        <span className="text-muted-foreground">{data.iv_curve.regime_note}</span>
        <MethodNote title="波动与信用口径">
          <p>
            规则 {data.volatility_version} · 截至 {data.as_of ?? '—'}。期限曲线的 1 周前 / 1 月前对比线由 CBOE 节点
            差值口径（change_mode = diff）精确反推（value − change_1w / value − change_1m），不做近似。
          </p>
          <p className="mt-1.5">
            信用与跨资产表逐行核对新鲜度账本：过期或隔离数据统一中性去饱和显示；周度序列（如 NFCI）标明「周度」，不按日度滞后误判。
          </p>
        </MethodNote>
      </div>
      <div className="flex items-center gap-1.5 text-xs">
        <span className="text-muted-foreground">区间</span>
        <Segmented ariaLabel="波动图表区间" value={range} options={CHART_RANGE_OPTIONS} onChange={onRange} size="xs" />
      </div>
    </section>
  )
}

function IvTermCurvePanel({ data }: { data: VolatilityScreen }) {
  const byKey = Object.fromEntries(data.iv_curve.points.map((p) => [p.key, p]))
  const termPoints = TERM_NODES.map((key) => ({ key, point: byKey[key] }))
  const stroke = REGIME_STYLE[data.iv_curve.regime].stroke
  const vxn = byKey.VXN
  const skew = byKey.SKEW

  // domain/volatility.py computes IV node changes strictly as diff (value_now - value_then).
  const todayVals = termPoints.map((n) => n.point?.value ?? null)
  const w1Vals = termPoints.map((n) =>
    n.point?.value != null && n.point.change_1w != null ? n.point.value - n.point.change_1w : null,
  )
  const m1Vals = termPoints.map((n) =>
    n.point?.value != null && n.point.change_1m != null ? n.point.value - n.point.change_1m : null,
  )
  const allNumeric = [...todayVals, ...w1Vals, ...m1Vals].filter((v): v is number => v != null)
  const todayCount = todayVals.filter((v): v is number => v != null).length
  const hasW1 = w1Vals.filter((v): v is number => v != null).length >= 2
  const hasM1 = m1Vals.filter((v): v is number => v != null).length >= 2

  return (
    <section aria-label="期权 IV 期限曲线" className="flex flex-col gap-2.5 rounded-lg border border-border bg-surface p-3">
      <figure>
        <figcaption className="mb-1.5 flex flex-wrap items-center justify-between gap-2 text-xs">
          <span className="font-medium text-foreground">CBOE VIX 期限结构（VIX9D → VIX → VIX3M → VIX6M）</span>
          <span className="flex items-center gap-3 text-[11px] text-muted-foreground">
            <span className="inline-flex items-center gap-1">
              <span className="inline-block h-0.5 w-3.5" style={{ backgroundColor: stroke }} />
              今日
            </span>
            {hasW1 && (
              <span className="inline-flex items-center gap-1">
                <span className="inline-block w-3.5 border-t border-dashed border-slate-400" />
                1周前
              </span>
            )}
            {hasM1 && (
              <span className="inline-flex items-center gap-1">
                <span className="inline-block w-3.5 border-t border-dotted border-slate-500" />
                1月前
              </span>
            )}
          </span>
        </figcaption>

        {todayCount >= 2 ? (
          <div className="rounded-md border border-border bg-inset px-1 py-1">
            <ResponsiveSvgChart height={192} defaultWidth={560} minWidth={260} ariaLabel="CBOE IV 期限结构图">
              {({ width, height }) => {
                const padLeft = 44
                const padRight = 20
                const curveInset = Math.max(24, Math.min(44, Math.round(width * 0.06)))
                const padTop = 26
                const padBottom = 28
                const plotLeft = padLeft + curveInset
                const plotRight = width - padRight - curveInset
                const plotW = Math.max(60, plotRight - plotLeft)
                const plotH = height - padTop - padBottom
                const minVal = allNumeric.length ? Math.min(...allNumeric) : 10
                const maxVal = allNumeric.length ? Math.max(...allNumeric) : 30
                const span = Math.max(2, maxVal - minVal)
                const yMin = Math.max(0, minVal - span * 0.2)
                const yMax = maxVal + span * 0.22

                const toCoords = (vals: (number | null)[]) =>
                  vals.map((val, idx) => {
                    const x = plotLeft + (plotW / (TERM_NODES.length - 1)) * idx
                    const y = val == null ? null : padTop + ((yMax - val) / (yMax - yMin || 1)) * plotH
                    return { key: TERM_NODES[idx]!, value: val, x, y }
                  })

                const todayCoords = toCoords(todayVals)
                const w1Coords = toCoords(w1Vals)
                const m1Coords = toCoords(m1Vals)

                const toPolyline = (coords: ReturnType<typeof toCoords>) =>
                  coords
                    .filter((c): c is { key: (typeof TERM_NODES)[number]; value: number; x: number; y: number } => c.y != null)
                    .map((c) => `${c.x.toFixed(1)},${c.y.toFixed(1)}`)
                    .join(' ')

                const todayPoly = toPolyline(todayCoords)
                const w1Poly = toPolyline(w1Coords)
                const m1Poly = toPolyline(m1Coords)

                return (
                  <>
                    {[0, 0.5, 1].map((t) => {
                      const y = padTop + t * plotH
                      const labelVal = yMax - t * (yMax - yMin)
                      return (
                        <g key={t}>
                          <line
                            x1={padLeft}
                            x2={width - padRight}
                            y1={y}
                            y2={y}
                            stroke={CHART_COLORS.gridHorz}
                            strokeWidth="1"
                          />
                          <text x={padLeft - 8} y={y + 4} textAnchor="end" fontSize="10" fill={CHART_COLORS.axisText}>
                            {labelVal.toFixed(1)}
                          </text>
                        </g>
                      )
                    })}
                    {hasM1 && (
                      <polyline
                        data-curve="1m"
                        points={m1Poly}
                        fill="none"
                        stroke="#4B586E"
                        strokeWidth="1.5"
                        strokeDasharray="2 3"
                        strokeLinejoin="round"
                      />
                    )}
                    {hasW1 && (
                      <polyline
                        data-curve="1w"
                        points={w1Poly}
                        fill="none"
                        stroke="#94A3B8"
                        strokeWidth="1.5"
                        strokeDasharray="5 3"
                        strokeLinejoin="round"
                      />
                    )}
                    <polyline
                      data-curve="today"
                      points={todayPoly}
                      fill="none"
                      stroke={stroke}
                      strokeWidth="2.5"
                      strokeLinejoin="round"
                    />
                    {todayCoords.map((c) => (
                      <g key={c.key}>
                        {c.y != null && (
                          <>
                            <circle
                              cx={c.x}
                              cy={c.y}
                              r="4.5"
                              fill={stroke}
                              stroke={CHART_COLORS.inset}
                              strokeWidth="1.5"
                            />
                            <text
                              x={c.x}
                              y={c.y - 10}
                              textAnchor="middle"
                              fontSize="11"
                              fontWeight="600"
                              fill={CHART_COLORS.primaryText}
                            >
                              {c.value?.toFixed(2)}
                            </text>
                          </>
                        )}
                        <text x={c.x} y={height - 8} textAnchor="middle" fontSize="11" fill={CHART_COLORS.labelText}>
                          {c.key}
                        </text>
                      </g>
                    ))}
                  </>
                )
              }}
            </ResponsiveSvgChart>
          </div>
        ) : (
          <p className="flex h-48 items-center justify-center rounded-md border border-dashed border-border bg-inset text-xs text-muted-foreground">
            CBOE 期限节点数据不足
          </p>
        )}
      </figure>

      {/* Single-line ratio chips */}
      <div
        aria-label="期限比值判定"
        role="region"
        className="flex flex-wrap items-center gap-2 border-t border-border pt-2 text-xs tabular-nums"
      >
        {data.iv_curve.ratios.map((r) => (
          <article
            key={r.key}
            aria-label={r.label}
            className="inline-flex items-center gap-1.5 rounded border border-border bg-inset px-2 py-1"
            title={`利差 ${signedDiff(r.spread)} · 1Y分位 ${pctLabel(r.pct_1y)} · 5Y分位 ${pctLabel(r.pct_5y)} · 截至 ${r.as_of ?? '—'}`}
          >
            <span className="text-muted-foreground">{r.label}</span>
            <span className="font-mono font-semibold text-foreground">{r.ratio == null ? '—' : r.ratio.toFixed(4)}</span>
            <span
              className={cn(
                'rounded border px-1 py-0 text-[10px] font-medium',
                r.inverted == null
                  ? 'border-border bg-elevated text-muted-foreground'
                  : r.inverted
                    ? 'border-rose-500/28 bg-rose-500/14 text-rose-300'
                    : 'border-emerald-500/25 bg-emerald-500/12 text-emerald-300',
              )}
            >
              {r.inverted == null ? '数据不足' : r.inverted ? '倒挂 (>1)' : '正向 (≤1)'}
            </span>
          </article>
        ))}
      </div>

      {/* Compact single-row VXN & SKEW side readouts */}
      <div className="grid grid-cols-1 gap-2 border-t border-border pt-2 sm:grid-cols-2">
        <CompactIvNode title="VXN · 纳指100" point={vxn} />
        <CompactIvNode title="SKEW · 尾部左偏" point={skew} />
      </div>

      {/* Honest GEX footnote */}
      <section
        aria-label="SPX GEX 扩展槽"
        className="flex flex-wrap items-center justify-between gap-2 border-t border-dashed border-border pt-2 text-[11px] text-muted-foreground"
      >
        <div className="flex items-center gap-1.5">
          <span className="font-medium text-foreground">SPX GEX</span>
          <span className="rounded border border-border bg-elevated px-1.5 py-0 text-[10px] text-slate-300">
            {data.gex.available ? '已接入' : '暂未接入 · 预留扩展槽'}
          </span>
        </div>
        <span className="truncate" title={data.gex.note}>
          {data.gex.note}
        </span>
      </section>
    </section>
  )
}

function CompactIvNode({ title, point }: { title: string; point: IvPoint | undefined }) {
  return (
    <article
      aria-label={point?.key ?? title}
      className="flex items-center justify-between gap-2 rounded border border-border bg-inset px-2.5 py-1.5 text-xs tabular-nums"
    >
      <div className="min-w-0">
        <div className="text-[11px] text-muted-foreground">{title}</div>
        <div className="flex items-baseline gap-1.5">
          <span className="font-mono text-sm font-semibold text-foreground">
            {point?.value == null ? '—' : point.value.toFixed(2)}
          </span>
          <span className="font-mono text-[11px] text-muted-foreground">1日 {signedDiff(point?.change_1d)}</span>
        </div>
      </div>
      <div className="flex flex-col items-end gap-0.5 text-[11px] text-muted-foreground">
        <span className="font-mono">
          1Y {pctLabel(point?.pct_1y)} · 5Y {pctLabel(point?.pct_5y)}
        </span>
        <div className="w-24">
          <PercentileBar value={point?.pct_1y} />
        </div>
      </div>
    </article>
  )
}

function PercentileBar({
  value,
  neutral = false,
  muted = false,
}: {
  value: number | null | undefined
  neutral?: boolean
  muted?: boolean
}) {
  return (
    <div className="h-1.5 w-full overflow-hidden rounded-full bg-elevated">
      <div
        className={cn(
          'h-full rounded-full',
          muted || value == null ? 'bg-slate-600' : neutral ? 'bg-sky-400' : pctTone(value),
        )}
        style={{ width: `${value == null ? 0 : Math.min(100, Math.max(0, value))}%` }}
      />
    </div>
  )
}

function IvNodesTable({ points }: { points: IvPoint[] }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-xs tabular-nums">
        <thead className="bg-inset text-[11px] text-muted-foreground">
          <tr className="border-b border-border">
            <th className="px-3 py-1.5 text-left font-normal">节点</th>
            <th className="px-2 py-1.5 text-right font-normal">最新</th>
            <th className="px-2 py-1.5 text-right font-normal">1日</th>
            <th className="px-2 py-1.5 text-right font-normal">1周</th>
            <th className="px-2 py-1.5 text-right font-normal">1月</th>
            <th className="px-2 py-1.5 text-right font-normal">1Y 分位</th>
            <th className="px-2 py-1.5 text-right font-normal">5Y 分位</th>
            <th className="px-2 py-1.5 text-left font-normal">来源</th>
            <th className="px-2 py-1.5 text-right font-normal">历史样本</th>
            <th className="px-3 py-1.5 text-right font-normal">截至</th>
          </tr>
        </thead>
        <tbody>
          {points.map((p) => (
            <tr key={p.key} className="border-b border-border last:border-0 hover:bg-hover/60">
              <td className="px-3 py-1.5">
                <span className="font-mono font-medium text-foreground">{p.key}</span>
                <span className="ml-2 text-muted-foreground">{p.label}</span>
              </td>
              <td className="px-2 py-1.5 text-right font-mono font-semibold text-foreground">
                {p.value == null ? '—' : p.value.toFixed(2)}
              </td>
              <td className="px-2 py-1.5 text-right font-mono">{signedDiff(p.change_1d)}</td>
              <td className="px-2 py-1.5 text-right font-mono">{signedDiff(p.change_1w)}</td>
              <td className="px-2 py-1.5 text-right font-mono">{signedDiff(p.change_1m)}</td>
              <td className="px-2 py-1.5 text-right font-mono">{pctLabel(p.pct_1y)}</td>
              <td className="px-2 py-1.5 text-right font-mono">{pctLabel(p.pct_5y)}</td>
              <td className="px-2 py-1.5 text-muted-foreground">{p.source}</td>
              <td className="px-2 py-1.5 text-right font-mono text-muted-foreground">
                {p.obs_count.toLocaleString('en-US')}
              </td>
              <td className="px-3 py-1.5 text-right font-mono text-muted-foreground">{p.as_of ?? '—'}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function CreditLiquidityTable({
  items,
  statusData,
  screenAsOf,
}: {
  items: CreditLiquidityCard[]
  statusData: StatusResponse | undefined
  screenAsOf: string | null
}) {
  const [expandedKey, setExpandedKey] = useState<string | null>(null)

  return (
    <section aria-label="信用与跨资产流动性" className="overflow-x-auto rounded-lg border border-border bg-surface">
      <div className="flex items-center justify-between gap-2 border-b border-border bg-inset px-3 py-1.5 text-[11px] text-muted-foreground">
        <span className="font-medium text-foreground">信用、利率与跨资产流动性</span>
        <span>点击行展开来源与分位</span>
      </div>
      <table className="w-full border-collapse text-xs tabular-nums">
        <thead className="sticky top-0 bg-inset text-[11px] text-muted-foreground">
          <tr className="border-b border-border">
            <th className="px-2.5 py-1.5 text-left font-normal">名称</th>
            <th className="px-2 py-1.5 text-right font-normal">读数</th>
            <th className="px-2 py-1.5 text-right font-normal">1日</th>
            <th className="px-2 py-1.5 text-right font-normal">1周</th>
            <th className="px-2 py-1.5 text-right font-normal">1月</th>
            <th className="px-2 py-1.5 text-left font-normal">1Y 分位</th>
            <th className="px-2.5 py-1.5 text-right font-normal">截至</th>
          </tr>
        </thead>
        <tbody>
          {items.map((item) => {
            const staleInfo = resolveStaleStatus(item.key, item.as_of, item.cadence, statusData, screenAsOf)
            const isStale = staleInfo.stale
            const isExpanded = expandedKey === item.key
            const isWeekly = item.cadence === 'weekly'
            return (
              <Fragment key={item.key}>
                <tr
                  aria-label={item.label}
                  data-key={item.key}
                  data-stale={isStale ? 'true' : 'false'}
                  onClick={() => setExpandedKey((prev) => (prev === item.key ? null : item.key))}
                  className={cn(
                    'cursor-pointer border-b border-border last:border-0 transition-colors hover:bg-hover/60',
                    isStale && 'bg-inset/50 text-slate-500',
                  )}
                >
                  <td className="max-w-[175px] truncate px-2.5 py-1.5" title={item.label}>
                    <span className={cn('font-medium', isStale ? 'text-slate-500' : 'text-foreground')}>
                      {item.label}
                    </span>
                    {isWeekly && (
                      <span className="ml-1 rounded border border-border bg-elevated px-1 py-0 text-[10px] text-muted-foreground">
                        周度
                      </span>
                    )}
                  </td>
                  <td
                    className={cn(
                      'px-2 py-1.5 text-right font-mono font-semibold whitespace-nowrap',
                      isStale ? 'text-slate-500' : 'text-foreground',
                    )}
                  >
                    {reading(item.value, item.unit)}
                  </td>
                  <td
                    className={cn(
                      'px-2 py-1.5 text-right font-mono whitespace-nowrap',
                      isStale ? 'text-slate-500' : 'text-slate-200',
                    )}
                  >
                    {isWeekly ? '—' : delta(item.change_1d, item.change_mode, item.unit)}
                  </td>
                  <td
                    className={cn(
                      'px-2 py-1.5 text-right font-mono whitespace-nowrap',
                      isStale ? 'text-slate-500' : 'text-slate-200',
                    )}
                  >
                    {delta(item.change_1w, item.change_mode, item.unit)}
                  </td>
                  <td
                    className={cn(
                      'px-2 py-1.5 text-right font-mono whitespace-nowrap',
                      isStale ? 'text-slate-500' : 'text-slate-200',
                    )}
                  >
                    {delta(item.change_1m, item.change_mode, item.unit)}
                  </td>
                  <td className="px-2 py-1.5 whitespace-nowrap">
                    <div className="flex items-center gap-1.5">
                      <div className="w-12">
                        <PercentileBar value={item.pct_1y} neutral muted={isStale} />
                      </div>
                      <span className={cn('font-mono text-[11px]', isStale ? 'text-slate-500' : 'text-muted-foreground')}>
                        {pctLabel(item.pct_1y)}
                      </span>
                    </div>
                  </td>
                  <td className="px-2.5 py-1.5 text-right whitespace-nowrap">
                    {isStale ? (
                      <StaleMark
                        shortDate={staleInfo.shortDate}
                        state={staleInfo.state === 'ok' ? 'stale' : staleInfo.state}
                        reason={staleInfo.reason}
                      />
                    ) : (
                      <span className="font-mono text-[11px] text-muted-foreground">
                        {formatShortDate(item.as_of) ?? '—'}
                      </span>
                    )}
                  </td>
                </tr>
                {isExpanded && (
                  <tr className="border-b border-border bg-inset text-[11px] text-muted-foreground">
                    <td colSpan={7} className="px-3 py-1.5">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span>
                          来源：<span className="text-foreground">{item.source}</span> · 频次：
                          {isWeekly ? '周度（不参与日度过期判定）' : '日度'} · 1Y 分位：{pctLabel(item.pct_1y)} · 截至：
                          {item.as_of ?? '—'}
                        </span>
                        {staleInfo.reason && <span className="text-slate-400">{staleInfo.reason}</span>}
                      </div>
                    </td>
                  </tr>
                )}
              </Fragment>
            )
          })}
        </tbody>
      </table>
    </section>
  )
}
