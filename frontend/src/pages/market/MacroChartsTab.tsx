import { useQuery } from '@tanstack/react-query'
import type { IRange, Time } from 'lightweight-charts'
import { Check, Minus, X } from 'lucide-react'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useLocation } from 'react-router'
import {
  type MacroChartsRange,
  macroChartsQuery,
  type MarketScreen,
  marketQuery,
  volatilityQuery,
} from '@/api/queries'
import { useReportAiContext } from '@/components/AiWorkspaceContext'
import type { HorizontalThreshold, ShadedZone } from '@/components/charts/chartPrimitives'
import { CHART_COLORS } from '@/components/charts/chartTheme'
import {
  type ChartReadyHandle,
  type ChartSeriesConfig,
  LightweightChartWrapper,
} from '@/components/charts/LightweightChartWrapper'
import {
  Disclosure,
  MethodologyPopover,
  type ObsidianBadgeTone,
  PageSkeleton,
  Segmented,
  type SegmentedOption,
  StatusBadge,
} from '@/components/Primitives'
import { TelemetryPlate } from '@/components/TelemetryPlate'
import { filterPointsByRange } from '@/lib/chartRange'
import { cn } from '@/lib/utils'
import { PlumbingPanel } from '@/pages/volatility/PlumbingPanel'
import { MacroPlumbingFlow } from './MacroPlumbingFlow'
import {
  type FedPivotsAndCarryModel,
  fmtSignedBn,
  FUNDING_STATE_STYLE,
  isNum,
  zipPoints,
} from './marketFormat'
import { TermCurveSvg, ToggleChip } from './marketUi'

const RANGE_OPTIONS: readonly SegmentedOption<MacroChartsRange>[] = (['3M', '6M', '1Y', '3Y', '5Y', 'MAX'] as const).map(
  (v) => ({ value: v, label: v }),
)
const SCALE_OPTIONS: readonly SegmentedOption<'normal' | 'log'>[] = [
  { value: 'normal', label: 'Linear' },
  { value: 'log', label: 'Log' },
]
const YIELD_OPTIONS: readonly SegmentedOption<'spread' | 'shape'>[] = [
  { value: 'spread', label: '2s10s / 3m10s 利差' },
  { value: 'shape', label: '曲线形态 3M–30Y' },
]
const FED_MODE_OPTIONS: readonly SegmentedOption<'levels' | 'delta13w'>[] = [
  { value: 'levels', label: '分项存量 ($T)' },
  { value: 'delta13w', label: 'Δ13W ($B)' },
]

function latestNum(values: readonly (number | null | undefined)[]): number | null {
  for (let i = values.length - 1; i >= 0; i -= 1) {
    if (isNum(values[i])) return values[i]!
  }
  return null
}

