import { useQuery } from '@tanstack/react-query'
import type { Time } from 'lightweight-charts'
import { useId, useMemo } from 'react'
import {
  type BreadthHistoryPoint,
  type BreadthScreen,
  breadthQuery,
  type StructureRatio,
} from '@/api/queries'
import { AmbientSparklineSvg } from '@/components/charts/AmbientSparklineSvg'
import type { BeaconMarker, ShadedZone } from '@/components/charts/chartPrimitives'
import { CHART_COLORS } from '@/components/charts/chartTheme'
import { type SyncedGroupPane, SyncedPaneGroup } from '@/components/charts/SyncedPaneGroup'
import { WarRoomSvgDefs } from '@/components/charts/warRoomSvg'
import {
  MethodologyPopover,
  PageSkeleton,
  Section,
  Segmented,
  StatusBadge,
} from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import {
  CHART_RANGE_OPTIONS,
  CHART_RANGE_STORAGE_KEY,
  type ChartRange,
  filterPointsByRange,
} from '@/lib/chartRange'
import { changeColor, percent } from '@/lib/format'
import { useLocalStorageState } from '@/lib/urlState'
import { cn } from '@/lib/utils'
import { fmtPct, isNum } from '@/pages/market/marketFormat'

type BreadthHistoryPointV7 = BreadthHistoryPoint & {
  spx_close?: number | null
}

type BreadthScreenV7 = Omit<BreadthScreen, 'history'> & {
  history: BreadthHistoryPointV7[]
  top_divergence_dates?: string[] | null
}

type UnifiedRatioRow = StructureRatio & { categoryLabel: string }

const QUICK_RATIO_TICKERS = new Set(['RSP', 'IWM', 'QQQ', 'SOXX', 'SMH', 'XLY', 'XLP', 'XLU', 'HYG', 'IEF', 'TLT', 'SPY', 'GLD', 'CPER', 'XHB', 'XLK'])

function parseRatioPoles(row: StructureRatio): { left: string; right: string; quickSym: string | null } {
  const parts = row.key.split('_').filter(Boolean)
  if (parts.length >= 2) {
    const num = parts[0]!.toUpperCase()
    const den = parts[1]!.toUpperCase()
    return {
      left: `${den} 占优`,
      right: `${num} 占优`,
      quickSym: QUICK_RATIO_TICKERS.has(num) ? num : null,
    }
  }
  return { left: '低位 0%', right: '高位 100%', quickSym: null }
}

function buildExtremeBreadthZones(points: readonly BreadthHistoryPointV7[]): ShadedZone[] {
  const zones: ShadedZone[] = []
  let activeKind: 'overbought' | 'oversold' | null = null
  let startIdx = -1

  const flush = (endIdx: number) => {
    if (!activeKind || startIdx < 0 || endIdx < startIdx) return
    const startPt = points[startIdx]
    const endPt = points[endIdx === startIdx && endIdx + 1 < points.length ? endIdx + 1 : endIdx]
    if (!startPt || !endPt) return
    zones.push({
      key: `bzone-${activeKind}-${startPt.date}`,
      start: startPt.date as Time,
      end: endPt.date as Time,
      fill: activeKind === 'overbought' ? 'rgba(244, 63, 94, 0.16)' : 'rgba(45, 212, 191, 0.16)',
      label: activeKind === 'overbought' ? '过热 >80%' : '极冷 <20%',
      labelColor: activeKind === 'overbought' ? 'rgba(251, 113, 133, 0.92)' : 'rgba(45, 212, 191, 0.94)',
    })
  }

  for (let i = 0; i < points.length; i += 1) {
    const v = points[i]?.above_ema20_pct
    const kind: 'overbought' | 'oversold' | null = isNum(v)
      ? v > 80
        ? 'overbought'
        : v < 20
          ? 'oversold'
          : null
      : null
    if (kind !== activeKind) {
      flush(i - 1)
      activeKind = kind
      startIdx = kind ? i : -1
    }
  }
  flush(points.length - 1)
  return zones
}

