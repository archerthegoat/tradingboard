import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import { useLocation } from 'react-router'
import {
  type MacroChartsRange,
  macroChartsQuery,
  type MarketScreen,
  marketQuery,
} from '@/api/queries'
import { useReportAiContext } from '@/components/AiWorkspaceContext'
import type { HorizontalThreshold, ShadedZone } from '@/components/charts/chartPrimitives'
import { CHART_COLORS } from '@/components/charts/chartTheme'
import {
  type ChartSeriesConfig,
  LightweightChartWrapper,
} from '@/components/charts/LightweightChartWrapper'
import { ModuleCard } from '@/components/ModuleCard'
import {
  MethodologyPopover,
  PageSkeleton,
  Segmented,
  type SegmentedOption,
} from '@/components/Primitives'
import { filterPointsByRange } from '@/lib/chartRange'
import { cn } from '@/lib/utils'
import {
  fmtSignedBn,
  isNum,
  zipPoints,
} from './marketFormat'
import { TermCurveSvg } from './marketUi'

type MacroStageTab = 'spx' | 'rates' | 'credit' | 'fed'

const STAGE_OPTIONS: readonly SegmentedOption<MacroStageTab>[] = [
  { value: 'spx', label: 'SPX 体制' },
  { value: 'rates', label: '收益率曲线' },
  { value: 'credit', label: '信用利差' },
  { value: 'fed', label: '联储资产负债表' },
]

const RANGE_OPTIONS: readonly SegmentedOption<MacroChartsRange>[] = (['3M', '6M', '1Y', '3Y', '5Y', 'MAX'] as const).map(
  (v) => ({ value: v, label: v }),
)
const YIELD_OPTIONS: readonly SegmentedOption<'spread' | 'shape'>[] = [
  { value: 'spread', label: '2s10s / 3m10s 利差' },
  { value: 'shape', label: '曲线形态 3M–30Y' },
]
const FED_MODE_OPTIONS: readonly SegmentedOption<'levels' | 'delta13w'>[] = [
  { value: 'levels', label: '分项存量 ($T)' },
  { value: 'delta13w', label: '13周边际变动 ($B)' },
]

function latestNum(values: readonly (number | null | undefined)[]): number | null {
  for (let i = values.length - 1; i >= 0; i -= 1) {
    if (isNum(values[i])) return values[i]!
  }
  return null
}

/**
 * Full-width single-canvas macro chart card (v17 /max):
 * - Removes duplicate right-hand 4-card selector rail
 * - Removes unvalidated Fed-pivot 3-trigger, RMP-vs-QE, Oil+UST flip, USD/JPY 160 strip
 * - Translates raw FRED series IDs into plain Chinese labels
 * - Wrapped in `<ModuleCard>` for modular drag-to-DSH context
 */
