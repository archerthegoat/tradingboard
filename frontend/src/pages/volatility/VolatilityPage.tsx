import { useQuery } from '@tanstack/react-query'
import { ArrowRight } from 'lucide-react'
import { useMemo, useState } from 'react'
import { Link } from 'react-router'
import {
  type IvPoint,
  type VolatilityScreen,
  volatilityQuery,
  type VolatilityScreenV17,
  type VrpPointModel,
} from '@/api/queries'
import { useReportAiContext } from '@/components/AiWorkspaceContext'
import type { ShadedZone } from '@/components/charts/chartPrimitives'
import { CHART_COLORS } from '@/components/charts/chartTheme'
import { type ChartSeriesConfig, LightweightChartWrapper } from '@/components/charts/LightweightChartWrapper'
import { ModuleCard } from '@/components/ModuleCard'
import {
  DataTable,
  type DataTableColumn,
  Disclosure,
  MethodologyPopover,
  PageSkeleton,
  Segmented,
  type SegmentedOption,
  StatusBadge,
  type StatusBadgeTone,
} from '@/components/Primitives'
import { CHART_RANGE_OPTIONS, CHART_RANGE_STORAGE_KEY, type ChartRange, filterPointsByRange } from '@/lib/chartRange'
import { useLocalStorageState } from '@/lib/urlState'
import { cn } from '@/lib/utils'
import { fmtFixed, isNum } from '@/pages/market/marketFormat'
import { TermCurveSvg } from '@/pages/market/marketUi'
import { OptionsStructureCard } from './OptionsStructureCard'

type VolStageTab = 'vrp' | 'term'

const VOL_STAGE_OPTIONS: readonly SegmentedOption<VolStageTab>[] = [
  { value: 'vrp', label: 'VIX vs RV20 (VRP)' },
  { value: 'term', label: 'VIX 期限结构' },
]

const REGIME_STYLE: Record<VolatilityScreen['iv_curve']['regime'], { label: string; tone: StatusBadgeTone; stroke: string }> = {
  contango: { label: '正向（Contango）', tone: 'pos', stroke: CHART_COLORS.pos },
  flat: { label: '趋平（Flat）', tone: 'warn', stroke: CHART_COLORS.warn },
  backwardation: { label: '倒挂（Backwardation）', tone: 'neg', stroke: CHART_COLORS.neg },
  unknown: { label: '数据不足', tone: 'neutral', stroke: CHART_COLORS.benchB },
}
const TERM_NODES = ['VIX9D', 'VIX', 'VIX3M', 'VIX6M'] as const
const pct0 = (v: number | null | undefined) => (isNum(v) ? `${v.toFixed(0)}%` : '—')

const IV_NODE_COLS: readonly DataTableColumn<IvPoint>[] = [
  { id: 'key', header: '节点', render: (p) => <><span className="font-mono font-medium text-primary">{p.key}</span><span className="ml-2 text-xs text-secondary">{p.label}</span></> },
  { id: 'val', header: '最新', numeric: true, render: (p) => <span className="font-semibold text-primary">{fmtFixed(p.value, 2)}</span> },
  { id: 'd1', header: '1日', numeric: true, render: (p) => <span className="text-secondary">{fmtFixed(p.change_1d, 2, true)}</span> },
  { id: 'w1', header: '1周', numeric: true, render: (p) => <span className="text-secondary">{fmtFixed(p.change_1w, 2, true)}</span> },
  { id: 'm1', header: '1月', numeric: true, render: (p) => <span className="text-secondary">{fmtFixed(p.change_1m, 2, true)}</span> },
  { id: 'p1y', header: '1Y 分位', numeric: true, render: (p) => <span className="text-secondary">{pct0(p.pct_1y)}</span> },
  { id: 'p5y', header: '5Y 分位', numeric: true, render: (p) => <span className="text-secondary">{pct0(p.pct_5y)}</span> },
  { id: 'obs', header: '历史样本', numeric: true, render: (p) => <span className="text-muted">{p.obs_count.toLocaleString('en-US')}</span> },
  { id: 'asof', header: '截至', numeric: true, render: (p) => <span className="text-muted">{p.as_of ?? '—'}</span> },
]