function FedPivotsAndCarryStrip({ model }: { model: FedPivotsAndCarryModel }) {
  const { fed_pivot_triggers: pivots, rmp_vs_qe_test: rmp, growth_scare_flip: growth, jpy_carry_alert: jpy } = model
  const anyStressed = Boolean(jpy.active || growth.oil_firm_and_ust_down || pivots.triggered_count >= 2)
  const headlineTone: ObsidianBadgeTone = anyStressed
    ? 'neg'
    : pivots.triggered_count >= 1 || rmp.tone === 'warn'
      ? 'warn'
      : 'pos'

  const triggerRows: readonly { label: string; state: boolean | null | undefined; rule: string }[] = [
    { label: '初请失业金 > 240k', state: pivots.claims_gt_240k, rule: 'ICSA > 240k' },
    { label: '2s10s 利差倒挂 (< 0)', state: pivots.curve_2s10s_inverted, rule: '2s10s < 0bp' },
    { label: 'SPX 跌破前低', state: pivots.spx_below_prior_swing_low, rule: 'SPX < 63d 低点' },
  ]

  const verdictHeadline = `${pivots.summary_zh} · RMP/QE：${rmp.label_zh} · 日元套息：${jpy.label_zh}`

  return (
    <TelemetryPlate
      title="联储转向三触发器、RMP/QE 检验与日元套息监控"
      ariaLabel="联储转向三触发器与日元套息监控"
      subtitle={`截至 ${model.as_of ?? '—'} · 转向触发 ${pivots.triggered_count}/${pivots.available_count}`}
      verdictHeadline={verdictHeadline}
      verdictTone={headlineTone}
      stressed={anyStressed}
      explainerTitle="联储转向与套息监控 · 怎么看"
      explainerSteps={[
        '联储转向三触发器同步监测初请失业金 (>240k)、2s10s 曲线倒挂与 SPX 跌破前 63 日低点，衡量政策宽松压力是否共振。',
        'RMP vs QE 曲线检验比较 3M 短端与 10Y 长端 21 日变动：仅压低短端属尾部流动性护盘（RMP），压低长端才属久期宽松（QE）。',
        'Oil↑ + UST↓ 切换识别油价上行叠加美债收益率下行时的滞胀/增长担忧翻面；USD/JPY 160 监控警惕日元套息平仓冲击。',
      ]}
      chartFocus={{
        chartId: 'macro-fed-pivots-carry',
        title: '联储转向三触发器与日元套息监控',
        summaryMetrics: {
          pivots_triggered: pivots.triggered_count,
          rmp_code: rmp.code,
          growth_flip: growth.oil_firm_and_ust_down ? 'yes' : 'no',
          usdjpy_now: jpy.usdjpy_now ?? null,
          jpy_alert: jpy.active ? 'active' : 'calm',
        },
      }}
    >
      <div data-testid="fed-pivots-carry-strip" className="grid gap-3 md:grid-cols-2 xl:grid-cols-4">
        {/* Card 1: Fed Pivot 3 Triggers */}
        <article aria-label="联储转向三触发器" className="tb-plate-hairline flex flex-col gap-2 p-3.5 text-xs tabular-nums">
          <div className="flex items-center justify-between gap-2">
            <span className="text-table font-semibold text-primary">联储转向三触发器</span>
            <StatusBadge tone={pivots.triggered_count >= 2 ? 'neg' : pivots.triggered_count === 1 ? 'warn' : 'pos'}>
              {pivots.triggered_count}/{pivots.available_count} 触发
            </StatusBadge>
          </div>
          <ul className="flex flex-col gap-1.5">
            {triggerRows.map((row) => (
              <li key={row.label} className="flex items-center justify-between gap-2">
                <span className="inline-flex items-center gap-1.5 text-secondary">
                  {row.state === true ? (
                    <Check className="h-3.5 w-3.5 text-neg" aria-hidden="true" />
                  ) : row.state === false ? (
                    <X className="h-3.5 w-3.5 text-pos" aria-hidden="true" />
                  ) : (
                    <Minus className="h-3.5 w-3.5 text-muted" aria-hidden="true" />
                  )}
                  <span>{row.label}</span>
                </span>
                <span className={cn('font-mono', row.state === true ? 'font-semibold text-neg' : row.state === false ? 'text-pos' : 'text-muted')}>
                  {row.state === true ? '已触发' : row.state === false ? '未触发' : '暂缺'}
                </span>
              </li>
            ))}
          </ul>
          <p className="border-t border-border pt-1.5 text-muted">{pivots.summary_zh}</p>
        </article>

        {/* Card 2: RMP vs QE Curve Test */}
        <article aria-label="RMP vs QE 曲线检验" className="tb-plate-hairline flex flex-col justify-between gap-2 p-3.5 text-xs tabular-nums">
          <div className="flex items-center justify-between gap-2">
            <span className="text-table font-semibold text-primary">RMP vs QE 检验</span>
            <StatusBadge tone={rmp.tone}>{rmp.label_zh}</StatusBadge>
          </div>
          <div className="grid grid-cols-2 gap-2 font-mono">
            <div className="rounded border border-border bg-canvas/75 px-2.5 py-1.5">
              <div className="font-sans text-muted">US3M 21D</div>
              <div className="text-table font-semibold text-primary">
                {isNum(rmp.us3m_chg_21d_bp) ? `${rmp.us3m_chg_21d_bp > 0 ? '+' : ''}${rmp.us3m_chg_21d_bp.toFixed(0)} bp` : '—'}
              </div>
            </div>
            <div className="rounded border border-border bg-canvas/75 px-2.5 py-1.5">
              <div className="font-sans text-muted">US10Y 21D</div>
              <div className="text-table font-semibold text-primary">
                {isNum(rmp.us10y_chg_21d_bp) ? `${rmp.us10y_chg_21d_bp > 0 ? '+' : ''}${rmp.us10y_chg_21d_bp.toFixed(0)} bp` : '—'}
              </div>
            </div>
          </div>
          <p className="text-secondary">{rmp.explainer_zh}</p>
        </article>

        {/* Card 3: Oil↑ + UST↓ Growth Scare Flip */}
        <article
          aria-label="油债增长担忧翻面"
          className={cn(
            'tb-plate-hairline flex flex-col justify-between gap-2 p-3.5 text-xs tabular-nums',
            growth.oil_firm_and_ust_down && 'border-rose-500/45',
          )}
        >
          <div className="flex items-center justify-between gap-2">
            <span className="text-table font-semibold text-primary">Oil↑ + UST↓ 翻面</span>
            <StatusBadge tone={growth.tone}>{growth.label_zh}</StatusBadge>
          </div>
          <div className="grid grid-cols-2 gap-2 font-mono">
            <div className="rounded border border-border bg-canvas/75 px-2.5 py-1.5">
              <div className="font-sans text-muted">WTI 21D</div>
              <div className={`text-table ${cn('font-semibold', isNum(growth.wti_21d_pct) && growth.wti_21d_pct > 0 ? 'text-warn' : 'text-primary')}`}>
                {isNum(growth.wti_21d_pct) ? `${growth.wti_21d_pct > 0 ? '+' : ''}${growth.wti_21d_pct.toFixed(1)}%` : '—'}
              </div>
            </div>
            <div className="rounded border border-border bg-canvas/75 px-2.5 py-1.5">
              <div className="font-sans text-muted">US10Y 21D</div>
              <div className="text-table font-semibold text-primary">
                {isNum(growth.us10y_chg_21d_bp) ? `${growth.us10y_chg_21d_bp > 0 ? '+' : ''}${growth.us10y_chg_21d_bp.toFixed(0)} bp` : '—'}
              </div>
            </div>
          </div>
          <p className="text-secondary">{growth.explainer_zh}</p>
        </article>

        {/* Card 4: USD/JPY 160 Carry Watch */}
        <article
          aria-label="USD/JPY 160 套息监控"
          className={cn(
            'tb-plate-hairline flex flex-col justify-between gap-2 p-3.5 text-xs tabular-nums',
            jpy.active && 'border-rose-500/45',
          )}
        >
          <div className="flex items-center justify-between gap-2">
            <span className="text-table font-semibold text-primary">USD/JPY 160 监控</span>
            <StatusBadge tone={jpy.tone}>{jpy.label_zh}</StatusBadge>
          </div>
          <div className="grid grid-cols-2 gap-2 font-mono">
            <div className="rounded border border-border bg-canvas/75 px-2.5 py-1.5">
              <div className="font-sans text-muted">USD/JPY 现价</div>
              <div className={`text-table ${cn('font-semibold', isNum(jpy.usdjpy_now) && jpy.usdjpy_now >= 158 ? 'text-warn' : 'text-primary')}`}>
                {isNum(jpy.usdjpy_now) ? jpy.usdjpy_now.toFixed(2) : '—'}
              </div>
            </div>
            <div className="rounded border border-border bg-canvas/75 px-2.5 py-1.5">
              <div className="font-sans text-muted">5D 变动</div>
              <div className={`text-table ${cn('font-semibold', isNum(jpy.usdjpy_5d_pct) && jpy.usdjpy_5d_pct <= -2 ? 'text-neg' : 'text-primary')}`}>
                {isNum(jpy.usdjpy_5d_pct) ? `${jpy.usdjpy_5d_pct > 0 ? '+' : ''}${jpy.usdjpy_5d_pct.toFixed(2)}%` : '—'}
              </div>
            </div>
          </div>
          <p className="text-secondary">{jpy.explainer_zh}</p>
        </article>
      </div>
    </TelemetryPlate>
  )
}

