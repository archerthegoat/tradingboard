import { useQuery } from '@tanstack/react-query'
import { Fragment, useEffect, useMemo, useState } from 'react'
import { useLocation } from 'react-router'
import {
  type CreditLiquidityCard,
  type ExpectedRangeHorizonModel,
  type ExpectedRangesPanelModel,
  type GexSlot,
  type IvPoint,
  type Prior1dCheckModel,
  type StatusResponse,
  statusQuery,
  type SymbolExpectedRangeModel,
  type VolatilityScreen,
  volatilityQuery,
  type VrpPointModel,
} from '@/api/queries'
import { useReportAiContext } from '@/components/AiWorkspaceContext'
import type { ShadedZone } from '@/components/charts/chartPrimitives'
import { CHART_COLORS } from '@/components/charts/chartTheme'
import { type ChartPriceLine, type ChartSeriesConfig, LightweightChartWrapper } from '@/components/charts/LightweightChartWrapper'
import {
  DataTable,
  type DataTableColumn,
  Disclosure,
  MethodologyPopover,
  type ObsidianBadgeTone,
  PageSkeleton,
  Segmented,
  StaleMark,
  StatusBadge,
  type StatusBadgeTone,
} from '@/components/Primitives'
import { TelemetryPlate } from '@/components/TelemetryPlate'
import { CHART_RANGE_OPTIONS, CHART_RANGE_STORAGE_KEY, type ChartRange, filterPointsByRange } from '@/lib/chartRange'
import { delta, reading } from '@/lib/format'
import { formatShortDate, resolveStaleStatus } from '@/lib/stale'
import { useLocalStorageState } from '@/lib/urlState'
import { cn } from '@/lib/utils'
import { fmtFixed, isNum } from '@/pages/market/marketFormat'
import { CollateralStateBadge, TermCurveSvg, VolTermHysteresisGauge } from '@/pages/market/marketUi'

const REGIME_STYLE: Record<VolatilityScreen['iv_curve']['regime'], { label: string; tone: StatusBadgeTone; stroke: string }> = {
  contango: { label: '正向（Contango）', tone: 'pos', stroke: CHART_COLORS.pos },
  flat: { label: '趋平（Flat）', tone: 'warn', stroke: CHART_COLORS.warn },
  backwardation: { label: '倒挂（Backwardation）', tone: 'neg', stroke: CHART_COLORS.neg },
  unknown: { label: '数据不足', tone: 'neutral', stroke: CHART_COLORS.benchB },
}
const TERM_NODES = ['VIX9D', 'VIX', 'VIX3M', 'VIX6M'] as const
const pct0 = (v: number | null | undefined) => (isNum(v) ? `${v.toFixed(0)}%` : '—')
const pctP = (v: number | null | undefined) => (isNum(v) ? `P${Math.round(v)}` : '—')

const GEX_ZERO_PRICE_LINES: readonly ChartPriceLine[] = [
  { price: 0, color: 'rgba(148, 163, 184, 0.5)', lineStyle: 'dashed', title: '0' },
]

const GEX_REGIME_META: Record<
  NonNullable<GexSlot['regime']>,
  { short: string; tone: StatusBadgeTone; badgeTone: ObsidianBadgeTone; headline: string }
> = {
  positive_dampening: {
    short: '正Gamma压波',
    tone: 'pos',
    badgeTone: 'pos',
    headline: '正 Gamma 区间：做市商高抛低吸倾向压制波动',
  },
  negative_amplifying: {
    short: '负Gamma放波',
    tone: 'neg',
    badgeTone: 'neg',
    headline: '负 Gamma 区间：做市商顺势对冲放大双向波动',
  },
  neutral: {
    short: 'Gamma Flip 临界区',
    tone: 'warn',
    badgeTone: 'warn',
    headline: 'Gamma Flip 临界区：正负对冲切换敏感，波动弹性抬升',
  },
  unavailable: {
    short: '暂不可用',
    tone: 'neutral',
    badgeTone: 'neutral',
    headline: 'SPX GEX 暂不可用',
  },
}

const GEX_EXPLAINER: readonly string[] = [
  'SqueezeMetrics GEX 衡量做市商净 Gamma 敞口（单位：$B / SPX 1% 变动），绿柱位于 0 轴上方表示做市商净正 Gamma（高抛低吸倾向压制日内波动），红柱位于 0 轴下方表示净负 Gamma（顺势对冲容易放大双向波动）。',
  '接近 0 轴（0 至 +$1B）视为 Gamma Flip 临界区；同步参考 DIX（暗池买压指数）与 1Y / 5Y 历史分位观察拥挤度变化。',
  '重要声明：该序列基于公开收盘持仓量（EOD OI）静态方向假设估算，仅作波动体制参考，绝非具体点位支撑或阻力墙。',
]

function fmtSignedBn(val: number | null | undefined, digits = 2): string {
  if (!isNum(val)) return '—'
  return `${val > 0 ? '+' : ''}${val.toFixed(digits)}B`
}

const EXPECTED_RANGE_HORIZON_OPTIONS: readonly { value: '1' | '5'; label: string }[] = [
  { value: '1', label: '1D（次日）' },
  { value: '5', label: '5D（周度）' },
]

const EXPECTED_RANGE_EXPLAINER: readonly string[] = [
  '以当前隐含波动（SPX/SPY 用 VIX，QQQ 用 VXN）除以 √252（1D）或 √52（5D）得到纯 IV ±1σ 离散度（虚线框）。',
  '当相同 GEX 体制下的历史因果样本 ≥ 60 时，以经验分位（16%/84% 与 |z| 的 90% 分位）叠加校准带与尾部带，并展示历史 1σ 落带率与样本量 n。',
  '昨日检验严格使用 t-1 收盘可见的数据计算区间，再用 t 日实际收盘与盘中高低客观复核；该标尺仅为统计学波动刻度，绝非支撑阻力墙或方向预测。',
]

const GEX_BAND_FILL: Record<NonNullable<GexSlot['regime']>, string> = {
  positive_dampening: 'border-pos/60 bg-pos/20',
  negative_amplifying: 'border-neg/60 bg-neg/20',
  neutral: 'border-warn/60 bg-warn/20',
  unavailable: 'border-info/55 bg-info/20',
}

const PRIOR_CHECK_META: Record<
  Prior1dCheckModel['status'],
  { label: string; tone: StatusBadgeTone }