export function BreadthPage({ embedded = false }: { embedded?: boolean } = {}) {
  const query = useQuery(breadthQuery)
  const [rawRange, setRange] = useLocalStorageState<ChartRange>(CHART_RANGE_STORAGE_KEY, '6M')
  const range: ChartRange = rawRange === '3M' || rawRange === '6M' || rawRange === '1Y' ? rawRange : '1Y'
  const data = query.data as BreadthScreenV7 | undefined

  const { panes, divergenceCount } = useMemo<{ panes: SyncedGroupPane[]; divergenceCount: number }>(() => {
    if (!data) return { panes: [], divergenceCount: 0 }
    const gated = data.history.filter((p) => p.gate_passed)
    const hasSpx = gated.some((p) => isNum(p.spx_close))
    const mapSeries = (get: (p: BreadthHistoryPointV7) => number | null | undefined) =>
      gated.some((p) => isNum(get(p)))
        ? gated.map((p) => {
            const v = get(p)
            return isNum(v) ? { time: p.date, value: v } : { time: p.date }
          })
        : []

    const rangedDates = new Set(
      filterPointsByRange(
        gated.map((p) => ({ time: p.date })),
        range,
      ).map((p) => p.time),
    )

    const zones = buildExtremeBreadthZones(gated)
    const gatedByDate = new Map(gated.map((p) => [p.date, p]))
    const beacons: BeaconMarker[] = []
    for (const d of data.top_divergence_dates ?? []) {
      if (!rangedDates.has(d)) continue
      const pt = gatedByDate.get(d)
      if (!pt) continue
      const leadVal = hasSpx ? pt.spx_close : pt.above_ema20_pct
      if (!isNum(leadVal)) continue
      beacons.push({
        key: `top-div-${d}`,
        time: d as Time,
        value: leadVal,
        color: CHART_COLORS.warn,
        glowColor: CHART_COLORS.glowWarn,
        label: '顶背离',
        pulse: true,
      })
    }

    const net52 = gated.some((p) => p.net_new_high_52w != null)
      ? gated.map((p) =>
          p.net_new_high_52w != null
            ? {
                time: p.date,
                value: p.net_new_high_52w,
                color: p.net_new_high_52w >= 0 ? 'rgba(52, 211, 153, 0.78)' : 'rgba(251, 113, 133, 0.78)',
              }
            : { time: p.date },
        )
      : []

    const primaryPane: SyncedGroupPane = hasSpx
      ? {
          id: 'breadth-ma',
          title: `SPX 价格 × 广度极端温区共振图（近 ${range}）`,
          subtitle: '前景 SPX 收盘（右轴）· 左轴叠加 EMA20% / MA50% · 背景红区 >80% 过热 / 青区 <20% 极冷 · 琥珀信标 = 顶背离',
          height: 300,
          emptyMessage: '门禁通过历史点不足，暂不绘图',
          testId: 'breadth-ma-chart',
          zones,
          beacons,
          headerRight:
            beacons.length > 0 ? (
              <StatusBadge tone="warn">顶背离信标 {beacons.length} 次</StatusBadge>
            ) : undefined,
          series: [
            {
              id: 'spx',
              label: 'SPX',
              kind: 'line',
              glow: true,
              color: CHART_COLORS.primaryText,
              lineWidth: 2,
              priceScaleId: 'right',
              data: mapSeries((p) => p.spx_close),
              formatValue: (v) => v.toLocaleString('en-US', { maximumFractionDigits: 1 }),
            },
            {
              id: 'ema20',
              label: '20EMA%',
              kind: 'line',
              color: CHART_COLORS.info,
              lineStyle: 'dashed',
              lineWidth: 1,
              priceScaleId: 'left',
              data: mapSeries((p) => p.above_ema20_pct),
              formatValue: (v) => `${v.toFixed(1)}%`,
            },
            {
              id: 'ma50',
              label: '50MA%',
              kind: 'line',
              color: CHART_COLORS.pos,
              lineWidth: 1,
              priceScaleId: 'left',
              data: mapSeries((p) => p.above_ma50_pct),
              formatValue: (v) => `${v.toFixed(1)}%`,
            },
          ],
        }
      : {
          id: 'breadth-ma',
          title: `SPX 价格 × 广度极端温区共振图（近 ${range}）`,
          subtitle: '仅绘制覆盖率 ≥95% 门禁通过的交易日（%）· 背景红区 >80% 过热 / 青区 <20% 极冷',
          height: 292,
          emptyMessage: '门禁通过历史点不足，暂不绘图',
          testId: 'breadth-ma-chart',
          zones,
          beacons,
          priceLines: [
            { price: 80, color: CHART_COLORS.neg, title: '80%', lineStyle: 'dashed' },
            { price: 20, color: CHART_COLORS.pos, title: '20%', lineStyle: 'dashed' },
          ],
          series: [
            {
              id: 'ema20',
              label: '20EMA',
              kind: 'area',
              glow: true,
              color: CHART_COLORS.info,
              topColor: 'rgba(56, 189, 248, 0.18)',
              bottomColor: 'rgba(56, 189, 248, 0.01)',
              lineWidth: 2,
              data: mapSeries((p) => p.above_ema20_pct),
              formatValue: (v) => `${v.toFixed(1)}%`,
            },
            {
              id: 'ma50',
              label: '50MA',
              kind: 'line',
              color: CHART_COLORS.pos,
              lineWidth: 2,
              data: mapSeries((p) => p.above_ma50_pct),
              formatValue: (v) => `${v.toFixed(1)}%`,
            },
            {
              id: 'ma200',
              label: '200MA',
              kind: 'line',
              color: CHART_COLORS.warn,
              lineWidth: 2,
              data: mapSeries((p) => p.above_ma200_pct),
              formatValue: (v) => `${v.toFixed(1)}%`,
            },
          ],
        }

    return {
      divergenceCount: beacons.length,
      panes: [
        primaryPane,
        {
          id: 'breadth-net52',
          title: `SP500 52 周净新高（近 ${range}）`,
          subtitle: '翡翠绿为净新高，玫瑰红为净新低（点时截断，零前瞻）',
          height: 152,
          emptyMessage: '门禁通过历史点不足，暂不绘图',
          testId: 'breadth-net52-chart',
          priceLines: [{ price: 0, color: CHART_COLORS.axisText, title: '0', lineStyle: 'dashed' }],
          series: [
            {
              id: 'net52',
              label: '新高 − 新低',
              kind: 'histogram',
              color: CHART_COLORS.pos,
              data: net52,
              formatValue: (v) => `${v > 0 ? '+' : ''}${Math.round(v)}`,
            },
          ],
        },
      ],
    }
  }, [data, range])

  const unifiedRatios = useMemo<UnifiedRatioRow[]>(
    () =>
      data
        ? [
            ...data.divergence_ratios.map((r) => ({ ...r, categoryLabel: '背离' })),
            ...data.offense_defense.map((r) => ({ ...r, categoryLabel: '攻防' })),
          ]
        : [],
    [data],
  )

  if (query.isPending) return <PageSkeleton />
  if (query.isError) {
    return (
      <section aria-label="广度读取异常" className="rounded-lg border border-dashed border-border bg-surface p-4 text-table text-neg">
        {query.error.message}
      </section>
    )
  }
  if (!data) return null

  const cov = data.internal.coverage
  const Heading = embedded ? 'h2' : 'h1'

  const content = (
    <div className={cn('flex flex-col gap-4', !embedded && 'mx-auto max-w-[1440px] p-4')}>
      <section aria-label="广度顶部" className="tb-glass flex flex-wrap items-center justify-between gap-2 rounded-xl px-4 py-2.5 text-xs">
        <div className="flex flex-wrap items-center gap-2.5">
          <Heading className="text-heading font-semibold tracking-tight text-primary">市场广度与结构</Heading>
          <StatusBadge tone={cov.gate_passed ? 'pos' : 'neg'}>
            {cov.gate_passed ? '门禁通过' : '门禁阻断'} · {cov.aligned}/{cov.total}（{cov.coverage_pct.toFixed(1)}%）
            {cov.gate_passed && data.internal.as_of && data.internal.as_of !== data.as_of ? ` · 内部截至 ${data.internal.as_of}` : ''}
          </StatusBadge>
          {divergenceCount > 0 && (
            <StatusBadge tone="warn">近 {range} 顶背离 {divergenceCount} 次</StatusBadge>
          )}
          <span role="region" aria-label="幸存者偏差提示" title={data.survivor_bias_warning} className="text-secondary">
            静态成分·存在幸存者偏差
          </span>
          <MethodologyPopover
            label="口径"
            title="市场广度、极端温区与顶背离口径"
            align="start"
            items={[
              {
                label: '覆盖率硬门禁',
                detail: `规则 ${data.breadth_version} · 截至 ${data.as_of ?? '—'} · SP500 成分覆盖率强制 ≥${cov.gate_pct.toFixed(0)}% 门禁，覆盖不足时阻断内部广度出数。`,
              },
              {
                label: '极端温区与顶背离信标',
                detail: '红区标示 EMA20% > 80% 短期过热，青区标示 < 20% 短期极冷；顶背离信标标示 SPX 创 63 日新高而 MA50% 较 63 日高点回落 ≥5pp 的日期。',
              },
              {
                label: '幸存者偏差披露',
                detail: data.survivor_bias_warning,
              },
            ]}
          />
        </div>
        <div className="flex items-center gap-2">
          <span className="text-secondary">区间</span>
          <Segmented ariaLabel="广度图表区间" value={range} options={CHART_RANGE_OPTIONS} onChange={setRange} size="xs" />
        </div>
      </section>

      {!cov.gate_passed && (
        <section aria-label="覆盖率门禁阻断" className="rounded-lg border border-rose-500/30 bg-rose-500/12 px-4 py-2.5 text-table text-neg">
          <span className="font-semibold">SP500 内部广度已阻断出数：</span>
          <span>{cov.gate_reason ?? `成分覆盖率低于 ${cov.gate_pct.toFixed(0)}% 门禁`}</span>
        </section>
      )}

      <div className="grid items-start gap-4 lg:grid-cols-12">
        <section aria-label="内部广度走势" className="tb-glass rounded-xl p-3.5 lg:col-span-8">
          <SyncedPaneGroup panes={panes} range={range} />
        </section>

        <div className="flex flex-col gap-4 lg:col-span-4">
          <ConcentricBreadthGaugePanel data={data} />
        </div>
      </div>

      <Section
        ariaLabel="市场结构比值"
        title="攻防与背离 1Y 分位拔河图"
        subtitle="以 50% 中位为拔河中轴，直观对比各比值 1 年所处分位与 50 日均线方向"
        glass
      >
        {unifiedRatios.length === 0 ? (
          <p className="py-4 text-center text-xs text-muted">暂无市场结构比值数据</p>
        ) : (
          <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3">
            {unifiedRatios.map((r) => (
              <RatioTugOfWarCard key={r.key} row={r} />
            ))}
          </div>
        )}
      </Section>
    </div>
  )

  return embedded ? content : <main className="tb-warroom-bg min-h-0 flex-1 overflow-y-auto bg-canvas">{content}</main>
}