export function MacroChartsTab({ marketDataOverride }: { marketDataOverride?: MarketScreen | null } = {}) {
  const location = useLocation()
  const [range, setRange] = useState<MacroChartsRange>('5Y')
  const [spxScale, setSpxScale] = useState<'normal' | 'log'>('log')
  const [showPressureZones, setShowPressureZones] = useState(true)
  const [yieldView, setYieldView] = useState<'spread' | 'shape'>('spread')
  const [fedMode, setFedMode] = useState<'levels' | 'delta13w'>('levels')

  // Report live page/subTab/timeRange into global Copilot context.
  useReportAiContext({ page: 'market', subTab: 'macro', timeRange: range })

  // Fetch range='MAX' ONCE and slice 3M/6M/1Y/3Y/5Y/MAX locally in JS for 0ms range clicks.
  const macroQuery = useQuery(macroChartsQuery('MAX'))
  const volQuery = useQuery(volatilityQuery)
  const mktQuery = useQuery({ ...marketQuery, enabled: marketDataOverride === undefined })
  const marketData = marketDataOverride !== undefined ? marketDataOverride : mktQuery.data
  const wantPlumbing = location.hash === '#plumbing'

  useEffect(() => {
    if (wantPlumbing) document.getElementById('plumbing')?.scrollIntoView?.({ behavior: 'smooth', block: 'start' })
  }, [wantPlumbing, volQuery.data])

  // Lightweight crosshair & time-range sync across the 4 independent <TelemetryPlate> LWC canvases.
  const [hoveredTime, setHoveredTime] = useState<string | null>(null)
  const handlesRef = useRef<Map<string, ChartReadyHandle>>(new Map())
  const rangeUnsubsRef = useRef<Map<string, () => void>>(new Map())
  const syncingCrosshairRef = useRef(false)
  const syncingRangeRef = useRef(false)

  const handleChartReady = useCallback((paneId: string, handle: ChartReadyHandle | null) => {
    const prevUnsub = rangeUnsubsRef.current.get(paneId)
    if (prevUnsub) {
      prevUnsub()
      rangeUnsubsRef.current.delete(paneId)
    }
    if (!handle) {
      handlesRef.current.delete(paneId)
      return
    }
    handlesRef.current.set(paneId, handle)
    const ts = handle.chart.timeScale?.()
    if (ts && typeof ts.subscribeVisibleTimeRangeChange === 'function') {
      const onTimeRange = (nextRange: IRange<Time> | null) => {
        if (!nextRange || syncingRangeRef.current || handle.isUpdatingData?.()) return
        if (String(nextRange.from) > String(nextRange.to)) return
        syncingRangeRef.current = true
        try {
          for (const [otherId, other] of handlesRef.current.entries()) {
            if (otherId === paneId) continue
            const otherTs = other.chart.timeScale?.()
            if (!otherTs || typeof otherTs.setVisibleRange !== 'function') continue
            try {
              otherTs.setVisibleRange(nextRange)
            } catch {
              // Ignore non-overlapping ranges safely.
            }
          }
        } finally {
          syncingRangeRef.current = false
        }
      }
      ts.subscribeVisibleTimeRangeChange(onTimeRange)
      rangeUnsubsRef.current.set(paneId, () => {
        ts.unsubscribeVisibleTimeRangeChange?.(onTimeRange)
      })
    }
  }, [])

  const handleCrosshairFromPane = useCallback((sourcePaneId: string, time: string | null) => {
    if (syncingCrosshairRef.current) return
    syncingCrosshairRef.current = true
    try {
      setHoveredTime(time)
      for (const [otherId, other] of handlesRef.current.entries()) {
        if (otherId === sourcePaneId) continue
        if (!time || !other.leadSeries) {
          other.chart.clearCrosshairPosition?.()
          continue
        }
        const val = other.byTime.get(time)
        if (val != null) {
          other.chart.setCrosshairPosition?.(val, time as Time, other.leadSeries)
        } else {
          other.chart.clearCrosshairPosition?.()
        }
      }
    } finally {
      syncingCrosshairRef.current = false
    }
  }, [])

  const data = macroQuery.data
  const plumbing = volQuery.data?.funding_credit_leverage
  const fedPivots = data?.fed_pivots_and_carry ?? marketData?.fed_pivots_and_carry ?? null
  const ycRegime = data?.yield_curve_regime ?? fedPivots?.yield_curve_regime ?? null

  const computed = useMemo(() => {
    if (!data) return null

    // 1. SPX Regime Chart
    const spxModel = data.spx_regime
    const fmtSpx = (v: number) => v.toLocaleString('en-US', { maximumFractionDigits: 1 })
    const spxClosePts = filterPointsByRange(zipPoints(spxModel.dates, spxModel.spx_close), range)
    const spxSmaPts = filterPointsByRange(zipPoints(spxModel.dates, spxModel.sma200), range)
    const visibleStart = spxClosePts[0]?.time ?? null
    const visibleEnd = spxClosePts[spxClosePts.length - 1]?.time ?? null
    const visibleZonesRaw = spxModel.regime_zones.filter((z) => {
      if (z.level !== 'high' && z.level !== 'alert') return false
      if (visibleStart && z.end < visibleStart) return false
      if (visibleEnd && z.start > visibleEnd) return false
      return true
    })
    const spxZones: ShadedZone[] = showPressureZones
      ? visibleZonesRaw.map((z) => ({
          start: z.start,
          end: z.end,
          fill: z.level === 'high' ? 'rgba(244, 63, 94, 0.12)' : 'rgba(245, 158, 11, 0.07)',
          label: z.level === 'high' ? z.label : undefined,
          labelColor: 'rgba(251, 113, 133, 0.85)',
        }))
      : []
    const spxSeries: ChartSeriesConfig[] = [
      {
        id: 'spx',
        label: 'SPX',
        kind: 'line',
        color: CHART_COLORS.info,
        glow: true,
        lineWidth: 2,
        data: spxClosePts,
        formatValue: fmtSpx,
      },
      ...(spxSmaPts.length > 0
        ? [
            {
              id: 'sma200',
              label: '200DMA',
              kind: 'line' as const,
              color: CHART_COLORS.warn,
              lineStyle: 'dashed' as const,
              lineWidth: 1 as const,
              data: spxSmaPts,
              formatValue: fmtSpx,
            },
          ]
        : []),
    ]
    const lastSpx = spxClosePts[spxClosePts.length - 1]?.value ?? null
    const lastSma = spxSmaPts[spxSmaPts.length - 1]?.value ?? null
    const vsSma = isNum(lastSpx) && isNum(lastSma) && lastSma > 0 ? ((lastSpx / lastSma - 1) * 100) : null
    const spxHeadline =
      isNum(lastSpx)
        ? `SPX 最新 ${fmtSpx(lastSpx)}${vsSma != null ? `（相对 200DMA ${vsSma >= 0 ? '+' : ''}${vsSma.toFixed(1)}%）` : ''} · ${range} 区间共 ${visibleZonesRaw.length} 段宏观压力区`
        : `当前区间共 ${visibleZonesRaw.length} 段宏观压力区`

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
              label: '2s10s',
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
              label: '3m10s',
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
      { id: 'yc-1y', label: '1Y 前', values: ycModel.ago_1y, color: '#4B586E', dashed: '2 3' },
      { id: 'yc-1m', label: '1M 前', values: ycModel.ago_1m, color: '#94A3B8', dashed: '5 3' },
      { id: 'yc-today', label: '今日', values: ycModel.today, color: CHART_COLORS.info, primary: true },
    ]
    const last2s10s = s2[s2.length - 1]?.value ?? null
    const ycHeadline = ycRegime
      ? `${ycRegime.label_zh}：${ycRegime.explainer_zh}`
      : isNum(last2s10s)
        ? `2s10s 最新 ${fmtPctSigned(last2s10s)}（${last2s10s < 0 ? '处于倒挂区间' : '维持正向斜率'}）`
        : '美债期限利差与 3M–30Y 曲线形态'

    // 3. Credit Spreads (Institutional 3.5% alert / 5.0% high bands + TradingOctant off-screen directional pills!)
    const crModel = data.credit_spreads
    const hyPts = filterPointsByRange(zipPoints(crModel.dates, crModel.hy_oas), range)
    const baaPts = filterPointsByRange(zipPoints(crModel.dates, crModel.baa10y), range)
    const creditSeries: ChartSeriesConfig[] = []
    if (hyPts.length > 0) {
      creditSeries.push({
        id: 'hy_oas',
        label: 'HY_OAS',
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
        label: 'BAA10Y',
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

    // Thresholds via HorizontalThresholdPrimitive NEVER squash Y-axis autoscale!
    const creditThresholds: HorizontalThreshold[] = [
      {
        key: 'hy-alert-35',
        price: 3.5,
        color: '#FBBF24',
        glowColor: 'rgba(251, 191, 36, 0.45)',
        label: '警戒 3.5%',
        dash: [5, 4],
      },
      {
        key: 'hy-high-50',
        price: 5.0,
        color: '#FB7185',
        glowColor: 'rgba(251, 113, 133, 0.55)',
        label: '高压 5.0%',
        dash: [6, 4],
      },
    ]

    const offscreenPills: { key: string; dir: 'up' | 'down'; label: string; tone: 'warn' | 'neg' }[] = []
    if (creditMax != null && creditMin != null) {
      if (5.0 > creditMax * 1.02) {
        offscreenPills.push({ key: 'off-50-up', dir: 'up', label: '↑ 高压线 5.0%', tone: 'neg' })
      } else if (5.0 < creditMin * 0.98) {
        offscreenPills.push({ key: 'off-50-dn', dir: 'down', label: '↓ 高压线 5.0%', tone: 'neg' })
      }
      if (3.5 > creditMax * 1.02) {
        offscreenPills.push({ key: 'off-35-up', dir: 'up', label: '↑ 警戒线 3.5%', tone: 'warn' })
      } else if (3.5 < creditMin * 0.98) {
        offscreenPills.push({ key: 'off-35-dn', dir: 'down', label: '↓ 警戒线 3.5%', tone: 'warn' })
      }
    }

    const lastHy = latestNum(crModel.hy_oas)
    const lastBaa = latestNum(crModel.baa10y)
    const creditTone: ObsidianBadgeTone = !isNum(lastHy) ? 'neutral' : lastHy >= 5 ? 'neg' : lastHy >= 3.5 ? 'warn' : 'pos'
    const creditHeadline = isNum(lastHy)
      ? `HY_OAS ${lastHy.toFixed(2)}%（${lastHy >= 5 ? '处于 ≥5.0% 信用高压区' : lastHy >= 3.5 ? '处于 3.5–5.0% 信用警戒区' : '低于 3.5% 警戒线，信用利差平稳'}）${isNum(lastBaa) ? ` · BAA10Y ${lastBaa.toFixed(2)}%` : ''}`
      : '高收益债与投资级信用利差监控'

    // 4. Fed H.4.1 Dual-Axis Split ($T) + 13W Marginal Delta ($B)
    const fedModel = data.fed_balance_sheet
    const fedDelta = data.fed_balance_sheet_delta_13w
    const hasDelta13w = Boolean(fedDelta?.dates && fedDelta.dates.length >= 2)
    const effectiveFedMode: 'levels' | 'delta13w' = fedMode === 'delta13w' && hasDelta13w ? 'delta13w' : 'levels'

    const fedSeries: ChartSeriesConfig[] = []
    if (effectiveFedMode === 'delta13w' && fedDelta?.dates) {
      for (const [id, label, vals, color, lineWidth] of [
        ['walcl_d13', 'Δ13W WALCL', fedDelta.walcl_delta_13w_b ?? [], CHART_COLORS.info, 2],
        ['wresbal_d13', 'Δ13W WRESBAL', fedDelta.wresbal_delta_13w_b ?? [], CHART_COLORS.pos, 2],
        ['wdtgal_d13', 'Δ13W TGA', fedDelta.wdtgal_delta_13w_b ?? [], CHART_COLORS.warn, 2],
        ['rrp_d13', 'Δ13W ON RRP', fedDelta.rrpontsyd_delta_13w_b ?? [], '#A78BFA', 2],
      ] as const) {
        const pts = filterPointsByRange(zipPoints(fedDelta.dates, vals), range)
        if (pts.length > 0) {
          fedSeries.push({
            id,
            label,
            kind: 'line',
            color,
            lineWidth,
            priceScaleId: 'right',
            data: pts,
            formatValue: (v) => fmtSignedBn(v, 0),
          })
        }
      }
    } else {
      // Dual-Axis Split: Left axis WALCL + WRESBAL ($T), Right axis TGA + ON RRP ($T)
      for (const [id, label, vals, color, scaleId] of [
        ['walcl', 'WALCL 总资产 (左)', fedModel.walcl_t, CHART_COLORS.info, 'left'],
        ['wresbal', 'WRESBAL 准备金 (左)', fedModel.wresbal_t, CHART_COLORS.pos, 'left'],
        ['wdtgal', 'WDTGAL TGA (右)', fedModel.wdtgal_t, CHART_COLORS.warn, 'right'],
        ['rrpontsyd', 'RRPONTSYD ON RRP (右)', fedModel.rrpontsyd_t, '#A78BFA', 'right'],
      ] as const) {
        const pts = filterPointsByRange(zipPoints(fedModel.dates, vals), range)
        if (pts.length > 0) {
          fedSeries.push({
            id,
            label,
            kind: 'line',
            color,
            lineWidth: 2,
            priceScaleId: scaleId,
            data: pts,
            formatValue: (v) => `$${v.toFixed(2)}T`,
          })
        }
      }
    }

    const lastWalcl = latestNum(fedModel.walcl_t)
    const lastWresbal = latestNum(fedModel.wresbal_t)
    const lastTga = latestNum(fedModel.wdtgal_t)
    const lastRrp = latestNum(fedModel.rrpontsyd_t)
    const fedHeadline =
      effectiveFedMode === 'delta13w'
        ? `13 周独立边际变动：总资产 ${fmtSignedBn(fedDelta?.latest_walcl_delta_13w_b, 0)} · 准备金 ${fmtSignedBn(fedDelta?.latest_wresbal_delta_13w_b, 0)} · TGA ${fmtSignedBn(fedDelta?.latest_wdtgal_delta_13w_b, 0)} · RRP ${fmtSignedBn(fedDelta?.latest_rrpontsyd_delta_13w_b, 0)}`
        : `双轴分项存量：左轴总资产 ${isNum(lastWalcl) ? `$${lastWalcl.toFixed(2)}T` : '—'} / 准备金 ${isNum(lastWresbal) ? `$${lastWresbal.toFixed(2)}T` : '—'} · 右轴 TGA ${isNum(lastTga) ? `$${lastTga.toFixed(2)}T` : '—'} / ON RRP ${isNum(lastRrp) ? `$${(lastRrp * 1000).toFixed(0)}B` : '—'}`

    return {
      spxSeries,
      spxZones,
      spxHeadline,
      pressureCount: visibleZonesRaw.length,
      lastSpx,
      vsSma,
      spreadSeries,
      hasCurve,
      yieldCurves,
      ycModel,
      ycHeadline,
      last2s10s,
      creditSeries,
      creditThresholds,
      offscreenPills,
      creditHeadline,
      creditTone,
      lastHy,
      lastBaa,
      fedSeries,
      effectiveFedMode,
      hasDelta13w,
      fedHeadline,
      lastWalcl,
      lastWresbal,
      lastTga,
      lastRrp,
    }
  }, [data, fedMode, range, showPressureZones, ycRegime])

  const baa40y = data?.baa10y_percentiles ?? null

  return (
    <div className="flex flex-col gap-5">
      {/* Fed Pivot 3-Trigger, RMP vs QE & JPY Carry Strip */}
      {fedPivots && <FedPivotsAndCarryStrip model={fedPivots} />}

      {/* Macro Charts Toolbar */}
      <section
        aria-label="宏观图表控制栏"
        className="tb-plate flex flex-wrap items-center justify-between gap-3 px-4 py-2.5 text-xs"
      >
        <div className="flex flex-wrap items-center gap-2.5">
          <h2 className="text-heading font-semibold tracking-tight text-primary">多年度宏观与流动性联动图</h2>
          <span className="font-mono text-muted tabular-nums">
            截至 {data?.as_of ?? '—'} · 区间 {range}
          </span>
          <MethodologyPopover
            label="口径"
            title="多年度因果宏观联动图口径"
            align="start"
            items={[
              {
                label: '四图十字光标与缩放联动',
                detail: 'SPX、美债期限利差、信用利差与联储资产负债表共享同一时间坐标与十字光标；所有时间跨度在前端 0ms 本地切片。',
              },
              {
                label: '信用利差机构压力线与离屏胶囊',
                detail: '以 3.5%（警戒）与 5.0%（高压）实测压力线替代全样本挤压坐标线的做法；当压力线超出当前缩放视窗时自动显示离屏指向胶囊。',
              },
              {
                label: '联储 H.4.1 双轴独立分项',
                detail: '左轴展示 WALCL 与 WRESBAL，右轴独立展示 TGA 与 ON RRP，可切换 13 周边际增量 Δ13W ($B)，严禁加减合成净流动性。',
              },
            ]}
          />
        </div>
        <div className="flex items-center gap-2">
          <span className="text-secondary">时间跨度</span>
          <Segmented ariaLabel="宏观图表时间跨度" value={range} options={RANGE_OPTIONS} onChange={setRange} size="xs" />
        </div>
      </section>

      {macroQuery.isPending ? (
        <PageSkeleton />
      ) : macroQuery.isError ? (
        <section aria-label="宏观图表异常" className="rounded-lg border border-rose-500/30 bg-rose-500/12 p-4 text-table text-neg">
          {macroQuery.error.message}
        </section>
      ) : !data || !computed ? (
        <section aria-label="宏观图表空态" className="tb-plate p-6 text-center text-table text-secondary">
          <p className="font-medium text-primary">暂无多年度宏观图表数据</p>
          <p className="mt-1 text-xs text-muted">请先完成本地宏观与日线数据同步后查看跨周期联动走势。</p>
        </section>
      ) : (
        <section aria-label="多年度宏观联动图表组" className="grid gap-4 lg:grid-cols-2">
          {/* Chart 1: SPX + 200DMA + Pressure Zones */}
          <TelemetryPlate
            title="SPX 价格、200DMA 与宏观压力区"
            subtitle={`玫瑰色高压 / 琥珀色警戒 · 共 ${computed.pressureCount} 段`}
            verdictHeadline={computed.spxHeadline}
            verdictTone={computed.vsSma != null && computed.vsSma < 0 ? 'warn' : 'info'}
            explainerTitle="SPX 与宏观压力区 · 怎么看"
            explainerSteps={[
              '蓝线为标普 500 指数，琥珀虚线为 200 日均线（长期牛熊分水岭），可按需切换对数（Log）或线性坐标。',
              '玫瑰色垂直阴影对应多维度同步高压压力区，淡琥珀色阴影对应警戒过渡区，直观展示风险聚集时的回撤节奏。',
              '移动鼠标可在四张宏观图表之间同步十字光标，对比同一历史日期的曲线斜率、信用利差与联储分项。',
            ]}
            chartFocus={{
              chartId: 'macro-spx-regime',
              title: 'SPX 价格、200DMA 与宏观压力区',
              summaryMetrics: { range, spx: computed.lastSpx, pressure_zones: computed.pressureCount },
            }}
            actions={
              <div className="flex items-center gap-1.5">
                <ToggleChip active={showPressureZones} onClick={() => setShowPressureZones((v) => !v)} tone="neg">
                  压力区阴影 {showPressureZones ? '开' : '关'}
                </ToggleChip>
                <Segmented ariaLabel="SPX 纵轴尺度" value={spxScale} options={SCALE_OPTIONS} onChange={setSpxScale} size="xs" />
              </div>
            }
          >
            <LightweightChartWrapper
              series={computed.spxSeries}
              height={272}
              priceScaleMode={spxScale}
              zones={computed.spxZones}
              externalCrosshairTime={hoveredTime}
              onCrosshairTimeChange={(t) => handleCrosshairFromPane('spx', t)}
              onChartReady={(h) => handleChartReady('spx', h)}
              emptyMessage="暂无 SPX 历史序列"
              testId="macro-spx-regime-chart"
            />
          </TelemetryPlate>

          {/* Chart 2: Yield Curve & Term Spreads */}
          <TelemetryPlate
            title="美债收益率曲线与期限利差"
            subtitle={
              ycRegime ? (
                <StatusBadge tone={ycRegime.tone}>{ycRegime.label_zh}</StatusBadge>
              ) : (
                '2s10s / 3m10s 期限利差与 3M–30Y 曲线'
              )
            }
            verdictHeadline={computed.ycHeadline}
            verdictTone={ycRegime?.tone ?? (isNum(computed.last2s10s) && computed.last2s10s < 0 ? 'neg' : 'pos')}
            stressed={ycRegime?.regime === 'inverted' || ycRegime?.regime === 'bear_steepener'}
            explainerTitle="美债曲线形态 · 怎么看"
            explainerSteps={[
              '牛陡（短端更快下行）：通常定价降息周期开启或避险买盘；熊陡（长端更快上行）：定价通胀黏性或财政期限溢价抬升。',
              '2s10s 低于 0% 自动以玫瑰色基线标示倒挂区，历史上深度倒挂后的「解倒挂牛陡」常伴随经济放缓窗口。',
              '点击右上角可切换至 3M–30Y 曲线形态视图，直观对比今日、1 月前与 1 年前整条收益率曲线的平移与扭转。',
            ]}
            chartFocus={{
              chartId: 'macro-yield-curve',
              title: '美债收益率曲线与期限利差',
              summaryMetrics: {
                range,
                regime: ycRegime?.label_zh ?? null,
                spread_2s10s_pct: computed.last2s10s,
              },
            }}
            actions={
              <Segmented ariaLabel="美债视图切换" value={yieldView} options={YIELD_OPTIONS} onChange={setYieldView} size="xs" />
            }
          >
            {yieldView === 'shape' ? (
              <div data-testid="macro-yield-shape-chart" className="rounded-md border border-border bg-canvas">
                {computed.hasCurve ? (
                  <TermCurveSvg
                    xLabels={computed.ycModel.tenors}
                    curves={computed.yieldCurves}
                    height={272}
                    ariaLabel="美债收益率曲线对比图"
                    ySuffix="%"
                  />
                ) : (
                  <div className="flex h-[272px] items-center justify-center text-xs text-muted">暂无收益率曲线节点</div>
                )}
              </div>
            ) : (
              <LightweightChartWrapper
                series={computed.spreadSeries}
                height={272}
                priceLines={[{ price: 0, color: CHART_COLORS.neg, title: '0% 倒挂线', lineStyle: 'dashed' }]}
                externalCrosshairTime={hoveredTime}
                onCrosshairTimeChange={(t) => handleCrosshairFromPane('yield', t)}
                onChartReady={(h) => handleChartReady('yield', h)}
                emptyMessage="暂无期限利差序列"
                testId="macro-yield-spread-chart"
              />
            )}
          </TelemetryPlate>

          {/* Chart 3: Credit Spreads (Institutional Stress Bands + Offscreen Directional Pills + 40Y BAA10Y) */}
          <TelemetryPlate
            title="信用利差（HY_OAS & BAA10Y）"
            subtitle={
              <span className="inline-flex flex-wrap items-center gap-2">
                {data.hy_oas_start_date && <span className="font-mono">HY_OAS 样本自 {data.hy_oas_start_date}</span>}
                {baa40y && isNum(baa40y.p50) && (
                  <StatusBadge tone="info" title={`穆迪 BAA10Y 长历史扩展分位（自 ${baa40y.start_date ?? '1986'}，N=${baa40y.obs_count}）`}>
                    BAA10Y 40Y · P20 {isNum(baa40y.p20) ? `${baa40y.p20.toFixed(2)}%` : '—'} / P50 {baa40y.p50.toFixed(2)}% / P80 {isNum(baa40y.p80) ? `${baa40y.p80.toFixed(2)}%` : '—'}
                  </StatusBadge>
                )}
              </span>
            }
            verdictHeadline={computed.creditHeadline}
            verdictTone={computed.creditTone}
            stressed={isNum(computed.lastHy) && computed.lastHy >= 5.0}
            explainerTitle="信用利差 · 怎么看"
            explainerSteps={[
              '高收益债利差（HY_OAS）反映低评级企业再融资风险溢价：3.5% 为机构警戒线，5.0% 为高压信用收缩线。',
              '为防止高阈值挤压正常区间的纵轴曲线，超出当前缩放视野的阈值会自动以右上角离屏指向胶囊标出，曲线细节保持清晰。',
              '穆迪投资级利差 BAA10Y 拥有 40 年长历史样本（自 1986），用来弥补 HY_OAS 较短样本的跨年代视角。',
            ]}
            chartFocus={{
              chartId: 'macro-credit-spreads',
              title: '信用利差（HY_OAS & BAA10Y）',
              summaryMetrics: {
                range,
                hy_oas: computed.lastHy,
                baa10y: computed.lastBaa,
                hy_oas_start_date: data.hy_oas_start_date ?? null,
              },
            }}
          >
            <div className="relative">
              <LightweightChartWrapper
                series={computed.creditSeries}
                height={272}
                thresholds={computed.creditThresholds}
                externalCrosshairTime={hoveredTime}
                onCrosshairTimeChange={(t) => handleCrosshairFromPane('credit', t)}
                onChartReady={(h) => handleChartReady('credit', h)}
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
          </TelemetryPlate>

          {/* Chart 4: Fed H.4.1 Dual-Axis Split + 13W Marginal Delta ($B) */}
          <TelemetryPlate
            title="联储 H.4.1 资产负债表独立分项 ($T)"
            subtitle={
              computed.effectiveFedMode === 'delta13w'
                ? '13 周独立边际变动 ($B) · 周五可用因果对齐'
                : '左轴 WALCL+WRESBAL ($T) · 右轴 TGA+ON RRP ($T)'
            }
            verdictHeadline={computed.fedHeadline}
            verdictTone="info"
            explainerTitle="联储资产负债表分项 · 怎么看"
            explainerSteps={[
              '采用双纵轴独立拆分：左轴承载大尺度的总资产（WALCL）与银行准备金（WRESBAL），右轴承载财政部账户（TGA）与 ON RRP，彻底避免小尺度曲线被压成水平死线。',
              '点击「Δ13W ($B)」可切换查看过去 13 周各分项的独立边际增减量，直接识别是准备金缩水、TGA 抽水还是 RRP 释放。',
              '严格遵守因果与诚实口径：四项数据保持独立展示，严禁人为加减构造合成净流动性标量。',
            ]}
            chartFocus={{
              chartId: 'macro-fed-bs',
              title: '联储 H.4.1 资产负债表独立分项',
              summaryMetrics: {
                range,
                mode: computed.effectiveFedMode,
                walcl_t: computed.lastWalcl,
                wresbal_t: computed.lastWresbal,
                tga_t: computed.lastTga,
                rrp_t: computed.lastRrp,
              },
            }}
            actions={
              <div className="flex flex-wrap items-center gap-2">
                <StatusBadge tone="neutral">严禁合成净流动性</StatusBadge>
                {computed.hasDelta13w && (
                  <Segmented
                    ariaLabel="联储分项视角"
                    value={computed.effectiveFedMode}
                    options={FED_MODE_OPTIONS}
                    onChange={setFedMode}
                    size="xs"
                  />
                )}
              </div>
            }
          >
            <LightweightChartWrapper
              series={computed.fedSeries}
              height={272}
              leftAxisVisible={computed.effectiveFedMode === 'levels'}
              priceLines={
                computed.effectiveFedMode === 'delta13w'
                  ? [{ price: 0, color: '#64748B', title: '$0B', lineStyle: 'dashed' }]
                  : undefined
              }
              externalCrosshairTime={hoveredTime}
              onCrosshairTimeChange={(t) => handleCrosshairFromPane('fed', t)}
              onChartReady={(h) => handleChartReady('fed', h)}
              emptyMessage="暂无联储 H.4.1 分项序列"
              testId="macro-fed-bs-chart"
            />
          </TelemetryPlate>
        </section>
      )}

      {/* Plumbing Flow Topology & Detail Disclosure */}
      <div id="plumbing" className="flex flex-col gap-5">
        <MacroPlumbingFlow macroData={data} marketData={marketData} plumbingPanel={plumbing} />
        {plumbing && (
          <Disclosure
            ariaLabel="联储资金管道与杠杆明细"
            label="流动性与隔夜融资管道明细"
            defaultOpen={wantPlumbing}
            summary={`SOFR−IORB 5d ${plumbing.summary.sofr_iorb_5d_median_bp != null ? `${plumbing.summary.sofr_iorb_5d_median_bp > 0 ? '+' : ''}${plumbing.summary.sofr_iorb_5d_median_bp.toFixed(1)}bp` : '—'} · 准备金 ${plumbing.summary.reserves_tn != null ? `$${plumbing.summary.reserves_tn.toFixed(2)}T` : '—'} · ON RRP ${plumbing.summary.rrp_buffer_bn != null ? `$${plumbing.summary.rrp_buffer_bn.toFixed(1)}B` : '—'}`}
            badge={
              <StatusBadge tone={FUNDING_STATE_STYLE[plumbing.summary.funding_state].tone}>
                {FUNDING_STATE_STYLE[plumbing.summary.funding_state].shortLabel}
              </StatusBadge>
            }
          >
            <div className="p-4">
              <PlumbingPanel data={plumbing} range={range} embeddedInDisclosure />
            </div>
          </Disclosure>
        )}
      </div>
    </div>
  )
}