> = {
  in_band: { label: '落在校准带内', tone: 'pos' },
  upper_exceed: { label: '向上越界', tone: 'warn' },
  lower_exceed: { label: '向下越界', tone: 'neg' },
}

const ALLOWED_RANGE_SYMBOLS = new Set(['SPX', 'SPY', 'QQQ'])
// Macro series whose canonical homes are /market?tab=macro (Compass, Yield Curve, Credit Spreads, Ribbon anchors).
const DUP_MACRO_CREDIT_KEYS = new Set([
  'HY_OAS',
  'DXY',
  'USDJPY',
  'US2Y',
  'US10Y',
  'US30Y',
  'CURVE_10Y_2Y',
  'GOLD',
])

function fmtRangePrice(val: number | null | undefined, symbol: string): string {
  if (!isNum(val)) return '—'
  const digits = symbol === 'SPX' ? 0 : 2
  return val.toLocaleString('en-US', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })
}

function fmtSignedSigma(val: number | null | undefined): string {
  if (!isNum(val)) return ''
  return `${val > 0 ? '+' : ''}${val.toFixed(2)}σ`
}

const VRP_EXPLAINER: readonly string[] = [
  'VRP（波动率风险溢价）= VIX（30日隐含波动）− RV20（20日年化已实现波动），绿柱代表期权定价包含正恐慌溢价。',
  '当红柱出现且背景亮起玫瑰阴影时，说明实际波动已反超隐含波动（VRP 倒挂），市场进入剧烈震荡或被迫去杠杆阶段。',
  '顶部同步显示 VIX/VIX3M 2 日滞回解锁进度（0/2、1/2、2/2）：触发倒挂后必须连续 2 个交易日回落至 <0.95 升水才算解除节流。',
]

const TERM_CURVE_EXPLAINER: readonly string[] = [
  '正常市况下远期波动高于近期（Contango 向上倾斜）；当近端 VIX9D/VIX 急升反超 VIX3M/VIX6M 时，曲线转为倒挂（Backwardation）。',
  '虚线与点线分别对比 1 周前与 1 月前曲线形态，直观呈现整条波动率期限结构的上移或近端陡峭化。',
  '右侧独立列出 VXN（纳指100 隐含波动）与 SKEW（虚值看跌尾部左偏定价），辅助判断科技成长与极端尾部对冲需求。',
]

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
      fill: activeKind === 'inverted' ? 'rgba(242, 130, 149, 0.10)' : 'rgba(240, 198, 123, 0.06)',
      label: activeKind === 'inverted' ? 'VRP 倒挂' : '恐慌溢价高位',
      labelColor: activeKind === 'inverted' ? 'rgba(242, 130, 149, 0.88)' : 'rgba(240, 198, 123, 0.84)',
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