function ConcentricBreadthGaugePanel({ data }: { data: BreadthScreenV7 }) {
  const uid = useId().replace(/:/g, '')
  const it = data.internal
  const gated = it.coverage.gate_passed

  const rings = [
    {
      key: 'ema20',
      label: '站上 20 日均线（EMA20）',
      short: '20EMA',
      value: gated ? it.above_ema20_pct : null,
      eligible: it.eligible_ema20,
      radius: 74,
      color: CHART_COLORS.info,
      glowFilter: `url(#${uid}-glow-cyan)`,
    },
    {
      key: 'ma50',
      label: '站上 50 日均线（MA50）',
      short: '50MA',
      value: gated ? it.above_ma50_pct : null,
      eligible: it.eligible_ma50,
      radius: 56,
      color: CHART_COLORS.pos,
      glowFilter: undefined,
    },
    {
      key: 'ma200',
      label: '站上 200 日均线（MA200）',
      short: '200MA',
      value: gated ? it.above_ma200_pct : null,
      eligible: it.eligible_ma200,
      radius: 38,
      color: CHART_COLORS.warn,
      glowFilter: undefined,
    },
  ] as const

  const net = gated ? it.net_new_high_52w : null
  const centerValue = gated && isNum(it.above_ma50_pct) ? `${it.above_ma50_pct.toFixed(0)}%` : '—'

  return (
    <Section
      ariaLabel="SP500 内部广度"
      title="SP500 三环广度仪表盘"
      subtitle={it.as_of && it.as_of !== data.as_of ? `截至 ${it.as_of}（等待最新成分日线）` : '20EMA 外环 · 50MA 中环 · 200MA 内环'}
      glass
    >
      <div className="flex flex-col items-center gap-4">
        <div className="flex items-center justify-center">
          <svg
            role="img"
            aria-label="SP500 均线三环同心仪表盘"
            width={184}
            height={184}
            viewBox="0 0 184 184"
            className="select-none"
          >
            <WarRoomSvgDefs prefix={uid} />
            <g transform="rotate(-90 92 92)">
              {rings.map((ring) => {
                const c = 2 * Math.PI * ring.radius
                const pct = isNum(ring.value) ? Math.max(0, Math.min(100, ring.value)) : 0
                const dash = (pct / 100) * c
                return (
                  <g key={ring.key} data-ring={ring.key}>
                    <circle
                      cx={92}
                      cy={92}
                      r={ring.radius}
                      fill="none"
                      stroke="#1F2630"
                      strokeWidth="10"
                    />
                    {isNum(ring.value) && (
                      <circle
                        cx={92}
                        cy={92}
                        r={ring.radius}
                        fill="none"
                        stroke={ring.color}
                        strokeWidth="10"
                        strokeLinecap="round"
                        strokeDasharray={`${dash.toFixed(2)} ${c.toFixed(2)}`}
                        filter={ring.glowFilter}
                      />
                    )}
                  </g>
                )
              })}
            </g>
            <text
              x={92}
              y={88}
              textAnchor="middle"
              fontSize="20"
              fontWeight="700"
              fill={CHART_COLORS.primaryText}
              className="font-mono tabular-nums"
            >
              {centerValue}
            </text>
            <text x={92} y={108} textAnchor="middle" fontSize="12" fill={CHART_COLORS.axisText}>
              {gated ? '50MA 中枢' : '门禁阻断'}
            </text>
          </svg>
        </div>

        <div className="w-full divide-y divide-border rounded-lg border border-border bg-canvas/80 px-3">
          {rings.map((ring) => {
            const zoneTag = isNum(ring.value)
              ? ring.value > 80
                ? { text: '过热', tone: 'neg' as const }
                : ring.value < 20
                  ? { text: '极冷', tone: 'pos' as const }
                  : null
              : null
            return (
              <article
                key={ring.key}
                aria-label={ring.label}
                className="flex items-center justify-between gap-2 py-2.5 text-table tabular-nums"
              >
                <div className="flex items-center gap-2">
                  <span className="h-2.5 w-2.5 shrink-0 rounded-full" style={{ backgroundColor: ring.color }} aria-hidden="true" />
                  <span className="font-medium text-primary">{ring.short}</span>
                  {zoneTag && <StatusBadge tone={zoneTag.tone}>{zoneTag.text}</StatusBadge>}
                </div>
                <div className="flex items-baseline gap-2.5 font-mono">
                  <span className="font-semibold text-primary">{fmtPct(ring.value)}</span>
                  <span className="text-xs text-muted">
                    {ring.eligible}/{it.coverage.total}
                  </span>
                </div>
              </article>
            )
          })}

          <article aria-label="52 周净新高" className="flex items-center justify-between gap-2 py-2.5 text-table tabular-nums">
            <span className="font-medium text-primary">52 周新高 − 新低</span>
            <div className="flex items-center gap-2.5">
              <span className="text-xs text-secondary">
                新高 <span className="font-mono font-medium text-pos">{gated ? (it.new_high_52w ?? '—') : '—'}</span> · 新低{' '}
                <span className="font-mono font-medium text-neg">{gated ? (it.new_low_52w ?? '—') : '—'}</span>
              </span>
              <span className={cn('min-w-[40px] text-right font-mono font-semibold', changeColor(net))}>
                {net == null ? '—' : `${net > 0 ? '+' : ''}${net}`}
              </span>
            </div>
          </article>
        </div>
      </div>
    </Section>
  )
}