function buildVrpZones(points: readonly (VrpPointModel & { time: string })[]): ShadedZone[] {
  const zones: ShadedZone[] = []
  let activeKind: 'inverted' | 'elevated' | null = null
  let startIdx = -1

  const flush = (endIdx: number) => {
    if (!activeKind || startIdx < 0 || endIdx < startIdx) return
    const startPt = points[startIdx]
    const endPt = points[endIdx === startIdx && endIdx + 1 < points.length ? endIdx + 1 : endIdx]
    if (!startPt || !endPt) return
    zones.push({
      key: `vrp-${activeKind}-${startPt.time}`,
      start: startPt.time,
      end: endPt.time,
      fill: activeKind === 'inverted' ? 'rgba(190, 18, 60, 0.085)' : 'rgba(180, 83, 9, 0.065)',
      label: activeKind === 'inverted' ? '历史波 > 隐含波（负 VRP）' : '恐慌溢价高位',
      labelColor: activeKind === 'inverted' ? 'rgba(190, 18, 60, 0.88)' : 'rgba(180, 83, 9, 0.88)',
    })
  }

  for (let i = 0; i < points.length; i += 1) {
    const vrp = points[i]?.vrp
    const kind: 'inverted' | 'elevated' | null = isNum(vrp) ? (vrp < 0 ? 'inverted' : vrp >= 8 ? 'elevated' : null) : null
    if (kind !== activeKind) {
      flush(i - 1)
      activeKind = kind
      startIdx = kind ? i : -1
    }
  }
  flush(points.length - 1)
  return zones
}

/**
 * `/market?tab=volatility` — `波动与期权` (v18):
 * - Card 1: `VIX vs RV20 (VRP)` + `VIX 期限结构`
 * - Card 2: `Volume PCR & OPEX` (`OptionsStructureCard`)
 * - Detail Drawer (1 `<Disclosure>`): `CBOE IV 节点明细`
 * - Duplicate `<SpxPathConeCard />` removed (single canonical surface on `/radar`) with link back to `/radar`.
 */