export function VolatilityPage({ embedded = false }: { embedded?: boolean } = {}) {
  const location = useLocation()
  const query = useQuery(volatilityQuery)
  const status = useQuery(statusQuery)
  const [rawRange, setRange] = useLocalStorageState<ChartRange>(CHART_RANGE_STORAGE_KEY, '6M')
  const range: ChartRange = rawRange === '3M' || rawRange === '6M' || rawRange === '1Y' ? rawRange : '6M'

  useReportAiContext({
    page: embedded ? 'market' : 'volatility',
    subTab: embedded ? 'cross_asset:iv' : 'iv',
    timeRange: range,
  })

  const data = query.data

  useEffect(() => {
    if (location.hash === '#expected-ranges' && (data?.expected_ranges?.symbols?.length ?? 0) > 0) {
      document.getElementById('expected-ranges')?.scrollIntoView?.({ behavior: 'smooth', block: 'start' })
    }
  }, [data?.expected_ranges, location.hash, location.key])

  const { heroSeries, heroZones, hasVrpSeries, latestVrp, vrpAvg } = useMemo(() => {
    if (!data) {
      return { heroSeries: [] as ChartSeriesConfig[], heroZones: [] as ShadedZone[], hasVrpSeries: false, latestVrp: null as number | null, vrpAvg: null as number | null }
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
                  color: p.vrp >= 0 ? 'rgba(106, 229, 188, 0.44)' : 'rgba(242, 130, 149, 0.52)',
                }
              : { time: p.time },
          ),
          formatValue: (v) => `${v > 0 ? '+' : ''}${v.toFixed(2)}pt`,
        },
      ]
      return {
        heroSeries: series,
        heroZones: buildVrpZones(sliced),
        hasVrpSeries: true,
        latestVrp: latest,
        vrpAvg: avg,
      }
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
        ? [
            {
              id: 'vix',
              label: 'VIX (30日隐含)',
              kind: 'line' as const,
              color: CHART_COLORS.warn,
              glow: true,
              lineWidth: 2 as const,
              data: vixPts,
              formatValue: (v: number) => v.toFixed(2),
            },
          ]
        : []),
      ...(vix3mPts.length > 0
        ? [
            {
              id: 'vix3m',
              label: 'VIX3M (3个月)',
              kind: 'line' as const,
              color: CHART_COLORS.info,
              lineStyle: 'dashed' as const,
              lineWidth: 1 as const,
              data: vix3mPts,
              formatValue: (v: number) => v.toFixed(2),
            },
          ]
        : []),
    ]
    return {
      heroSeries: fallbackSeries,
      heroZones: [] as ShadedZone[],
      hasVrpSeries: false,
      latestVrp: null as number | null,
      vrpAvg: null as number | null,
    }
  }, [data, range])

  const { gexSeries, gexPointCount } = useMemo(() => {
    const rawHist = (data?.gex?.history ?? []).filter((p) => Boolean(p.date) && isNum(p.value))
    if (!data?.gex?.available || rawHist.length === 0) {
      return { gexSeries: [] as ChartSeriesConfig[], gexPointCount: 0 }
    }
    const sliced = filterPointsByRange(
      rawHist.map((p) => ({ time: p.date, value: p.value })),
      range,
    )
    return {
      gexPointCount: sliced.length,
      gexSeries: [
        {
          id: 'spx-gex',
          label: 'SPX GEX ($B/1%)',
          kind: 'histogram' as const,
          color: CHART_COLORS.pos,
          priceScaleId: 'right',
          data: sliced.map((p) => ({
            time: p.time,
            value: p.value,
            color: p.value >= 0 ? 'rgba(79, 216, 162, 0.72)' : 'rgba(242, 130, 149, 0.76)',
          })),
          formatValue: (v: number) => `${v > 0 ? '+' : ''}${v.toFixed(2)}B`,
        },
      ],
    }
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

  const vix1dRatio = isNum(data.vix1d_vix_ratio?.ratio) ? data.vix1d_vix_ratio.ratio : null
  const vix1dSpot = isNum(data.vix1d?.value) ? data.vix1d.value : null
  const isEventPremiumElevated = vix1dRatio != null && vix1dRatio >= 1.05
  const vvixVal = isNum(data.vvix?.value) ? data.vvix.value : null
  const vvixP1y = isNum(data.vvix?.pct_1y) ? data.vvix.pct_1y : null
  const vvixP5y = isNum(data.vvix?.pct_5y) ? data.vvix.pct_5y : null
  const spx1w = isNum(data.weekly_implied_move_pct?.spx_1w_pct) ? data.weekly_implied_move_pct.spx_1w_pct : null
  const ndx1w = isNum(data.weekly_implied_move_pct?.ndx_1w_pct) ? data.weekly_implied_move_pct.ndx_1w_pct : null
  const hasWeeklyMove = spx1w != null || ndx1w != null

  const vrpTone: ObsidianBadgeTone =
    latestVrp == null ? 'neutral' : latestVrp < 0 ? 'neg' : latestVrp >= 8 ? 'warn' : 'pos'
  const vrpHeadline =
    latestVrp != null
      ? latestVrp < 0
        ? `VRP 倒挂 (${latestVrp.toFixed(1)}pt)：实际已实现波动反超隐含波动，市场处于高震荡压力期`
        : latestVrp >= 8
          ? `VRP 恐慌溢价处于高位 (+${latestVrp.toFixed(1)}pt)：期权保护定价显著抬升${vrpAvg != null ? `（${range} 均值 ${vrpAvg > 0 ? '+' : ''}${vrpAvg.toFixed(1)}pt）` : ''}`
          : `VRP 维持温和正溢价 (+${latestVrp.toFixed(1)}pt)：隐含波动稳健高于已实现波动${vrpAvg != null ? `（${range} 均值 ${vrpAvg > 0 ? '+' : ''}${vrpAvg.toFixed(1)}pt）` : ''}`
      : data.iv_curve.regime_note

  const gex = data.gex
  const gexAvailable = Boolean(gex?.available) && isNum(gex?.value)
  const gexRegimeKey: NonNullable<GexSlot['regime']> = gex?.regime ?? (gexAvailable ? (gex.value! < 0 ? 'negative_amplifying' : gex.value! >= 1 ? 'positive_dampening' : 'neutral') : 'unavailable')
  const gexMeta = GEX_REGIME_META[gexRegimeKey]
  const gexPct1yText = isNum(gex?.pct_1y) ? ` (${pctP(gex.pct_1y)})` : ''
  const hasGexChart = gexAvailable && gexPointCount > 0

  const isHeaderStressed =
    data.iv_curve.regime === 'backwardation' ||
    data.vol_term_hysteresis?.throttle_active ||
    data.collateral_state?.state_code === 'state_2_centripetal'

  const hasV8Telemetry = !embedded && Boolean(data.vol_term_hysteresis || data.collateral_state)
  const filteredCreditLiquidity = data.credit_liquidity.filter((item) => !DUP_MACRO_CREDIT_KEYS.has(item.key))

  const content = (
    <div className={cn('flex flex-col gap-4', !embedded && 'mx-auto max-w-[1440px] p-4')}>
      <section
        aria-label="波动顶部"
        className={cn(
          'tb-plate flex flex-col gap-2.5 px-4 py-3 text-xs',
          isHeaderStressed && 'tb-glow-stress',
        )}
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2.5">
            <Heading className="text-heading font-semibold tracking-tight text-primary">波动、信用与期权 IV 曲线</Heading>
            <StatusBadge tone={style.tone}>{style.label}</StatusBadge>
            {impliedDailyMove != null && (
              <StatusBadge
                tone="info"
                title="Rule of 16：VIX ÷ 16 估算标普 500 单日 1σ 隐含振幅"
              >
                <span aria-label="日均隐含振幅">日均隐含振幅 ±{impliedDailyMove.toFixed(2)}%</span>
              </StatusBadge>
            )}
            {latestVrp != null && (
              <StatusBadge
                tone={latestVrp < 0 ? 'neg' : latestVrp >= 8 ? 'warn' : 'pos'}
                title="VRP = VIX − RV20；正值代表隐含波动高于已实现波动（恐慌溢价），负值代表实际波动倒挂"
              >
                VRP {latestVrp > 0 ? '+' : ''}{latestVrp.toFixed(1)}pt
              </StatusBadge>
            )}
            {gexAvailable && (
              <StatusBadge
                tone={gexMeta.tone}
                title={gex.note}
              >
                <span data-testid="volatility-spx-gex-pill" className="font-mono tabular-nums">
                  SPX GEX {fmtSignedBn(gex.value)} · {gexMeta.short}{gexPct1yText}
                </span>
              </StatusBadge>
            )}
            {gexAvailable && isNum(gex.dix_pct) && (
              <span
                data-testid="volatility-spx-dix-pill"
                title={`SqueezeMetrics 暗池买压指数（DIX） · 1Y ${pctP(gex.dix_pct_1y)} · 截至 ${gex.as_of ?? '—'}`}
                className="font-mono text-xs text-secondary tabular-nums"
              >
                DIX {gex.dix_pct.toFixed(1)}%
              </span>
            )}
            <span className="text-secondary">{data.iv_curve.regime_note}</span>
            <MethodologyPopover
              label="口径"
              title="VRP 恐慌溢价、日均隐含振幅与期限结构口径"
              align="start"
              items={[
                {
                  label: 'VRP 恐慌溢价',
                  detail: 'VRP = VIX（30日隐含波动）− RV20（20日年化已实现波动）。绿柱为正溢价，红柱与玫瑰阴影为实际波动反超隐含波动的倒挂区。',
                },
                {
                  label: '日均隐含振幅 (±VIX/16%)',
                  detail: '按年化 256 交易日平方根（√256 = 16）换算单日 1σ 隐含波动幅度，仅作客观风险尺度参照。',
                },
                {
                  label: 'CBOE 期限结构',
                  detail: `规则 ${data.volatility_version} · 截至 ${data.as_of ?? '—'}。期限曲线 1 周前 / 1 月前对比由 CBOE 节点差值口径反推。`,
                },
                {
                  label: '新鲜度与周度频次',
                  detail: '过期或隔离数据统一中性去饱和展示，周度序列不按日度滞后误判。',
                },
              ]}
            />
          </div>
          <div className="flex items-center gap-2">
            <span className="text-secondary">区间</span>
            <Segmented ariaLabel="波动图表区间" value={range} options={CHART_RANGE_OPTIONS} onChange={setRange} size="xs" />
          </div>
        </div>

        <div
          aria-label="近端事件波动与周度离散度"
          data-testid="v32-vol-telemetry-strip"
          className="grid grid-cols-1 gap-3 border-t border-white/[0.07] pt-3 sm:grid-cols-3 tabular-nums"
        >
          <div
            aria-label="VIX1D ÷ VIX 事件溢价"
            data-elevated={isEventPremiumElevated ? 'true' : 'false'}
            title={`CBOE 1日隐含波动与30日VIX比值（≥1.05× 代表近期事件溢价抬升） · 利差 ${fmtFixed(data.vix1d_vix_ratio?.spread, 2, true)} · 1Y ${pctP(data.vix1d_vix_ratio?.pct_1y)} · 截至 ${data.vix1d_vix_ratio?.as_of ?? data.vix1d?.as_of ?? '—'}`}
            className={cn(
              'tb-plate-hairline flex flex-col gap-1 px-4 py-3',
              isEventPremiumElevated && 'border-l-2 border-l-warn bg-warn/[0.04]',
            )}
          >
            <div className="flex items-baseline justify-between gap-2">
              <span
                className={cn(
                  'font-mono text-xl font-semibold leading-tight tabular-nums',
                  vix1dRatio == null ? 'text-muted' : isEventPremiumElevated ? 'text-warn' : 'text-primary',
                )}
              >
                {vix1dRatio != null ? `${vix1dRatio.toFixed(2)}×` : '—'}
              </span>
              {vix1dSpot != null && (
                <span className="font-mono text-xs text-secondary tabular-nums">VIX1D {vix1dSpot.toFixed(2)}</span>
              )}
            </div>
            <div className="flex items-center gap-1.5 text-xs uppercase tracking-[0.06em] text-muted">
              <span className="font-mono font-medium">VIX1D ÷ VIX</span>
              <span>事件溢价</span>
            </div>
          </div>

          <div
            aria-label="VVIX 波中波分位"
            title={`CBOE VVIX（VIX 隐含波动率之波动率） · 1日 ${fmtFixed(data.vvix?.change_1d, 2, true)} · 截至 ${data.vvix?.as_of ?? '—'}`}
            className="tb-plate-hairline flex flex-col gap-1 px-4 py-3"
          >
            <div className="flex items-baseline justify-between gap-2">
              <span className={cn('font-mono text-xl font-semibold leading-tight tabular-nums', vvixVal == null ? 'text-muted' : 'text-primary')}>
                {vvixVal != null ? vvixVal.toFixed(1) : '—'}
              </span>
              {(vvixP1y != null || vvixP5y != null) && (
                <span className="font-mono text-xs text-secondary tabular-nums">
                  1Y {pctP(vvixP1y)} · 5Y {pctP(vvixP5y)}
                </span>
              )}
            </div>
            <div className="flex items-center gap-1.5 text-xs uppercase tracking-[0.06em] text-muted">
              <span className="font-mono font-medium">VVIX</span>
              <span>波中波分位</span>
            </div>
          </div>

          <div
            aria-label="SPX / NDX 周度 ±1σ 隐含离散度"
            title="基于 VIX / VXN ÷ √52 估算的风险中性周度 ±1σ 隐含离散度（波动标尺，非支撑阻力）"
            className="tb-plate-hairline flex flex-col gap-1 px-4 py-3"
          >
            <div className="flex items-baseline justify-between gap-2 font-mono">
              {hasWeeklyMove ? (
                <>
                  <span className="text-xl font-semibold leading-tight text-primary tabular-nums">
                    SPX {spx1w != null ? `±${spx1w.toFixed(2)}%` : '—'}
                  </span>
                  <span aria-hidden="true" className="sr-only">
                    {' · '}
                  </span>
                  <span className="text-xs text-secondary tabular-nums">
                    NDX {ndx1w != null ? `±${ndx1w.toFixed(2)}%` : '—'}
                  </span>
                </>
              ) : (
                <span className="text-xl font-semibold leading-tight text-muted">—</span>
              )}
            </div>
            <div className="flex items-center gap-1.5 text-xs uppercase tracking-[0.06em] text-muted">
              <span className="font-medium">周度 ±1σ</span>
              <span>波动标尺，非支撑阻力</span>
            </div>
          </div>
        </div>

        {hasV8Telemetry && (
          <div
            aria-label="波动滞回与抵押品遥测条"
            className="flex flex-wrap items-center gap-2.5 border-t border-border pt-2.5"
          >
            {data.vol_term_hysteresis && <VolTermHysteresisGauge hysteresis={data.vol_term_hysteresis} />}
            {data.collateral_state && <CollateralStateBadge collateral={data.collateral_state} />}
          </div>
        )}
      </section>

      <TelemetryPlate
        ariaLabel="VRP 恐慌溢价主图"
        title="VIX vs RV20 (VRP 恐慌溢价)"
        subtitle={`截至 ${data.as_of ?? '—'} · 区间 ${range}`}
        verdictHeadline={vrpHeadline}
        verdictTone={vrpTone}
        stressed={latestVrp != null && latestVrp < 0}
        explainerTitle="VIX vs RV20 (VRP) · 怎么看"
        explainerSteps={VRP_EXPLAINER}
        chartFocus={{
          chartId: 'volatility-vrp-hero',
          title: 'VIX vs RV20 (VRP 恐慌溢价)',
          summaryMetrics: {
            range,
            vix: byKey.VIX?.value ?? null,
            vrp: latestVrp,
            implied_daily_move_pct: impliedDailyMove,
            term_state: data.vol_term_hysteresis?.term_state ?? data.iv_curve.regime,
            streak: data.vol_term_hysteresis?.streak_label ?? null,
          },
        }}
      >
        <LightweightChartWrapper
          frameless
          series={heroSeries}
          height={292}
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
      </TelemetryPlate>

      {hasGexChart && (
        <TelemetryPlate
          ariaLabel="SPX 日频做市商 Gamma 敞口（GEX）与 0 轴分界"
          title="SPX 日频做市商 Gamma 敞口（GEX）与 0 轴分界"
          subtitle={`截至 ${gex.as_of ?? '—'} · 区间 ${range}`}
          verdictHeadline={`${gexMeta.headline}（${fmtSignedBn(gex.value)}）`}
          verdictTone={gexMeta.badgeTone}
          stressed={gexRegimeKey === 'negative_amplifying'}
          explainerTitle="SPX 日频做市商 Gamma 敞口（GEX） · 怎么看"
          explainerSteps={GEX_EXPLAINER}
          chartFocus={{
            chartId: 'volatility-spx-gex',
            title: 'SPX 日频做市商 Gamma 敞口（GEX）',
            summaryMetrics: {
              range,
              gex_bn: gex.value ?? null,
              change_1d_bn: gex.change_1d ?? null,
              regime: gexRegimeKey,
              pct_1y: gex.pct_1y ?? null,
              pct_5y: gex.pct_5y ?? null,
              dix_pct: gex.dix_pct ?? null,
            },
          }}
        >
          <LightweightChartWrapper
            frameless
            series={gexSeries}
            height={224}
            priceLines={GEX_ZERO_PRICE_LINES}
            paneTitle="SPX Dealer Net GEX ($B / 1% 变动)"
            headerRight={
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1 font-mono text-xs text-secondary tabular-nums">
                <span>1D {fmtSignedBn(gex.change_1d)}</span>
                <span>1Y {pctP(gex.pct_1y)}</span>
                <span>5Y {pctP(gex.pct_5y)}</span>
                {isNum(gex.dix_pct) && (
                  <span>
                    DIX {gex.dix_pct.toFixed(1)}%
                    {isNum(gex.dix_pct_1y) ? ` (${pctP(gex.dix_pct_1y)})` : ''}
                  </span>
                )}
              </div>
            }
            emptyMessage="暂无 SqueezeMetrics GEX 历史序列"
            testId="spx-gex-chart"
          />
          <p className="border-t border-white/[0.07] px-6 py-2.5 text-xs text-muted">
            EOD OI 假设口径 · 仅作波动体制参考，非支撑阻力 · 来源 SqueezeMetrics · 截至 {gex.as_of ?? '—'}
          </p>
        </TelemetryPlate>
      )}

      {data.expected_ranges && (data.expected_ranges.symbols?.length ?? 0) > 0 && (
        <div id="expected-ranges" className="scroll-mt-16">
          <ExpectedRangesPanel panel={data.expected_ranges} fallbackAsOf={data.as_of} />
        </div>
      )}

      <div className="grid items-start gap-4 lg:grid-cols-12">
        <div id="iv" className="lg:col-span-7">
          <TelemetryPlate
            ariaLabel="期权 IV 期限曲线"
            title="CBOE VIX 期限结构（VIX9D → VIX6M）"
            subtitle={style.label}
            explainerTitle="CBOE VIX 期限结构 · 怎么看"
            explainerSteps={TERM_CURVE_EXPLAINER}
            chartFocus={{
              chartId: 'volatility-iv-term-curve',
              title: 'CBOE VIX 期限结构（VIX9D → VIX6M）',
              summaryMetrics: {
                vix9d: byKey.VIX9D?.value ?? null,
                vix: byKey.VIX?.value ?? null,
                vix3m: byKey.VIX3M?.value ?? null,
                vix6m: byKey.VIX6M?.value ?? null,
                regime: data.iv_curve.regime,
              },
            }}
            actions={
              <div className="flex flex-wrap items-center gap-3 text-xs text-secondary">
                <span className="inline-flex items-center gap-1.5">
                  <span aria-hidden="true" className="h-2 w-2 rounded-full" style={{ backgroundColor: style.stroke }} />
                  <span>今日</span>
                </span>
                {hasW1 && (
                  <span className="inline-flex items-center gap-1.5">
                    <span aria-hidden="true" className="h-2 w-2 rounded-full bg-slate-400" />
                    <span>1周前</span>
                  </span>
                )}
                {hasM1 && (
                  <span className="inline-flex items-center gap-1.5">
                    <span aria-hidden="true" className="h-2 w-2 rounded-full bg-slate-600" />
                    <span>1月前</span>
                  </span>
                )}
              </div>
            }
          >
            <div className="rounded-md border border-border bg-canvas">
              {todayVals.filter(isNum).length >= 2 ? (
                <TermCurveSvg
                  xLabels={TERM_NODES}
                  height={232}
                  ariaLabel="CBOE IV 期限结构图"
                  curves={[
                    ...(hasM1 ? [{ id: '1m', label: '1月前', values: m1Vals, color: '#4B586E', dashed: '2 3' }] : []),
                    ...(hasW1 ? [{ id: '1w', label: '1周前', values: w1Vals, color: '#94A3B8', dashed: '5 3' }] : []),
                    { id: 'today', label: '今日', values: todayVals, color: style.stroke, primary: true },
                  ]}
                />
              ) : (
                <p className="flex h-56 items-center justify-center text-xs text-muted">CBOE 期限节点数据不足</p>
              )}
            </div>
          </TelemetryPlate>
        </div>

        <div className="flex flex-col gap-3 lg:col-span-5">
          <div aria-label="期限比值判定" role="region" className="flex flex-col gap-2 text-xs tabular-nums">
            {data.iv_curve.ratios.map((r) => (
              <article
                key={r.key}
                aria-label={r.label}
                title={`利差 ${fmtFixed(r.spread, 2, true)} · 1Y分位 ${pct0(r.pct_1y)} · 5Y分位 ${pct0(r.pct_5y)} · 截至 ${r.as_of ?? '—'}`}
                className={cn(
                  'tb-plate-hairline flex items-center justify-between gap-2 px-3.5 py-2.5',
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

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            {([['VXN · 纳指100', byKey.VXN], ['SKEW · 尾部左偏', byKey.SKEW]] as const).map(([title, pt]) => (
              <article key={title} aria-label={pt?.key ?? title} className="tb-plate-hairline flex items-center justify-between gap-3 px-3.5 py-3 text-xs tabular-nums">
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

      <Disclosure ariaLabel="CBOE IV 节点明细" label="CBOE IV 节点明细" summary={data.iv_curve.points.map((p) => `${p.key} ${p.value == null ? '—' : p.value.toFixed(1)}`).join(' · ') || '无节点数据'} badge={<span className="font-mono text-xs text-muted tabular-nums">{data.iv_curve.points.length} 节点</span>}>
        <DataTable columns={IV_NODE_COLS} rows={data.iv_curve.points} getRowKey={(p) => p.key} stickyHeader={false} />
      </Disclosure>

      {filteredCreditLiquidity.length > 0 && (
        <div id="credit">
          <Disclosure ariaLabel="信用与跨资产流动性折叠栏" label="信用、利率与跨资产流动性明细" summary={`共 ${filteredCreditLiquidity.length} 项独特序列 · 已剔除与宏观主视图重复项`} badge={<span className="font-mono text-xs text-muted tabular-nums">{filteredCreditLiquidity.length} 项</span>}>
            <CreditLiquidityTable items={filteredCreditLiquidity} statusData={status.data} screenAsOf={data.as_of} />
          </Disclosure>
        </div>
      )}
    </div>
  )

  return embedded ? content : <main className="tb-warroom-bg min-h-0 flex-1 overflow-y-auto bg-canvas">{content}</main>
}

function ExpectedRangesPanel({
  panel,
  fallbackAsOf,
}: {
  panel: ExpectedRangesPanelModel
  fallbackAsOf: string | null
}) {
  const [horizonKey, setHorizonKey] = useState<'1' | '5'>('1')
  const visibleSymbols = (panel.symbols ?? []).filter((s) => ALLOWED_RANGE_SYMBOLS.has(s.symbol))
  if (visibleSymbols.length === 0) return null
  const targetDays = horizonKey === '5' ? 5 : 1
  const panelAsOf = visibleSymbols[0]?.as_of ?? fallbackAsOf ?? '—'

  return (
    <TelemetryPlate
      ariaLabel="核心指数预期波动区间（GEX 校准标尺）"
      title="核心指数预期波动区间（GEX 校准标尺）"
      subtitle={`截至 ${panelAsOf} · ${visibleSymbols.map((s) => s.symbol).join(' / ')}`}
      explainerTitle="核心指数预期波动区间 · 怎么看"
      explainerSteps={EXPECTED_RANGE_EXPLAINER}
      actions={
        <div data-testid="expected-range-horizon-toggle">
          <Segmented
            ariaLabel="预期波动区间周期切换"
            value={horizonKey}
            options={EXPECTED_RANGE_HORIZON_OPTIONS}
            onChange={setHorizonKey}
            size="xs"
          />
        </div>
      }
      chartFocus={{
        chartId: 'volatility-expected-ranges',
        title: '核心指数预期波动区间（GEX 校准标尺）',
        summaryMetrics: {
          horizon_days: targetDays,
          symbols: visibleSymbols.map((s) => s.symbol).join(','),
          as_of: panelAsOf,
        },
      }}
    >
      <div data-testid="expected-ranges-panel" className="flex flex-col gap-3">
        <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 text-xs text-muted">
          <span className="inline-flex items-center gap-1.5">
            <span aria-hidden="true" className="h-2.5 w-4 rounded-sm border border-dashed border-slate-400/80" />
            <span>纯 IV ±1σ</span>
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span aria-hidden="true" className="h-2.5 w-4 rounded-sm border border-pos/60 bg-pos/25" />
            <span>GEX 校准 68%</span>
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span aria-hidden="true" className="h-2.5 w-4 rounded-sm bg-white/[0.12]" />
            <span>90% 尾部带</span>
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span aria-hidden="true" className="h-3 w-0.5 bg-warn" />
            <span>EMA20</span>
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span aria-hidden="true" className="h-3 w-0.5 bg-accent-violet" />
            <span>200MA</span>
          </span>
        </div>

        <div className="flex flex-col gap-3">
          {visibleSymbols.map((item) => {
            const horizon =
              item.horizons.find((h) => h.horizon_days === targetDays) ?? item.horizons[0]
            if (!horizon) return null
            return (
              <ExpectedRangeRailCard key={item.symbol} item={item} horizon={horizon} />
            )
          })}
        </div>

        <p className="border-t border-white/[0.07] pt-3 text-xs text-muted">
          统计学波动标尺，非支撑阻力墙或方向预测；QQQ 沿用 SPX 净 Gamma 体制代理
        </p>
      </div>
    </TelemetryPlate>
  )
}

function ExpectedRangeRailCard({
  item,
  horizon,
}: {
  item: SymbolExpectedRangeModel
  horizon: ExpectedRangeHorizonModel
}) {
  const gexMeta = GEX_REGIME_META[item.gex_regime]
  const rawVals = [horizon.raw_1sigma.low, horizon.raw_1sigma.high, item.close]
  if (horizon.gex_band_68) {
    rawVals.push(horizon.gex_band_68.low, horizon.gex_band_68.high)
  }
  if (horizon.gex_tail_90) {
    rawVals.push(horizon.gex_tail_90.low, horizon.gex_tail_90.high)
  }
  const coreMin = Math.min(...rawVals)
  const coreMax = Math.max(...rawVals)
  const span = Math.max(coreMax - coreMin, item.close * 0.005)
  const pad = span * 0.08
  const scaleMin = coreMin - pad
  const scaleMax = coreMax + pad
  const scaleSpan = Math.max(scaleMax - scaleMin, 1e-6)
  const toPct = (v: number) => Math.max(0, Math.min(100, ((v - scaleMin) / scaleSpan) * 100))
  const tickInfo = (v: number) => ({
    pct: Math.max(1.5, Math.min(98.5, ((v - scaleMin) / scaleSpan) * 100)),
    clamped: v < scaleMin || v > scaleMax,
  })

  const rawLeft = toPct(horizon.raw_1sigma.low)
  const rawWidth = Math.max(toPct(horizon.raw_1sigma.high) - rawLeft, 1.5)
  const tailLeft = horizon.gex_tail_90 ? toPct(horizon.gex_tail_90.low) : 0
  const tailWidth = horizon.gex_tail_90
    ? Math.max(toPct(horizon.gex_tail_90.high) - tailLeft, 1.5)
    : 0
  const calLeft = horizon.gex_band_68 ? toPct(horizon.gex_band_68.low) : 0
  const calWidth = horizon.gex_band_68
    ? Math.max(toPct(horizon.gex_band_68.high) - calLeft, 1.5)
    : 0
  const closePct = toPct(item.close)
  const emaTick = isNum(item.anchors.ema20) ? tickInfo(item.anchors.ema20) : null
  const ma200Tick = isNum(item.anchors.ma200) ? tickInfo(item.anchors.ma200) : null

  const prior = item.prior_1d_check
  const priorMeta = prior ? PRIOR_CHECK_META[prior.status] : null
  const showEventChip =
    horizon.horizon_days === 1 &&
    Boolean(horizon.event_1d_iv_key) &&
    isNum(horizon.event_1d_sigma_pct)

  return (
    <article
      data-testid={`expected-range-card-${item.symbol}`}
      aria-label={`${item.symbol} ${horizon.label} 预期波动区间`}
      className="tb-plate-hairline flex flex-col gap-2.5 px-4 py-3 text-xs tabular-nums"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-mono text-table font-semibold text-primary">{item.symbol}</span>
          <span className="text-secondary">{item.label}</span>
          <span className="font-mono text-table font-semibold text-primary">
            {fmtRangePrice(item.close, item.symbol)}
          </span>
          <StatusBadge tone={gexMeta.tone} title={`GEX ${fmtSignedBn(item.gex_value_bn)} · 截至 ${item.gex_as_of ?? '—'}`}>
            {gexMeta.short}
          </StatusBadge>
          {item.gex_proxy && (
            <span className="rounded border border-white/[0.08] bg-white/[0.03] px-1.5 py-0.5 text-xs text-muted">
              代理 SPX GEX
            </span>
          )}
          {showEventChip && (
            <StatusBadge
              tone="info"
              title={`当日 ${horizon.event_1d_iv_key} ÷ √252 单日事件隐含离散度（不覆盖主 ${item.iv_key}）`}
            >
              {horizon.event_1d_iv_key} ±{horizon.event_1d_sigma_pct!.toFixed(2)}%
            </StatusBadge>
          )}
          {!horizon.calibrated && (
            <StatusBadge tone="warn">样本不足，纯 IV</StatusBadge>
          )}
        </div>
        {prior && priorMeta && (
          <StatusBadge
            tone={prior.band_source === 'gex_band_68' ? priorMeta.tone : prior.status === 'in_band' ? 'neutral' : priorMeta.tone}
            title={`昨日 ${prior.prior_as_of} ${prior.band_source === 'gex_band_68' ? '校准带' : '纯 IV ±1σ'} [${fmtRangePrice(prior.band_low, item.symbol)}, ${fmtRangePrice(prior.band_high, item.symbol)}] · 实际收盘 ${fmtRangePrice(prior.actual_close, item.symbol)}`}
          >
            <span data-testid={`expected-range-prior-${item.symbol}`} className="font-mono">
              昨日检验：{priorMeta.label}
              {isNum(prior.realized_z) ? ` ${fmtSignedSigma(prior.realized_z)}` : ''}
            </span>
          </StatusBadge>
        )}
      </div>

      <div
        role="img"
        aria-label={`${item.symbol} ${horizon.label} 波动标尺：纯 IV [${fmtRangePrice(horizon.raw_1sigma.low, item.symbol)}, ${fmtRangePrice(horizon.raw_1sigma.high, item.symbol)}]`}
        className="relative h-8 w-full overflow-hidden rounded-md border border-white/[0.07] bg-white/[0.02]"
      >
        {horizon.calibrated && horizon.gex_tail_90 && (
          <div
            title={`90% 尾部带 [${fmtRangePrice(horizon.gex_tail_90.low, item.symbol)}, ${fmtRangePrice(horizon.gex_tail_90.high, item.symbol)}]`}
            className="absolute top-1.5 bottom-1.5 rounded-sm bg-white/[0.10]"
            style={{ left: `${tailLeft}%`, width: `${tailWidth}%` }}
          />
        )}
        <div
          title={`纯 IV ±1σ [${fmtRangePrice(horizon.raw_1sigma.low, item.symbol)}, ${fmtRangePrice(horizon.raw_1sigma.high, item.symbol)}] (±${horizon.raw_sigma_pct.toFixed(2)}%)`}
          className="absolute top-1 bottom-1 rounded-sm border border-dashed border-slate-400/75"
          style={{ left: `${rawLeft}%`, width: `${rawWidth}%` }}
        />
        {horizon.calibrated && horizon.gex_band_68 && (
          <div
            title={`GEX 校准 68% [${fmtRangePrice(horizon.gex_band_68.low, item.symbol)}, ${fmtRangePrice(horizon.gex_band_68.high, item.symbol)}]`}
            className={cn(
              'absolute top-2 bottom-2 rounded-sm border',
              GEX_BAND_FILL[item.gex_regime],
            )}
            style={{ left: `${calLeft}%`, width: `${calWidth}%` }}
          />
        )}
        {emaTick && (
          <div
            title={`EMA20 ${fmtRangePrice(item.anchors.ema20, item.symbol)}${emaTick.clamped ? '（超出当前标尺已贴边）' : ''}`}
            className="absolute top-0 bottom-0 w-0.5 bg-warn/85"
            style={{ left: `${emaTick.pct}%` }}
          />
        )}
        {ma200Tick && (
          <div
            title={`200MA ${fmtRangePrice(item.anchors.ma200, item.symbol)}${ma200Tick.clamped ? '（超出当前标尺已贴边）' : ''}`}
            className="absolute top-0 bottom-0 w-0.5 bg-accent-violet/85"
            style={{ left: `${ma200Tick.pct}%` }}
          />
        )}
        <div
          title={`最新收盘 ${fmtRangePrice(item.close, item.symbol)}`}
          className="absolute top-1/2 h-3 w-3 -translate-x-1/2 -translate-y-1/2 rounded-full bg-primary ring-2 ring-canvas"
          style={{ left: `${closePct}%` }}
        />
      </div>

      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1 text-xs">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 font-mono text-secondary">
          <span>
            纯IV [{fmtRangePrice(horizon.raw_1sigma.low, item.symbol)}, {fmtRangePrice(horizon.raw_1sigma.high, item.symbol)}] (±{horizon.raw_sigma_pct.toFixed(2)}%)
          </span>
          {horizon.calibrated && horizon.gex_band_68 && (
            <span className="text-primary">
              校准68% [{fmtRangePrice(horizon.gex_band_68.low, item.symbol)}, {fmtRangePrice(horizon.gex_band_68.high, item.symbol)}]
            </span>
          )}
          {horizon.calibrated && horizon.gex_tail_90 && (
            <span className="text-muted">
              尾部90% [{fmtRangePrice(horizon.gex_tail_90.low, item.symbol)}, {fmtRangePrice(horizon.gex_tail_90.high, item.symbol)}]
            </span>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 font-mono text-muted">
          {horizon.calibrated ? (
            <>
              <span>1σ 落带率 {isNum(horizon.hist_in_1sigma_pct) ? `${horizon.hist_in_1sigma_pct.toFixed(1)}%` : '—'}</span>
              <span>n={horizon.regime_obs_count}</span>
              <span>
                z_p68 {isNum(horizon.z_p68) ? horizon.z_p68.toFixed(2) : '—'} · z_p90 {isNum(horizon.z_p90) ? horizon.z_p90.toFixed(2) : '—'}
              </span>
            </>
          ) : (
            <span>
              n={horizon.regime_obs_count} · {horizon.calibration_note ?? '仅展示纯 IV ±1σ'}
            </span>
          )}
          {isNum(item.anchors.ema20) && <span>EMA20 {fmtRangePrice(item.anchors.ema20, item.symbol)}</span>}
          {isNum(item.anchors.ma200) && <span>200MA {fmtRangePrice(item.anchors.ma200, item.symbol)}</span>}
        </div>
      </div>
    </article>
  )
}

function formatCreditReading(item: CreditLiquidityCard): string {
  if (item.value == null) return '—'
  if (
    item.unit === '' &&
    (/COPPER|GOLD/i.test(item.key) || (Math.abs(item.value) > 0 && Math.abs(item.value) < 0.1))
  ) {
    return item.value.toFixed(4)
  }
  return reading(item.value, item.unit)
}

function CreditLiquidityTable({ items, statusData, screenAsOf }: { items: CreditLiquidityCard[]; statusData: StatusResponse | undefined; screenAsOf: string | null }) {
  const [expandedKey, setExpandedKey] = useState<string | null>(null)
  return (
    <section aria-label="信用与跨资产流动性" className="overflow-x-auto">
      <table className="w-full border-collapse text-table tabular-nums">
        <thead className="bg-surface text-xs text-secondary">
          <tr className="border-b border-border">
            <th className="h-9 px-3 text-left font-medium">名称</th>
            <th className="h-9 px-2.5 text-right font-medium">读数</th>
            <th className="h-9 px-2.5 text-right font-medium">1日</th>
            <th className="h-9 px-2.5 text-right font-medium">1周</th>
            <th className="h-9 px-2.5 text-right font-medium">1月</th>
            <th className="h-9 px-2.5 text-right font-medium">1Y 分位</th>
            <th className="h-9 px-3 text-right font-medium">截至</th>
          </tr>
        </thead>
        <tbody>
          {items.map((item) => {
            const sInfo = resolveStaleStatus(item.key, item.as_of, item.cadence, statusData, screenAsOf)
            const isStale = sInfo.stale
            const isWeekly = item.cadence === 'weekly'
            const isWeeklyLag = isWeekly && !isStale && Boolean(item.as_of && screenAsOf && item.as_of < screenAsOf)
            const isExpanded = expandedKey === item.key
            const toggleRow = () => setExpandedKey((p) => (p === item.key ? null : item.key))
            const cellCls = cn('px-2.5 py-2 text-right font-mono whitespace-nowrap', isStale ? 'text-muted' : 'text-secondary')
            return (
              <Fragment key={item.key}>
                <tr
                  aria-label={item.label}
                  data-key={item.key}
                  data-stale={isStale ? 'true' : 'false'}
                  tabIndex={0}
                  aria-expanded={isExpanded}
                  onClick={toggleRow}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' || e.key === ' ') {
                      e.preventDefault()
                      toggleRow()
                    }
                  }}
                  className={cn(
                    'h-10 cursor-pointer border-b border-border last:border-b-0 transition-colors hover:bg-hover/60 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-sky-400/60',
                    isStale && 'bg-canvas text-muted',
                  )}
                >
                  <td className="px-3 py-2 whitespace-nowrap">
                    <span className={cn('font-medium', isStale ? 'text-muted' : 'text-primary')}>{item.label}</span>
                    {isWeekly && <span className="ml-2 text-xs text-muted">周度</span>}
                  </td>
                  <td className={cn('px-2.5 py-2 text-right font-mono font-semibold whitespace-nowrap', isStale ? 'text-muted' : 'text-primary')}>
                    {formatCreditReading(item)}
                  </td>
                  <td className={cellCls}>{isWeekly ? '—' : delta(item.change_1d, item.change_mode, item.unit)}</td>
                  <td className={cellCls}>{delta(item.change_1w, item.change_mode, item.unit)}</td>
                  <td className={cellCls}>{delta(item.change_1m, item.change_mode, item.unit)}</td>
                  <td className={cellCls}>{pct0(item.pct_1y)}</td>
                  <td className="px-3 py-2 text-right whitespace-nowrap">
                    {isStale ? (
                      <StaleMark shortDate={sInfo.shortDate} state={sInfo.state === 'ok' ? 'stale' : sInfo.state} reason={sInfo.reason} />
                    ) : isWeeklyLag ? (
                      <span
                        title={`周度发布滞后 · 截至 ${item.as_of ?? '—'}（不按日度过期判定）`}
                        className="font-mono text-xs text-muted"
                      >
                        滞后 · {formatShortDate(item.as_of) ?? '—'}
                      </span>
                    ) : (
                      <span className="font-mono text-xs text-muted">{formatShortDate(item.as_of) ?? '—'}</span>
                    )}
                  </td>
                </tr>
                {isExpanded && (
                  <tr className="border-b border-border bg-canvas text-xs text-secondary">
                    <td colSpan={7} className="px-4 py-2">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span>来源：<span className="text-primary">{item.source}</span> · 频次：{isWeekly ? '周度（不参与日度过期判定）' : '日度'} · 截至：{item.as_of ?? '—'}</span>
                        {sInfo.reason && <span className="text-muted">{sInfo.reason}</span>}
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
