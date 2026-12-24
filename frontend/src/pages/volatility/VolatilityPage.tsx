import { useQuery } from '@tanstack/react-query'
import { Fragment, useMemo, useState } from 'react'
import {
  type CreditLiquidityCard,
  type GexSlot,
  type IvPoint,
  type StatusResponse,
  statusQuery,
  type VolatilityScreen,
  volatilityQuery,
  type VrpPointModel,
} from '@/api/queries'
import { type AiChartFocus, useReportAiContext } from '@/components/AiWorkspaceContext'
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
  type SegmentedOption,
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
import { OptionsStructureCard } from './OptionsStructureCard'

type VolStageTab = 'vrp' | 'gex' | 'term'

const VOL_STAGE_OPTIONS: readonly SegmentedOption<VolStageTab>[] = [
  { value: 'vrp', label: 'VRP 恐慌溢价' },
  { value: 'gex', label: 'SPX 历史 GEX' },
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
const pctP = (v: number | null | undefined) => (isNum(v) ? `P${Math.round(v)}` : '—')

const GEX_ZERO_PRICE_LINES: readonly ChartPriceLine[] = [
  { price: 0, color: 'rgba(180, 83, 9, 0.45)', lineStyle: 'dashed', title: '0' },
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

const VRP_EXPLAINER: readonly string[] = [
  'VRP（波动率风险溢价）= VIX（30日隐含波动）− RV20（20日年化已实现波动），绿柱代表期权定价包含正恐慌溢价。',
  '当红柱出现且背景亮起玫瑰阴影时，说明实际波动已反超隐含波动（VRP 倒挂），市场进入剧烈震荡或被迫去杠杆阶段。',
  '顶部同步显示 VIX/VIX3M 2 日滞回解锁进度（0/2、1/2、2/2）：触发倒挂后必须连续 2 个交易日回落至 <0.95 升水才算解除节流。',
]

const TERM_CURVE_EXPLAINER: readonly string[] = [
  '正常市况下远期波动高于近期（Contango 向上倾斜）；当近端 VIX9D/VIX 急升反超 VIX3M/VIX6M 时，曲线转为倒挂（Backwardation）。',
  '虚线与点线分别对比 1 周前与 1 月前曲线形态，直观呈现整条波动率期限结构的上移或近端陡峭化。',
  '下方独立列出 VXN（纳指100 隐含波动）与 SKEW（虚值看跌尾部左偏定价），辅助判断科技成长与极端尾部对冲需求。',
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
      fill: activeKind === 'inverted' ? 'rgba(190, 18, 60, 0.085)' : 'rgba(180, 83, 9, 0.065)',
      label: activeKind === 'inverted' ? 'VRP 倒挂' : '恐慌溢价高位',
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

export function VolatilityPage({ embedded = false }: { embedded?: boolean } = {}) {
  const query = useQuery(volatilityQuery)
  const status = useQuery(statusQuery)
  const [rawRange, setRange] = useLocalStorageState<ChartRange>(CHART_RANGE_STORAGE_KEY, '6M')
  const range: ChartRange = rawRange === '3M' || rawRange === '6M' || rawRange === '1Y' ? rawRange : '6M'
  const [stageTab, setStageTab] = useState<VolStageTab>('vrp')

  useReportAiContext({
    page: embedded ? 'market' : 'volatility',
    subTab: embedded ? `options:${stageTab}` : stageTab,
    timeRange: range,
  })

  const data = query.data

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
                  color: p.vrp >= 0 ? 'rgba(4, 120, 87, 0.44)' : 'rgba(190, 18, 60, 0.50)',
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
            color: p.value >= 0 ? 'rgba(4, 120, 87, 0.68)' : 'rgba(190, 18, 60, 0.72)',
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

  const stageMeta: {
    ariaLabel: string
    title: string
    subtitle: string
    verdictHeadline: string
    verdictTone: ObsidianBadgeTone
    stressed: boolean
    explainerTitle: string
    explainerSteps: readonly string[]
    chartFocus: AiChartFocus
  } =
    stageTab === 'gex'
      ? {
          ariaLabel: 'SPX 日频做市商 Gamma 敞口（GEX）与 0 轴分界',
          title: 'SPX 日频做市商 Gamma 敞口（GEX）与 0 轴分界',
          subtitle: gexAvailable ? `截至 ${gex.as_of ?? '—'} · 区间 ${range}` : `暂不可用 · 区间 ${range}`,
          verdictHeadline: gexAvailable
            ? `${gexMeta.headline}（${fmtSignedBn(gex.value)}）`
            : '当前未接入 SPX GEX 序列',
          verdictTone: gexAvailable ? gexMeta.badgeTone : ('neutral' as ObsidianBadgeTone),
          stressed: gexAvailable && gexRegimeKey === 'negative_amplifying',
          explainerTitle: 'SPX 日频做市商 Gamma 敞口（GEX） · 怎么看',
          explainerSteps: GEX_EXPLAINER,
          chartFocus: {
            chartId: 'volatility-spx-gex',
            title: 'SPX 日频做市商 Gamma 敞口（GEX）',
            summaryMetrics: {
              range,
              gex_bn: gex?.value ?? null,
              change_1d_bn: gex?.change_1d ?? null,
              regime: gexRegimeKey,
              pct_1y: gex?.pct_1y ?? null,
              pct_5y: gex?.pct_5y ?? null,
              dix_pct: gex?.dix_pct ?? null,
            },
          },
        }
      : stageTab === 'term'
        ? {
            ariaLabel: '期权 IV 期限曲线',
            title: 'CBOE VIX 期限结构（VIX9D → VIX6M）',
            subtitle: style.label,
            verdictHeadline: data.iv_curve.regime_note,
            verdictTone: (data.iv_curve.regime === 'backwardation' ? 'neg' : data.iv_curve.regime === 'flat' ? 'warn' : data.iv_curve.regime === 'contango' ? 'pos' : 'neutral') as ObsidianBadgeTone,
            stressed: data.iv_curve.regime === 'backwardation',
            explainerTitle: 'CBOE VIX 期限结构 · 怎么看',
            explainerSteps: TERM_CURVE_EXPLAINER,
            chartFocus: {
              chartId: 'volatility-iv-term-curve',
              title: 'CBOE VIX 期限结构（VIX9D → VIX6M）',
              summaryMetrics: {
                vix9d: byKey.VIX9D?.value ?? null,
                vix: byKey.VIX?.value ?? null,
                vix3m: byKey.VIX3M?.value ?? null,
                vix6m: byKey.VIX6M?.value ?? null,
                regime: data.iv_curve.regime,
              },
            },
          }
        : {
            ariaLabel: 'VRP 恐慌溢价主图',
            title: 'VIX vs RV20 (VRP 恐慌溢价)',
            subtitle: `截至 ${data.as_of ?? '—'} · 区间 ${range}`,
            verdictHeadline: vrpHeadline,
            verdictTone: vrpTone,
            stressed: latestVrp != null && latestVrp < 0,
            explainerTitle: 'VIX vs RV20 (VRP) · 怎么看',
            explainerSteps: VRP_EXPLAINER,
            chartFocus: {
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
            },
          }

  const content = (
    <div className={cn('flex flex-col gap-4', !embedded && 'mx-auto max-w-[1320px] px-5 py-5 sm:px-8')}>
      <section
        aria-label="波动顶部"
        className={cn(
          'tb-plate flex flex-col gap-3 px-5 py-3.5 text-xs',
          isHeaderStressed && 'tb-glow-stress',
        )}
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2.5">
            <Heading className="tb-hero-metallic text-heading font-semibold tracking-tight">波动、信用与期权 IV 曲线</Heading>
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
          className="grid grid-cols-1 gap-3 border-t border-border pt-3 sm:grid-cols-3 tabular-nums"
        >
          <div
            aria-label="VIX1D ÷ VIX 事件溢价"
            data-elevated={isEventPremiumElevated ? 'true' : 'false'}
            title={`CBOE 1日隐含波动与30日VIX比值（≥1.05× 代表近期事件溢价抬升） · 利差 ${fmtFixed(data.vix1d_vix_ratio?.spread, 2, true)} · 1Y ${pctP(data.vix1d_vix_ratio?.pct_1y)} · 截至 ${data.vix1d_vix_ratio?.as_of ?? data.vix1d?.as_of ?? '—'}`}
            className={cn(
              'tb-porcelain flex flex-col gap-1 px-4 py-2.5',
              isEventPremiumElevated && 'border-l-2 border-l-amber-600 bg-amber-50/75',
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
            <div className="flex items-center gap-1.5 text-xs tracking-[0.04em] text-muted">
              <span className="font-mono font-medium">VIX1D ÷ VIX</span>
              <span>事件溢价</span>
            </div>
          </div>

          <div
            aria-label="VVIX 波中波分位"
            title={`CBOE VVIX（VIX 隐含波动率之波动率） · 1日 ${fmtFixed(data.vvix?.change_1d, 2, true)} · 截至 ${data.vvix?.as_of ?? '—'}`}
            className="tb-porcelain flex flex-col gap-1 px-4 py-2.5"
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
            <div className="flex items-center gap-1.5 text-xs tracking-[0.04em] text-muted">
              <span className="font-mono font-medium">VVIX</span>
              <span>波中波分位</span>
            </div>
          </div>

          <div
            aria-label="SPX / NDX 周度 ±1σ 隐含离散度"
            title="基于 VIX / VXN ÷ √52 估算的风险中性周度 ±1σ 隐含离散度（波动标尺，非支撑阻力）"
            className="tb-porcelain flex flex-col gap-1 px-4 py-2.5"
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
            <div className="flex items-center gap-1.5 text-xs tracking-[0.04em] text-muted">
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

      {/* 8/4 Split-Pane Options Terminal */}
      <div className="grid grid-cols-1 items-start gap-4 lg:grid-cols-12">
        <div data-testid="vol-chart-stage" className="flex flex-col gap-3 lg:col-span-8">
          <TelemetryPlate
            ariaLabel={stageMeta.ariaLabel}
            title={stageMeta.title}
            subtitle={stageMeta.subtitle}
            verdictHeadline={stageMeta.verdictHeadline}
            verdictTone={stageMeta.verdictTone}
            stressed={stageMeta.stressed}
            explainerTitle={stageMeta.explainerTitle}
            explainerSteps={stageMeta.explainerSteps}
            chartFocus={stageMeta.chartFocus}
            actions={
              <Segmented
                ariaLabel="期权主图视角切换"
                value={stageTab}
                options={VOL_STAGE_OPTIONS}
                onChange={setStageTab}
                size="xs"
              />
            }
          >
            <div className="tb-porcelain flex flex-col gap-3 p-3.5">
              {stageTab === 'vrp' && (
                <LightweightChartWrapper
                  frameless
                  series={heroSeries}
                  height={336}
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
              )}

              {stageTab === 'gex' && (
                hasGexChart && gex ? (
                  <>
                    <LightweightChartWrapper
                      frameless
                      series={gexSeries}
                      height={316}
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
                    <p className="border-t border-border pt-2 text-xs text-muted">
                      EOD OI 假设口径 · 仅作波动体制参考，非支撑阻力 · 来源 SqueezeMetrics · 截至 {gex.as_of ?? '—'}
                    </p>
                  </>
                ) : (
                  <div
                    data-testid="spx-gex-empty"
                    className="flex h-[316px] flex-col items-center justify-center gap-1.5 text-center text-xs text-muted"
                  >
                    <p className="font-medium text-secondary">暂无 SqueezeMetrics GEX 历史序列</p>
                    <p>待本地 SPX EOD OI 数据同步后自动展示做市商净 Gamma 敞口。</p>
                  </div>
                )
              )}

              {stageTab === 'term' && (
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
                      height={252}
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
                          title={`利差 ${fmtFixed(r.spread, 2, true)} · 1Y分位 ${pct0(r.pct_1y)} · 5Y分位 ${pct0(r.pct_5y)} · 截至 ${r.as_of ?? '—'}`}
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
          </TelemetryPlate>
        </div>

        <aside className="lg:col-span-4">
          <OptionsStructureCard optionsStructure={data.options_structure} compact />
        </aside>
      </div>

      <Disclosure ariaLabel="CBOE IV 节点明细" label="CBOE IV 节点明细" summary={data.iv_curve.points.map((p) => `${p.key} ${p.value == null ? '—' : p.value.toFixed(1)}`).join(' · ') || '无节点数据'} badge={<span className="font-mono text-xs text-muted tabular-nums">{data.iv_curve.points.length} 节点</span>}>
        <div className="tb-porcelain m-3 overflow-hidden">
          <DataTable columns={IV_NODE_COLS} rows={data.iv_curve.points} getRowKey={(p) => p.key} stickyHeader={false} />
        </div>
      </Disclosure>

      {filteredCreditLiquidity.length > 0 && (
        <div id="credit">
          <Disclosure ariaLabel="信用与跨资产流动性折叠栏" label="信用、利率与跨资产流动性明细" summary={`共 ${filteredCreditLiquidity.length} 项独特序列 · 已剔除与宏观主视图重复项`} badge={<span className="font-mono text-xs text-muted tabular-nums">{filteredCreditLiquidity.length} 项</span>}>
            <div className="tb-porcelain m-3 overflow-hidden">
              <CreditLiquidityTable items={filteredCreditLiquidity} statusData={status.data} screenAsOf={data.as_of} />
            </div>
          </Disclosure>
        </div>
      )}
    </div>
  )

  return embedded ? content : <main className="tb-warroom-bg min-h-0 flex-1 overflow-y-auto overscroll-y-contain">{content}</main>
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
        <thead className="bg-elevated text-xs text-secondary">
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
                    'h-10 cursor-pointer border-b border-border last:border-b-0 transition-colors hover:bg-hover/60 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-info/50',
                    isStale && 'bg-elevated/60 text-muted',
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
                  <tr className="border-b border-border bg-elevated/50 text-xs text-secondary">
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