export function MacroChartsTab({
  marketDataOverride,
  anchorRequest = null,
}: {
  marketDataOverride?: MarketScreen | null
  anchorRequest?: { id: 'rates' | 'plumbing'; nonce: number } | null
} = {}) {
  const location = useLocation()
  const [range, setRange] = useState<MacroChartsRange>('5Y')
  const wantRates = location.hash === '#rates' || anchorRequest?.id === 'rates'
  const ratesTriggerKey = `${location.hash}:${location.key}:${anchorRequest?.id === 'rates' ? anchorRequest.nonce : 0}`
  const [stageTabOverride, setStageTabOverride] = useState<{ key: string; tab: MacroStageTab } | null>(null)
  const stageTab: MacroStageTab =
    stageTabOverride?.key === ratesTriggerKey
      ? stageTabOverride.tab
      : wantRates
        ? 'rates'
        : 'spx'

  const setStageTab = (next: MacroStageTab) => {
    setStageTabOverride({ key: ratesTriggerKey, tab: next })
  }

  const [yieldView, setYieldView] = useState<'spread' | 'shape'>('spread')
  const [fedMode, setFedMode] = useState<'levels' | 'delta13w'>('levels')

  useReportAiContext({ page: 'market', subTab: `macro:${stageTab}`, timeRange: range })

  const macroQuery = useQuery({ ...macroChartsQuery(range), placeholderData: keepPreviousData })
  const mktQuery = useQuery({ ...marketQuery, enabled: marketDataOverride === undefined })
  const marketData = marketDataOverride !== undefined ? marketDataOverride : mktQuery.data
  void marketData

  useEffect(() => {
    if (anchorRequest?.id === 'rates' || location.hash === '#rates') {
      document.getElementById('rates')?.scrollIntoView?.({ behavior: 'smooth', block: 'start' })
    }
  }, [anchorRequest, location.hash, macroQuery.data])

  const data = macroQuery.data
  const ycRegime = data?.yield_curve_regime ?? null

  const computed = useMemo(() => {
    if (!data) return null

    // 1. SPX Regime
    const spxModel = data.spx_regime
    const spxPts = filterPointsByRange(zipPoints(spxModel.dates, spxModel.spx_close), range)
    const smaPts = filterPointsByRange(zipPoints(spxModel.dates, spxModel.sma200), range)
    const spxSeries: ChartSeriesConfig[] = [
      ...(spxPts.length > 0
        ? [
            {
              id: 'spx_close',
              label: 'SPX 收盘',
              kind: 'line' as const,
              color: CHART_COLORS.primaryText,
              lineWidth: 2 as const,
              data: spxPts,
              formatValue: (v: number) => v.toLocaleString('en-US', { maximumFractionDigits: 1 }),
            },
          ]
        : []),
      ...(smaPts.length > 0
        ? [
            {
              id: 'spx_sma200',
              label: '200 日均线',
              kind: 'line' as const,
              color: CHART_COLORS.info,
              lineStyle: 'dashed' as const,
              lineWidth: 1 as const,
              data: smaPts,
              formatValue: (v: number) => v.toLocaleString('en-US', { maximumFractionDigits: 1 }),
            },
          ]
        : []),
    ]
    const spxFirstDate = spxPts[0]?.time ?? ''
    const spxLastDate = spxPts[spxPts.length - 1]?.time ?? ''
    const spxZones: ShadedZone[] = (spxModel.regime_zones ?? [])
      .filter((z) => spxFirstDate && spxLastDate && z.end >= spxFirstDate && z.start <= spxLastDate)
      .map((z, idx) => ({
        key: `spx-zone-${idx}-${z.start}`,
        start: z.start < spxFirstDate ? spxFirstDate : z.start,
        end: z.end > spxLastDate ? spxLastDate : z.end,
        fill: z.level === 'high' ? 'rgba(190, 18, 60, 0.08)' : 'rgba(180, 83, 9, 0.06)',
        label: z.label,
        labelColor: z.level === 'high' ? 'rgba(190, 18, 60, 0.85)' : 'rgba(180, 83, 9, 0.85)',
      }))
    const lastSpx = latestNum(spxModel.spx_close)
    const lastSma200 = latestNum(spxModel.sma200)
    const spxVsMa200Pct =
      isNum(lastSpx) && isNum(lastSma200) && lastSma200 !== 0
        ? ((lastSpx - lastSma200) / lastSma200) * 100
        : null

    // 2. Yield Curve
    const ycModel = data.yield_curve
    const fmtPctSigned = (v: number) => `${v > 0 ? '+' : ''}${v.toFixed(2)}%`
    const s2 = filterPointsByRange(zipPoints(ycModel.spread_dates, ycModel.spread_2s10s), range)
    const s3 = filterPointsByRange(zipPoints(ycModel.spread_dates, ycModel.spread_3m10s), range)
    const spreadSeries: ChartSeriesConfig[] = [
      ...(s2.length > 0
        ? [
            {
              id: 'spread_2s10s',
              label: '2年−10年利差 (2s10s)',
              kind: 'baseline' as const,
              baseValue: 0,
              color: CHART_COLORS.pos,
              lineWidth: 2 as const,
              data: s2,
              formatValue: fmtPctSigned,
            },
          ]
        : []),
      ...(s3.length > 0
        ? [
            {
              id: 'spread_3m10s',
              label: '3月−10年利差 (3m10s)',
              kind: 'line' as const,
              color: CHART_COLORS.info,
              lineStyle: 'dashed' as const,
              lineWidth: 1 as const,
              data: s3,
              formatValue: fmtPctSigned,
            },
          ]
        : []),
    ]
    const hasCurve = ycModel.today.filter(isNum).length >= 2
    const yieldCurves = [
      { id: 'yc-1y', label: '1Y 前', values: ycModel.ago_1y, color: '#94A3B8', dashed: '2 3' },
      { id: 'yc-1m', label: '1M 前', values: ycModel.ago_1m, color: '#64748B', dashed: '5 3' },
      { id: 'yc-today', label: '今日', values: ycModel.today, color: CHART_COLORS.info, primary: true },
    ]
    const last2s10s = s2[s2.length - 1]?.value ?? latestNum(ycModel.spread_2s10s)

    // 3. Credit Spreads (plain Chinese labels)
    const crModel = data.credit_spreads
    const hyPts = filterPointsByRange(zipPoints(crModel.dates, crModel.hy_oas), range)
    const baaPts = filterPointsByRange(zipPoints(crModel.dates, crModel.baa10y), range)
    const creditSeries: ChartSeriesConfig[] = []
    if (hyPts.length > 0) {
      creditSeries.push({
        id: 'hy_oas',
        label: '高收益债利差',
        kind: 'line',
        color: CHART_COLORS.neg,
        glow: true,
        lineWidth: 2,
        data: hyPts,
        formatValue: (v) => `${v.toFixed(2)}%`,
      })
    }
    if (baaPts.length > 0) {
      creditSeries.push({
        id: 'baa10y',
        label: '投资级信用利差 (40Y)',
        kind: 'line',
        color: CHART_COLORS.info,
        lineWidth: 2,
        data: baaPts,
        formatValue: (v) => `${v.toFixed(2)}%`,
      })
    }
    const creditVals = [...hyPts, ...baaPts].map((p) => p.value).filter(isNum)
    const creditMin = creditVals.length > 0 ? Math.min(...creditVals) : null
    const creditMax = creditVals.length > 0 ? Math.max(...creditVals) : null
    const creditThresholds: HorizontalThreshold[] = [
      { key: 'hy-alert-35', price: 3.5, color: CHART_COLORS.warn, glowColor: CHART_COLORS.glowWarn, label: '警戒 3.5%', dash: [5, 4] },
      { key: 'hy-high-50', price: 5.0, color: CHART_COLORS.neg, glowColor: CHART_COLORS.glowNeg, label: '高压 5.0%', dash: [6, 4] },
    ]
    const offscreenPills: { key: string; dir: 'up' | 'down'; label: string; tone: 'warn' | 'neg' }[] = []
    if (creditMax != null && creditMin != null) {
      if (5.0 > creditMax * 1.02) offscreenPills.push({ key: 'off-50-up', dir: 'up', label: '↑ 高压线 5.0%', tone: 'neg' })
      else if (5.0 < creditMin * 0.98) offscreenPills.push({ key: 'off-50-dn', dir: 'down', label: '↓ 高压线 5.0%', tone: 'neg' })
      if (3.5 > creditMax * 1.02) offscreenPills.push({ key: 'off-35-up', dir: 'up', label: '↑ 警戒线 3.5%', tone: 'warn' })
      else if (3.5 < creditMin * 0.98) offscreenPills.push({ key: 'off-35-dn', dir: 'down', label: '↓ 警戒线 3.5%', tone: 'warn' })
    }
    const lastHy = latestNum(crModel.hy_oas)
    const lastBaa = latestNum(crModel.baa10y)

    // 4. Fed H.4.1 Dual-Axis Split ($T) + 13W Marginal Delta ($B) with plain Chinese labels
    const fedModel = data.fed_balance_sheet
    const fedDelta = data.fed_balance_sheet_delta_13w
    const hasDelta13w = Boolean(fedDelta?.dates && fedDelta.dates.length >= 2)
    const effectiveFedMode: 'levels' | 'delta13w' = fedMode === 'delta13w' && hasDelta13w ? 'delta13w' : 'levels'
    const fedSeries: ChartSeriesConfig[] = []
    if (effectiveFedMode === 'delta13w' && fedDelta?.dates) {
      for (const [id, label, vals, color, lineWidth] of [
        ['walcl_d13', '联储总资产 Δ13W', fedDelta.walcl_delta_13w_b ?? [], CHART_COLORS.info, 2],
        ['wresbal_d13', '银行准备金 Δ13W', fedDelta.wresbal_delta_13w_b ?? [], CHART_COLORS.pos, 2],
        ['wdtgal_d13', '财政部账户 (TGA) Δ13W', fedDelta.wdtgal_delta_13w_b ?? [], CHART_COLORS.warn, 2],
        ['rrp_d13', '隔夜逆回购 (ON RRP) Δ13W', fedDelta.rrpontsyd_delta_13w_b ?? [], CHART_COLORS.benchB, 2],
      ] as const) {
        const pts = filterPointsByRange(zipPoints(fedDelta.dates, vals), range)
        if (pts.length > 0) {
          fedSeries.push({ id, label, kind: 'line', color, lineWidth, priceScaleId: 'right', data: pts, formatValue: (v) => fmtSignedBn(v, 0) })
        }
      }
    } else {
      for (const [id, label, vals, color, scaleId] of [
        ['walcl', '联储总资产 (左)', fedModel.walcl_t, CHART_COLORS.info, 'left'],
        ['wresbal', '银行准备金 (左)', fedModel.wresbal_t, CHART_COLORS.pos, 'left'],
        ['wdtgal', '财政部账户 TGA (右)', fedModel.wdtgal_t, CHART_COLORS.warn, 'right'],
        ['rrpontsyd', '隔夜逆回购 ON RRP (右)', fedModel.rrpontsyd_t, CHART_COLORS.benchB, 'right'],
      ] as const) {
        const pts = filterPointsByRange(zipPoints(fedModel.dates, vals), range)
        if (pts.length > 0) {
          fedSeries.push({ id, label, kind: 'line', color, lineWidth: 2, priceScaleId: scaleId, data: pts, formatValue: (v) => `$${v.toFixed(2)}T` })
        }
      }
    }

    return {
      spxSeries,
      spxZones,
      lastSpx,
      spxVsMa200Pct,
      spreadSeries,
      hasCurve,
      yieldCurves,
      ycModel,
      last2s10s,
      creditSeries,
      creditThresholds,
      offscreenPills,
      lastHy,
      lastBaa,
      fedSeries,
      effectiveFedMode,
      hasDelta13w,
      lastWalcl: latestNum(fedModel.walcl_t),
      lastWresbal: latestNum(fedModel.wresbal_t),
      lastTga: latestNum(fedModel.wdtgal_t),
      lastRrp: latestNum(fedModel.rrpontsyd_t),
    }
  }, [data, fedMode, range])

  const baa40y = data?.baa10y_percentiles ?? null

  if (macroQuery.isPending) return <PageSkeleton />
  if (macroQuery.isError) {
    return (
      <section aria-label="宏观图表异常" className="rounded-lg border border-neg/30 bg-neg/10 p-4 text-table text-neg">
        {macroQuery.error.message}
      </section>
    )
  }
  if (!data || !computed) {
    return (
      <section aria-label="宏观图表空态" className="tb-plate p-6 text-center text-table text-secondary">
        <p className="font-medium text-primary">暂无多年度宏观图表数据</p>
        <p className="mt-1 text-xs text-muted">请先完成本地宏观与日线数据同步后查看跨周期联动走势。</p>
      </section>
    )
  }

  const stageTitle =
    stageTab === 'rates'
      ? '美债收益率曲线与期限利差'
      : stageTab === 'credit'
        ? '信用利差（高收益债 & 投资级）'
        : stageTab === 'fed'
          ? '联储资产负债表独立分项'
          : 'SPX 价格体制与 200 日均线'

  const stageSubtitle =
    stageTab === 'rates'
      ? ycRegime?.label_zh ?? '2s10s / 3m10s 期限利差与 3M–30Y 曲线'
      : stageTab === 'credit'
        ? [
            data.hy_oas_start_date ? `高收益债样本自 ${data.hy_oas_start_date}` : null,
            baa40y && isNum(baa40y.p50) ? `投资级 40Y 中位 ${baa40y.p50.toFixed(2)}%` : null,
          ]
            .filter(Boolean)
            .join(' · ') || '高收益债与投资级信用利差'
        : stageTab === 'fed'
          ? '左轴总资产与准备金 ($T) · 右轴财政部 TGA 与隔夜逆回购 ($T) · 严禁加减合成净流动性'
          : `截至 ${data.as_of ?? '—'} · 区间 ${range}`

  return (
    <div id="rates" data-testid="macro-chart-stage" className="scroll-mt-16">
      <ModuleCard
        moduleId={`market:macro-chart:${stageTab}`}
        kind="macro_chart"
        title={stageTitle}
        subtitle={stageSubtitle}
        asOf={data.as_of ?? null}
        route="/market"
        testId="macro-charts-card"
        getContext={() => ({
          view: stageTab,
          range,
          spx: isNum(computed.lastSpx) ? Math.round(computed.lastSpx) : null,
          spread_2s10s_pct: isNum(computed.last2s10s) ? Number(computed.last2s10s.toFixed(2)) : null,
          hy_oas: isNum(computed.lastHy) ? Number(computed.lastHy.toFixed(2)) : null,
          walcl_t: isNum(computed.lastWalcl) ? Number(computed.lastWalcl.toFixed(2)) : null,
        })}
        actions={
          <div className="flex max-w-full flex-wrap items-center gap-2">
            <Segmented ariaLabel="宏观图表视角切换" value={stageTab} options={STAGE_OPTIONS} onChange={setStageTab} size="xs" className="shrink-0" />
            <Segmented ariaLabel="宏观图表时间跨度" value={range} options={RANGE_OPTIONS} onChange={setRange} size="xs" className="shrink-0" />
            <MethodologyPopover
              label="口径"
              title="多年度因果宏观联动图口径"
              items={[
                { label: '按需区间加载', detail: '默认拉取 5Y 区间降低首屏体积，切换区间时保留旧图平滑过渡。' },
                { label: '信用利差压力线', detail: '3.5% 警戒线与 5.0% 高压线超出当前缩放视窗时自动显示离屏胶囊。' },
                { label: '联储资产负债表分项', detail: '四大分项严格独立展示，严禁人为加减构造合成净流动性指标。' },
              ]}
            />
          </div>
        }
      >
        <div className="tb-porcelain flex flex-col gap-3 p-3.5">
          {stageTab === 'spx' && (
            <LightweightChartWrapper
              frameless
              series={computed.spxSeries}
              zones={computed.spxZones}
              height={316}
              emptyMessage="暂无 SPX 体制序列"
              testId="macro-spx-regime-chart"
            />
          )}

          {stageTab === 'rates' && (
            <>
              <div className="flex flex-wrap items-center justify-end gap-2">
                <Segmented ariaLabel="美债视图切换" value={yieldView} options={YIELD_OPTIONS} onChange={setYieldView} size="xs" />
              </div>
              {yieldView === 'shape' ? (
                <div data-testid="macro-yield-shape-chart">
                  {computed.hasCurve ? (
                    <TermCurveSvg
                      xLabels={computed.ycModel.tenors}
                      curves={computed.yieldCurves}
                      height={284}
                      ariaLabel="美债收益率曲线对比图"
                      ySuffix="%"
                    />
                  ) : (
                    <div className="flex h-[284px] items-center justify-center text-xs text-muted">暂无收益率曲线节点</div>
                  )}
                </div>
              ) : (
                <LightweightChartWrapper
                  frameless
                  series={computed.spreadSeries}
                  height={284}
                  priceLines={[{ price: 0, color: CHART_COLORS.neg, title: '0% 倒挂线', lineStyle: 'dashed' }]}
                  emptyMessage="暂无期限利差序列"
                  testId="macro-yield-spread-chart"
                />
              )}
            </>
          )}

          {stageTab === 'credit' && (
            <div className="relative">
              <LightweightChartWrapper
                frameless
                series={computed.creditSeries}
                height={316}
                thresholds={computed.creditThresholds}
                emptyMessage="暂无信用利差序列"
                testId="macro-credit-spreads-chart"
              />
              {computed.offscreenPills.filter((p) => p.dir === 'up').length > 0 && (
                <div className="pointer-events-none absolute top-11 right-20 z-10 flex flex-wrap justify-end gap-1.5">
                  {computed.offscreenPills
                    .filter((p) => p.dir === 'up')
                    .map((pill) => (
                      <span
                        key={pill.key}
                        data-testid="credit-offscreen-pill"
                        className={cn(
                          'tb-offscreen-pill inline-flex items-center px-2.5 py-0.5 font-mono text-xs font-medium tabular-nums',
                          pill.tone === 'neg' ? 'text-neg' : 'text-warn',
                        )}
                      >
                        {pill.label}
                      </span>
                    ))}
                </div>
              )}
              {computed.offscreenPills.filter((p) => p.dir === 'down').length > 0 && (
                <div className="pointer-events-none absolute right-20 bottom-8 z-10 flex flex-wrap justify-end gap-1.5">
                  {computed.offscreenPills
                    .filter((p) => p.dir === 'down')
                    .map((pill) => (
                      <span
                        key={pill.key}
                        data-testid="credit-offscreen-pill"
                        className={cn(
                          'tb-offscreen-pill inline-flex items-center px-2.5 py-0.5 font-mono text-xs font-medium tabular-nums',
                          pill.tone === 'neg' ? 'text-neg' : 'text-warn',
                        )}
                      >
                        {pill.label}
                      </span>
                    ))}
                </div>
              )}
            </div>
          )}

          {stageTab === 'fed' && (
            <>
              <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                <span className="text-muted">严禁加减合成净流动性</span>
                {computed.hasDelta13w && (
                  <Segmented ariaLabel="联储分项视角" value={computed.effectiveFedMode} options={FED_MODE_OPTIONS} onChange={setFedMode} size="xs" />
                )}
              </div>
              <LightweightChartWrapper
                frameless
                series={computed.fedSeries}
                height={284}
                leftAxisVisible={computed.effectiveFedMode === 'levels'}
                priceLines={computed.effectiveFedMode === 'delta13w' ? [{ price: 0, color: '#64748B', title: '$0B', lineStyle: 'dashed' }] : undefined}
                emptyMessage="暂无联储资产负债表分项序列"
                testId="macro-fed-bs-chart"
              />
            </>
          )}
        </div>
      </ModuleCard>
    </div>
  )
}