export function VolatilityPage({ embedded = false }: { embedded?: boolean } = {}) {
  const query = useQuery(volatilityQuery)
  const [rawRange, setRange] = useLocalStorageState<ChartRange>(CHART_RANGE_STORAGE_KEY, '6M')
  const range: ChartRange = rawRange === '3M' || rawRange === '6M' || rawRange === '1Y' ? rawRange : '6M'
  const [stageTab, setStageTab] = useState<VolStageTab>('vrp')

  useReportAiContext({
    page: 'market',
    subTab: `volatility:${stageTab}`,
    timeRange: range,
  })

  const data = query.data as VolatilityScreenV17 | undefined

  const { heroSeries, heroZones, hasVrpSeries, latestVrp, vrpAvg } = useMemo(() => {
    if (!data) {
      return {
        heroSeries: [] as ChartSeriesConfig[],
        heroZones: [] as ShadedZone[],
        hasVrpSeries: false,
        latestVrp: null as number | null,
        vrpAvg: null as number | null,
      }
    }
    const rawVrp = (data.vrp_series ?? [])
      .filter((p) => Boolean(p.date) && (isNum(p.vix) || isNum(p.rv20) || isNum(p.vrp)))
      .map((p) => ({ ...p, time: p.date }))

    if (rawVrp.length > 0) {
      const sliced = filterPointsByRange(rawVrp, range)
      const vrpValues = sliced.map((p) => p.vrp).filter(isNum)
      const latest = vrpValues.length > 0 ? vrpValues[vrpValues.length - 1]! : null
      const avg = vrpValues.length > 0 ? vrpValues.reduce((s, v) => s + v, 0) / vrpValues.length : null

      const series: ChartSeriesConfig[] = [
        {
          id: 'vix',
          label: 'VIX (30日隐含)',
          kind: 'line',
          color: CHART_COLORS.warn,
          glow: true,
          lineWidth: 2,
          priceScaleId: 'right',
          data: sliced.map((p) => (isNum(p.vix) ? { time: p.time, value: p.vix } : { time: p.time })),
          formatValue: (v) => v.toFixed(2),
        },
        {
          id: 'rv20',
          label: 'RV20 (20日已实现)',
          kind: 'line',
          color: CHART_COLORS.info,
          lineWidth: 2,
          priceScaleId: 'right',
          data: sliced.map((p) => (isNum(p.rv20) ? { time: p.time, value: p.rv20 } : { time: p.time })),
          formatValue: (v) => v.toFixed(2),
        },
        {
          id: 'vrp',
          label: 'VRP 溢价 (VIX−RV20)',
          kind: 'histogram',
          color: CHART_COLORS.pos,
          priceScaleId: 'vrp',
          data: sliced.map((p) =>
            isNum(p.vrp)
              ? {
                  time: p.time,
                  value: p.vrp,
                  color: p.vrp >= 0 ? 'rgba(4, 120, 87, 0.44)' : 'rgba(190, 18, 60, 0.50)',
                }
              : { time: p.time },
          ),
          formatValue: (v) => `${v > 0 ? '+' : ''}${v.toFixed(2)}pt`,
        },
      ]
      return { heroSeries: series, heroZones: buildVrpZones(sliced), hasVrpSeries: true, latestVrp: latest, vrpAvg: avg }
    }

    const byHist = Object.fromEntries(data.iv_curve.history.map((s) => [s.key, s]))
    const vixPts = filterPointsByRange(
      (byHist.VIX?.points ?? []).map((p) => ({ time: p.date, value: p.value })),
      range,
    )
    const vix3mPts = filterPointsByRange(
      (byHist.VIX3M?.points ?? []).map((p) => ({ time: p.date, value: p.value })),
      range,
    )
    const fallbackSeries: ChartSeriesConfig[] = [
      ...(vixPts.length > 0
        ? [{ id: 'vix', label: 'VIX (30日隐含)', kind: 'line' as const, color: CHART_COLORS.warn, glow: true, lineWidth: 2 as const, data: vixPts, formatValue: (v: number) => v.toFixed(2) }]
        : []),
      ...(vix3mPts.length > 0
        ? [{ id: 'vix3m', label: 'VIX3M (3个月)', kind: 'line' as const, color: CHART_COLORS.info, lineStyle: 'dashed' as const, lineWidth: 1 as const, data: vix3mPts, formatValue: (v: number) => v.toFixed(2) }]
        : []),
    ]
    return { heroSeries: fallbackSeries, heroZones: [] as ShadedZone[], hasVrpSeries: false, latestVrp: null as number | null, vrpAvg: null as number | null }
  }, [data, range])

  if (query.isPending) return <PageSkeleton />
  if (query.isError) return <p className="p-6 text-body text-neg">{query.error.message}</p>
  if (!data) return null

  const style = REGIME_STYLE[data.iv_curve.regime]
  const Heading = embedded ? 'h2' : 'h1'
  const byKey = Object.fromEntries(data.iv_curve.points.map((p) => [p.key, p]))
  const todayVals = TERM_NODES.map((k) => byKey[k]?.value ?? null)
  const w1Vals = TERM_NODES.map((k) => (byKey[k]?.value != null && byKey[k]?.change_1w != null ? byKey[k]!.value! - byKey[k]!.change_1w! : null))
  const m1Vals = TERM_NODES.map((k) => (byKey[k]?.value != null && byKey[k]?.change_1m != null ? byKey[k]!.value! - byKey[k]!.change_1m! : null))
  const hasW1 = w1Vals.filter(isNum).length >= 2
  const hasM1 = m1Vals.filter(isNum).length >= 2

  const impliedDailyMove = isNum(data.implied_daily_move_pct)
    ? data.implied_daily_move_pct
    : isNum(byKey.VIX?.value)
      ? Math.round((byKey.VIX.value / 16) * 100) / 100
      : null

  const content = (
    <div className={cn('flex flex-col gap-4', !embedded && 'mx-auto max-w-[1320px] px-5 pt-5 pb-6 sm:px-8')}>
      <section aria-label="波动顶部" className="tb-plate flex flex-wrap items-center justify-between gap-2.5 px-5 py-3 text-xs">
        <div className="flex flex-wrap items-center gap-2.5">
          <Heading className="tb-hero-metallic text-heading font-semibold tracking-tight">波动与期权</Heading>
          <StatusBadge tone={style.tone}>{style.label}</StatusBadge>
          {impliedDailyMove != null && (
            <StatusBadge tone="info">
              日均隐含振幅 ±{impliedDailyMove.toFixed(2)}%
            </StatusBadge>
          )}
          {latestVrp != null && (
            <StatusBadge
              tone={latestVrp < 0 ? 'neg' : latestVrp >= 8 ? 'warn' : 'pos'}
              title="VIX 30日隐含 < RV20 20日已实现 · 历史高波拖尾，非期限倒挂"
            >
              VRP {latestVrp > 0 ? '+' : ''}{latestVrp.toFixed(1)}pt
            </StatusBadge>
          )}
          {latestVrp != null && latestVrp < 0 && (
            <span className="text-xs text-neg/90">
              VIX 30日隐含 &lt; RV20 20日已实现 · 历史高波拖尾，非期限倒挂
            </span>
          )}
          <span className="text-secondary">{data.iv_curve.regime_note}</span>
          <MethodologyPopover
            label="口径"
            title="VRP 恐慌溢价与期限结构口径"
            items={[
              { label: 'SPX 路径推演锥', detail: '已收敛至「今日决策」(/radar) 单一展示，避免跨页重复。' },
              { label: 'VRP 恐慌溢价', detail: 'VRP = VIX（30日隐含波动）− RV20（20日年化已实现波动）。负 VRP 表示 VIX 30日隐含 < RV20 20日已实现（历史高波拖尾），非期限倒挂。' },
              { label: '日均隐含振幅 (±VIX/16%)', detail: '按 √256 = 16 估算标普 500 单日 1σ 隐含波动幅度。' },
            ]}
          />
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Link
            to="/radar"
            data-testid="volatility-spx-cone-radar-link"
            className="inline-flex items-center gap-1 rounded-full border border-info/30 bg-info/[0.08] px-3 py-1 font-medium text-info transition-colors hover:bg-info/[0.15]"
          >
            <span>前往今日决策查看 SPX 5D 路径推演</span>
            <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
          </Link>
          <span className="text-secondary">区间</span>
          <Segmented ariaLabel="波动图表区间" value={range} options={CHART_RANGE_OPTIONS} onChange={setRange} size="xs" />
        </div>
      </section>

      {/* VIX vs RV20 (VRP) / VIX Term Structure + Volume PCR & OPEX */}
      <div className="grid grid-cols-1 items-start gap-4 lg:grid-cols-12">
        <div data-testid="vol-chart-stage" className="lg:col-span-8">
          <ModuleCard
            moduleId={`volatility:${stageTab}`}
            kind="volatility_chart"
            title={stageTab === 'term' ? 'CBOE VIX 期限结构（VIX9D → VIX6M）' : 'VIX vs RV20 (VRP 恐慌溢价)'}
            subtitle={`截至 ${data.as_of ?? '—'} · 区间 ${range}`}
            asOf={data.as_of ?? null}
            route="/market?tab=volatility"
            testId="volatility-stage-card"
            getContext={() => ({
              view: stageTab,
              range,
              vix: byKey.VIX?.value ?? null,
              vrp: latestVrp,
              regime: data.iv_curve.regime,
            })}
            actions={
              <Segmented
                ariaLabel="波动主图视角切换"
                value={stageTab}
                options={VOL_STAGE_OPTIONS}
                onChange={setStageTab}
                size="xs"
              />
            }
          >
            <div className="tb-porcelain flex flex-col gap-3 p-3.5">
              {stageTab === 'vrp' ? (
                <LightweightChartWrapper
                  frameless
                  series={heroSeries}
                  height={320}
                  zones={heroZones}
                  scaleMargins={hasVrpSeries ? { top: 0.08, bottom: 0.30 } : undefined}
                  priceScaleMargins={hasVrpSeries ? { vrp: { top: 0.74, bottom: 0 } } : undefined}
                  paneTitle="VIX vs 20 日已实现波动率 (VRP 恐慌溢价)"
                  headerRight={
                    <div className="flex flex-wrap items-center gap-2 text-xs tabular-nums">
                      {vrpAvg != null && (
                        <span className="font-mono text-secondary">
                          {range} 均值 {vrpAvg > 0 ? '+' : ''}{vrpAvg.toFixed(1)}pt
                        </span>
                      )}
                      {!hasVrpSeries && heroSeries.length > 0 && (
                        <span className="text-muted">当前回退展示 CBOE VIX 历史</span>
                      )}
                    </div>
                  }
                  emptyMessage="暂无 VRP / CBOE 历史序列"
                  testId="vrp-hero-chart"
                />
              ) : (
                <div id="iv" className="flex flex-col gap-3">
                  <div className="flex flex-wrap items-center justify-end gap-3 text-xs text-secondary">
                    <span className="inline-flex items-center gap-1.5">
                      <span aria-hidden="true" className="h-2 w-2 rounded-full" style={{ backgroundColor: style.stroke }} />
                      <span>今日</span>
                    </span>
                    {hasW1 && (
                      <span className="inline-flex items-center gap-1.5">
                        <span aria-hidden="true" className="h-2 w-2 rounded-full bg-slate-500" />
                        <span>1周前</span>
                      </span>
                    )}
                    {hasM1 && (
                      <span className="inline-flex items-center gap-1.5">
                        <span aria-hidden="true" className="h-2 w-2 rounded-full bg-slate-400" />
                        <span>1月前</span>
                      </span>
                    )}
                  </div>

                  {todayVals.filter(isNum).length >= 2 ? (
                    <TermCurveSvg
                      xLabels={TERM_NODES}
                      height={244}
                      ariaLabel="CBOE IV 期限结构图"
                      curves={[
                        ...(hasM1 ? [{ id: '1m', label: '1月前', values: m1Vals, color: '#94A3B8', dashed: '2 3' }] : []),
                        ...(hasW1 ? [{ id: '1w', label: '1周前', values: w1Vals, color: '#64748B', dashed: '5 3' }] : []),
                        { id: 'today', label: '今日', values: todayVals, color: style.stroke, primary: true },
                      ]}
                    />
                  ) : (
                    <p className="flex h-56 items-center justify-center text-xs text-muted">CBOE 期限节点数据不足</p>
                  )}

                  <div className="grid grid-cols-1 gap-3 border-t border-border pt-3 sm:grid-cols-2">
                    <div aria-label="期限比值判定" role="region" className="flex flex-col gap-2 text-xs tabular-nums">
                      {data.iv_curve.ratios.map((r) => (
                        <article
                          key={r.key}
                          aria-label={r.label}
                          className={cn(
                            'flex items-center justify-between gap-2 rounded-lg border border-border bg-elevated px-3 py-2',
                            r.inverted && 'tb-glow-stress',
                          )}
                        >
                          <div className="flex items-center gap-2">
                            <span className="font-medium text-secondary">{r.label}</span>
                            <span className="font-mono text-table font-semibold text-primary">{fmtFixed(r.ratio, 4)}</span>
                          </div>
                          <div className="flex items-center gap-2">
                            <span className="font-mono text-muted">1Y {pct0(r.pct_1y)}</span>
                            <StatusBadge tone={r.inverted == null ? 'neutral' : r.inverted ? 'neg' : 'pos'}>
                              {r.inverted == null ? '数据不足' : r.inverted ? '倒挂 (>1)' : '正向 (≤1)'}
                            </StatusBadge>
                          </div>
                        </article>
                      ))}
                    </div>

                    <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                      {([['VXN · 纳指100', byKey.VXN], ['SKEW · 尾部左偏', byKey.SKEW]] as const).map(([title, pt]) => (
                        <article key={title} aria-label={pt?.key ?? title} className="flex items-center justify-between gap-2 rounded-lg border border-border bg-elevated px-3 py-2.5 text-xs tabular-nums">
                          <div>
                            <div className="text-secondary">{title}</div>
                            <div className="mt-0.5 flex items-baseline gap-2">
                              <span className="font-mono text-heading font-semibold text-primary">{fmtFixed(pt?.value, 2)}</span>
                              <span className="font-mono text-muted">1日 {fmtFixed(pt?.change_1d, 2, true)}</span>
                            </div>
                          </div>
                          <div className="text-right font-mono text-secondary">
                            <div>1Y {pct0(pt?.pct_1y)}</div>
                            <div className="text-muted">5Y {pct0(pt?.pct_5y)}</div>
                          </div>
                        </article>
                      ))}
                    </div>
                  </div>
                </div>
              )}
            </div>
          </ModuleCard>
        </div>

        <aside className="lg:col-span-4">
          <OptionsStructureCard optionsStructure={data.options_structure} compact />
        </aside>
      </div>

      <Disclosure
        ariaLabel="CBOE IV 节点明细"
        label="CBOE IV 节点明细"
        summary={data.iv_curve.points.map((p) => `${p.key} ${p.value == null ? '—' : p.value.toFixed(1)}`).join(' · ') || '无节点数据'}
        badge={<span className="font-mono text-xs text-muted tabular-nums">{data.iv_curve.points.length} 节点</span>}
      >
        <div className="tb-porcelain m-3 overflow-hidden">
          <DataTable columns={IV_NODE_COLS} rows={data.iv_curve.points} getRowKey={(p) => p.key} stickyHeader={false} />
        </div>
      </Disclosure>
    </div>
  )

  return embedded ? content : <main className="min-h-0 flex-1 overflow-y-auto overscroll-y-contain pb-24">{content}</main>
}