function RatioTugOfWarCard({ row }: { row: UnifiedRatioRow }) {
  const { openQuickFact } = useQuickFact()
  const poles = parseRatioPoles(row)
  const pct = isNum(row.pct_1y) ? Math.max(0, Math.min(100, row.pct_1y)) : null
  const isRightSide = pct != null && pct >= 50
  const spanPct = pct != null ? Math.abs(pct - 50) : 0

  return (
    <article
      aria-label={row.label}
      data-ratio-key={row.key}
      className="flex flex-col justify-between gap-3 rounded-xl border border-border bg-canvas/85 p-3.5 text-xs tabular-nums transition-colors hover:border-border-strong"
    >
      <div className="flex items-start justify-between gap-2">
        <div className="flex min-w-0 flex-wrap items-center gap-1.5">
          <StatusBadge tone={row.categoryLabel === '攻防' ? 'info' : 'neutral'}>{row.categoryLabel}</StatusBadge>
          {poles.quickSym ? (
            <button
              type="button"
              onClick={() => openQuickFact(poles.quickSym!)}
              title={`打开 ${poles.quickSym} 标的速览`}
              className="truncate text-left text-table font-medium text-primary hover:text-info hover:underline"
            >
              {row.label}
            </button>
          ) : (
            <span className="truncate text-table font-medium text-primary">{row.label}</span>
          )}
        </div>
        {row.above_ma50 != null && (
          <StatusBadge tone={row.above_ma50 ? 'pos' : 'neg'} className="shrink-0">
            {row.above_ma50 ? '在 50 日线上' : '在 50 日线下'}
          </StatusBadge>
        )}
      </div>

      <div className="flex items-center justify-between gap-3">
        <div className="flex flex-col gap-0.5 font-mono">
          <span className="text-heading font-semibold text-primary">
            {row.value == null ? '—' : row.value.toFixed(Math.abs(row.value) < 10 ? 4 : 2)}
          </span>
          <div className="flex items-center gap-2 text-xs">
            <span className={changeColor(row.change_1w)}>1W {percent(row.change_1w)}</span>
            <span className="text-border-strong">·</span>
            <span className={changeColor(row.change_1m)}>1M {percent(row.change_1m)}</span>
          </div>
        </div>

        {row.sparkline && row.sparkline.length >= 2 ? (
          <div className="shrink-0" data-testid={`ratio-sparkline-${row.key}`}>
            <AmbientSparklineSvg
              values={row.sparkline}
              color={row.above_ma50 === false ? CHART_COLORS.neg : row.above_ma50 === true ? CHART_COLORS.pos : CHART_COLORS.info}
              width={96}
              height={30}
              showEndDot
              interactive={false}
              ariaLabel={`${row.label} 近期走势`}
            />
          </div>
        ) : (
          <span className="text-muted">—</span>
        )}
      </div>

      <div aria-label={`${row.label} 1Y分位拔河条`} className="flex flex-col gap-1.5 border-t border-border pt-2.5">
        <div className="flex items-center justify-between text-xs">
          <span className="text-muted">{poles.left}</span>
          <span className="font-mono font-semibold text-primary">
            1Y 分位 {pct == null ? '—' : `${pct.toFixed(0)}%`}
          </span>
          <span className="text-muted">{poles.right}</span>
        </div>
        <div className="relative h-2.5 w-full overflow-hidden rounded-full bg-surface">
          <span aria-hidden="true" className="absolute inset-y-0 left-1/2 w-px bg-border-strong" />
          {pct != null && (
            <>
              <div
                aria-hidden="true"
                className={cn('absolute inset-y-0 rounded-full', isRightSide ? 'bg-emerald-400/80' : 'bg-rose-400/80')}
                style={
                  isRightSide
                    ? { left: '50%', width: `${Math.max(2, spanPct)}%` }
                    : { left: `${50 - Math.max(2, spanPct)}%`, width: `${Math.max(2, spanPct)}%` }
                }
              />
              <span
                aria-hidden="true"
                className="absolute top-1/2 h-3 w-3 -translate-x-1/2 -translate-y-1/2 rounded-full border border-canvas bg-primary shadow"
                style={{ left: `${pct}%` }}
              />
            </>
          )}
        </div>
      </div>
    </article>
  )
}
