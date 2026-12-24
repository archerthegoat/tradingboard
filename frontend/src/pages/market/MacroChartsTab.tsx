import { useQuery } from '@tanstack/react-query'
import { Check, ChevronDown, ChevronRight, Minus, X } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { useLocation } from 'react-router'
import {
  type MacroChartsRange,
  macroChartsQuery,
  type MarketScreen,
  marketQuery,
  volatilityQuery,
} from '@/api/queries'
import { type AiChartFocus, useReportAiContext } from '@/components/AiWorkspaceContext'
import type { HorizontalThreshold, ShadedZone } from '@/components/charts/chartPrimitives'
import { CHART_COLORS } from '@/components/charts/chartTheme'
import {
  type ChartSeriesConfig,
  LightweightChartWrapper,
} from '@/components/charts/LightweightChartWrapper'
import {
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
import {
  type FedPivotsAndCarryModel,
  fmtSignedBn,
  FUNDING_STATE_STYLE,
  isNum,
  zipPoints,
} from './marketFormat'
import { TermCurveSvg } from './marketUi'

type MacroStageTab = 'spx' | 'rates' | 'credit' | 'fed'

const STAGE_OPTIONS: readonly SegmentedOption<MacroStageTab>[] = [
  { value: 'spx', label: 'SPX 体制' },
  { value: 'rates', label: '收益率曲线' },
  { value: 'credit', label: '信用利差' },
  { value: 'fed', label: '联储流动性' },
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

  const triggerRows: readonly { label: string; state: boolean | null | undefined }[] = [
    { label: '初请失业金 > 240k', state: pivots.claims_gt_240k },
    { label: '2s10s 倒挂', state: pivots.curve_2s10s_inverted },
    { label: 'SPX 破前低', state: pivots.spx_below_prior_swing_low },
  ]

  const dotCls = (tone: 'pos' | 'warn' | 'neg' | 'neutral' | 'info' | undefined) =>
    tone === 'neg' ? 'bg-neg' : tone === 'warn' ? 'bg-warn' : tone === 'pos' ? 'bg-pos' : tone === 'info' ? 'bg-info' : 'bg-slate-400'
  const textCls = (tone: 'pos' | 'warn' | 'neg' | 'neutral' | 'info' | undefined) =>
    tone === 'neg' ? 'text-neg' : tone === 'warn' ? 'text-warn' : tone === 'pos' ? 'text-pos' : tone === 'info' ? 'text-info' : 'text-secondary'

  return (
    <section
      aria-label="联储转向三触发器与日元套息监控"
      data-testid="fed-pivots-carry-strip"
      className={cn(
        'tb-plate grid grid-cols-1 divide-y divide-border overflow-hidden text-xs tabular-nums sm:grid-cols-2 lg:grid-cols-4 lg:divide-x lg:divide-y-0',
        anyStressed && 'tb-glow-stress',
      )}
    >
      <div
        aria-label="联储转向三触发器"
        title={pivots.summary_zh}
        className="flex min-w-0 flex-col gap-1 px-4 py-2.5"
      >
        <div className="flex items-center justify-between gap-2">
          <span className="font-medium text-secondary">联储转向三触发器</span>
          <span className={cn('inline-flex items-center gap-1.5 font-mono font-medium', pivots.triggered_count >= 2 ? 'text-neg' : pivots.triggered_count === 1 ? 'text-warn' : 'text-pos')}>
            <span aria-hidden="true" className={cn('h-1.5 w-1.5 rounded-full', pivots.triggered_count >= 2 ? 'bg-neg' : pivots.triggered_count === 1 ? 'bg-warn' : 'bg-pos')} />
            {pivots.triggered_count}/{pivots.available_count} 触发
          </span>
        </div>
        <div className="flex flex-wrap items-center gap-x-2.5 gap-y-0.5 text-muted">
          {triggerRows.map((row) => (
            <span key={row.label} className="inline-flex items-center gap-1">
              {row.state === true ? (
                <Check className="h-3 w-3 text-neg" aria-hidden="true" />
              ) : row.state === false ? (
                <X className="h-3 w-3 text-pos" aria-hidden="true" />
              ) : (
                <Minus className="h-3 w-3 text-muted" aria-hidden="true" />
              )}
              <span className={row.state === true ? 'text-primary' : undefined}>{row.label}</span>
              <span className="sr-only">{row.state === true ? '已触发' : row.state === false ? '未触发' : '暂缺'}</span>
            </span>
          ))}
        </div>
      </div>

      <div
        aria-label="RMP vs QE 曲线检验"
        title={rmp.explainer_zh}
        className="flex min-w-0 flex-col gap-1 px-4 py-2.5"
      >
        <div className="flex items-center justify-between gap-2">
          <span className="font-medium text-secondary">RMP vs QE</span>
          <span className={cn('inline-flex items-center gap-1.5 font-medium', textCls(rmp.tone))}>
            <span aria-hidden="true" className={cn('h-1.5 w-1.5 rounded-full', dotCls(rmp.tone))} />
            {rmp.label_zh}
          </span>
        </div>
        <div className="flex items-center gap-3 font-mono text-muted">
          <span>3M <strong className="font-medium text-primary">{isNum(rmp.us3m_chg_21d_bp) ? `${rmp.us3m_chg_21d_bp > 0 ? '+' : ''}${rmp.us3m_chg_21d_bp.toFixed(0)}bp` : '—'}</strong></span>
          <span>10Y <strong className="font-medium text-primary">{isNum(rmp.us10y_chg_21d_bp) ? `${rmp.us10y_chg_21d_bp > 0 ? '+' : ''}${rmp.us10y_chg_21d_bp.toFixed(0)}bp` : '—'}</strong></span>
        </div>
      </div>

      <div
        aria-label="油债增长担忧翻面"
        title={growth.explainer_zh}
        className="flex min-w-0 flex-col gap-1 px-4 py-2.5"
      >
        <div className="flex items-center justify-between gap-2">
          <span className="font-medium text-secondary">Oil↑ + UST↓</span>
          <span className={cn('inline-flex items-center gap-1.5 font-medium', textCls(growth.tone))}>
            <span aria-hidden="true" className={cn('h-1.5 w-1.5 rounded-full', dotCls(growth.tone))} />
            {growth.label_zh}
          </span>
        </div>
        <div className="flex items-center gap-3 font-mono text-muted">
          <span>WTI <strong className={cn('font-medium', isNum(growth.wti_21d_pct) && growth.wti_21d_pct > 0 ? 'text-warn' : 'text-primary')}>{isNum(growth.wti_21d_pct) ? `${growth.wti_21d_pct > 0 ? '+' : ''}${growth.wti_21d_pct.toFixed(1)}%` : '—'}</strong></span>
          <span>10Y <strong className="font-medium text-primary">{isNum(growth.us10y_chg_21d_bp) ? `${growth.us10y_chg_21d_bp > 0 ? '+' : ''}${growth.us10y_chg_21d_bp.toFixed(0)}bp` : '—'}</strong></span>
        </div>
      </div>

      <div
        aria-label="USD/JPY 160 套息监控"
        title={jpy.explainer_zh}
        className="flex min-w-0 flex-col gap-1 px-4 py-2.5"
      >
        <div className="flex items-center justify-between gap-2">
          <span className="font-medium text-secondary">USD/JPY 160</span>
          <span className={cn('inline-flex items-center gap-1.5 font-medium', textCls(jpy.tone))}>
            <span aria-hidden="true" className={cn('h-1.5 w-1.5 rounded-full', dotCls(jpy.tone))} />
            {jpy.label_zh}
          </span>
        </div>
        <div className="flex items-center gap-3 font-mono text-muted">
          <span>现价 <strong className={cn('font-medium', isNum(jpy.usdjpy_now) && jpy.usdjpy_now >= 158 ? 'text-warn' : 'text-primary')}>{isNum(jpy.usdjpy_now) ? jpy.usdjpy_now.toFixed(2) : '—'}</strong></span>
          <span>5D <strong className={cn('font-medium', isNum(jpy.usdjpy_5d_pct) && jpy.usdjpy_5d_pct <= -2 ? 'text-neg' : 'text-primary')}>{isNum(jpy.usdjpy_5d_pct) ? `${jpy.usdjpy_5d_pct > 0 ? '+' : ''}${jpy.usdjpy_5d_pct.toFixed(2)}%` : '—'}</strong></span>
        </div>
      </div>
    </section>
  )
}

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
  const wantPlumbing = location.hash === '#plumbing' || anchorRequest?.id === 'plumbing'
  const plumbingTriggerKey = `${location.hash}:${location.key}:${anchorRequest?.id === 'plumbing' ? anchorRequest.nonce : 0}`
  const [plumbingOverride, setPlumbingOverride] = useState<{ key: string; open: boolean } | null>(null)
  const plumbingOpen = plumbingOverride?.key === plumbingTriggerKey ? plumbingOverride.open : wantPlumbing

  // Report live page/subTab/timeRange into global Copilot context.
  useReportAiContext({ page: 'market', subTab: `macro:${stageTab}`, timeRange: range })

  // Fetch range='MAX' ONCE and slice 3M/6M/1Y/3Y/5Y/MAX locally in JS for 0ms range clicks.
  const macroQuery = useQuery(macroChartsQuery('MAX'))
  const volQuery = useQuery(volatilityQuery)
  const mktQuery = useQuery({ ...marketQuery, enabled: marketDataOverride === undefined })
  const marketData = marketDataOverride !== undefined ? marketDataOverride : mktQuery.data

  const scrollTargetId =
    anchorRequest?.id ??
    (location.hash === '#plumbing' ? 'plumbing' : location.hash === '#rates' ? 'rates' : null)
  const scrollTriggerKey = `${location.hash}:${location.key}:${anchorRequest?.id ?? ''}:${anchorRequest?.nonce ?? 0}`

  useEffect(() => {
    if (!scrollTargetId) return
    document.getElementById(scrollTargetId)?.scrollIntoView?.({ behavior: 'smooth', block: 'start' })
  }, [scrollTargetId, scrollTriggerKey, volQuery.data, macroQuery.data])

  const data = macroQuery.data
  const plumbing = volQuery.data?.funding_credit_leverage
  const fedPivots = data?.fed_pivots_and_carry ?? marketData?.fed_pivots_and_carry ?? null
  const ycRegime = data?.yield_curve_regime ?? fedPivots?.yield_curve_regime ?? null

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
    const spxVsMa200Pct = isNum(lastSpx) && isNum(lastSma200) && lastSma200 !== 0
      ? ((lastSpx - lastSma200) / lastSma200) * 100
      : null
    const spxHeadline = isNum(lastSpx)
      ? `SPX 收盘 ${lastSpx.toLocaleString('en-US', { maximumFractionDigits: 1 })}${spxVsMa200Pct != null ? ` · 相对 200DMA ${spxVsMa200Pct > 0 ? '+' : ''}${spxVsMa200Pct.toFixed(2)}%` : ''}`
      : 'SPX 价格体制与 200 日均线'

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
      { id: 'yc-1y', label: '1Y 前', values: ycModel.ago_1y, color: '#94A3B8', dashed: '2 3' },
      { id: 'yc-1m', label: '1M 前', values: ycModel.ago_1m, color: '#64748B', dashed: '5 3' },
      { id: 'yc-today', label: '今日', values: ycModel.today, color: CHART_COLORS.info, primary: true },
    ]
    const last2s10s = s2[s2.length - 1]?.value ?? latestNum(ycModel.spread_2s10s)
    const ycHeadline = ycRegime
      ? `${ycRegime.label_zh}：${ycRegime.explainer_zh}`
      : isNum(last2s10s)
        ? `2s10s 最新 ${fmtPctSigned(last2s10s)}（${last2s10s < 0 ? '处于倒挂区间' : '维持正向斜率'}）`
        : '美债期限利差与 3M–30Y 曲线形态'

    // 3. Credit Spreads (Institutional 3.5% alert / 5.0% high bands + off-screen directional pills!)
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

    const creditThresholds: HorizontalThreshold[] = [
      {
        key: 'hy-alert-35',
        price: 3.5,
        color: CHART_COLORS.warn,
        glowColor: CHART_COLORS.glowWarn,
        label: '警戒 3.5%',
        dash: [5, 4],
      },
      {
        key: 'hy-high-50',
        price: 5.0,
        color: CHART_COLORS.neg,
        glowColor: CHART_COLORS.glowNeg,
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
        ['rrp_d13', 'Δ13W ON RRP', fedDelta.rrpontsyd_delta_13w_b ?? [], '#6D28D9', 2],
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
      for (const [id, label, vals, color, scaleId] of [
        ['walcl', 'WALCL 总资产 (左)', fedModel.walcl_t, CHART_COLORS.info, 'left'],
        ['wresbal', 'WRESBAL 准备金 (左)', fedModel.wresbal_t, CHART_COLORS.pos, 'left'],
        ['wdtgal', 'WDTGAL TGA (右)', fedModel.wdtgal_t, CHART_COLORS.warn, 'right'],
        ['rrpontsyd', 'RRPONTSYD ON RRP (右)', fedModel.rrpontsyd_t, '#6D28D9', 'right'],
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
      lastSpx,
      lastSma200,
      spxVsMa200Pct,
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
  }, [data, fedMode, range, ycRegime])

  const baa40y = data?.baa10y_percentiles ?? null

  type MacroStageMeta = {
    title: string
    ariaLabel: string
    subtitle: string
    verdictHeadline: string | undefined
    verdictTone: ObsidianBadgeTone
    stressed: boolean
    explainerTitle: string
    explainerSteps: readonly string[]
    chartFocus: AiChartFocus | undefined
  }
  const stageMeta: MacroStageMeta = ((): MacroStageMeta => {
    if (!computed) {
      return {
        title: '多年度宏观与流动性联动图',
        ariaLabel: '多年度宏观与流动性联动图',
        subtitle: `截至 ${data?.as_of ?? '—'} · 区间 ${range}`,
        verdictHeadline: undefined,
        verdictTone: 'neutral' as ObsidianBadgeTone,
        stressed: false,
        explainerTitle: '多年度因果宏观联动图 · 怎么看',
        explainerSteps: ['切换四个视角在同一画布查看 SPX 体制、收益率曲线、信用利差与联储 H.4.1 独立分项。'],
        chartFocus: undefined,
      }
    }
    if (stageTab === 'rates') {
      return {
        title: '美债收益率曲线与期限利差',
        ariaLabel: '美债收益率曲线与期限利差',
        subtitle: ycRegime ? ycRegime.label_zh : '2s10s / 3m10s 期限利差与 3M–30Y 曲线',
        verdictHeadline: computed.ycHeadline,
        verdictTone: (ycRegime?.tone ?? (isNum(computed.last2s10s) && computed.last2s10s < 0 ? 'neg' : 'pos')) as ObsidianBadgeTone,
        stressed: ycRegime?.regime === 'inverted' || ycRegime?.regime === 'bear_steepener',
        explainerTitle: '美债曲线形态 · 怎么看',
        explainerSteps: [
          '牛陡（短端更快下行）：通常定价降息周期开启或避险买盘；熊陡（长端更快上行）：定价通胀黏性或财政期限溢价抬升。',
          '2s10s 低于 0% 自动以玫瑰色基线标示倒挂区，历史上深度倒挂后的「解倒挂牛陡」常伴随经济放缓窗口。',
          '点击下方可切换至 3M–30Y 曲线形态视图，直观对比今日、1 月前与 1 年前整条收益率曲线的平移与扭转。',
        ],
        chartFocus: {
          chartId: 'macro-yield-curve',
          title: '美债收益率曲线与期限利差',
          summaryMetrics: { range, regime: ycRegime?.label_zh ?? null, spread_2s10s_pct: computed.last2s10s },
        },
      }
    }
    if (stageTab === 'credit') {
      return {
        title: '信用利差（HY_OAS & BAA10Y）',
        ariaLabel: '信用利差（HY_OAS & BAA10Y）',
        subtitle: [
          data?.hy_oas_start_date ? `HY_OAS 样本自 ${data.hy_oas_start_date}` : null,
          baa40y && isNum(baa40y.p50)
            ? `BAA10Y 40Y · P20 ${isNum(baa40y.p20) ? `${baa40y.p20.toFixed(2)}%` : '—'} / P50 ${baa40y.p50.toFixed(2)}% / P80 ${isNum(baa40y.p80) ? `${baa40y.p80.toFixed(2)}%` : '—'}`
            : null,
        ].filter(Boolean).join(' · ') || '高收益债与投资级信用利差',
        verdictHeadline: computed.creditHeadline,
        verdictTone: computed.creditTone,
        stressed: isNum(computed.lastHy) && computed.lastHy >= 5.0,
        explainerTitle: '信用利差 · 怎么看',
        explainerSteps: [
          '高收益债利差（HY_OAS）反映低评级企业再融资风险溢价：3.5% 为机构警戒线，5.0% 为高压信用收缩线。',
          '为防止高阈值挤压正常区间的纵轴曲线，超出当前缩放视野的阈值会自动以离屏指向胶囊标出，曲线细节保持清晰。',
          '穆迪投资级利差 BAA10Y 拥有 40 年长历史样本（自 1986），用来弥补 HY_OAS 较短样本的跨年代视角。',
        ],
        chartFocus: {
          chartId: 'macro-credit-spreads',
          title: '信用利差（HY_OAS & BAA10Y）',
          summaryMetrics: { range, hy_oas: computed.lastHy, baa10y: computed.lastBaa, hy_oas_start_date: data?.hy_oas_start_date ?? null },
        },
      }
    }
    if (stageTab === 'fed') {
      return {
        title: '联储 H.4.1 资产负债表独立分项 ($T)',
        ariaLabel: '联储 H.4.1 资产负债表独立分项 ($T)',
        subtitle:
          computed.effectiveFedMode === 'delta13w'
            ? '13 周独立边际变动 ($B) · 周五可用因果对齐 · 严禁合成净流动性'
            : '左轴 WALCL+WRESBAL ($T) · 右轴 TGA+ON RRP ($T) · 严禁合成净流动性',
        verdictHeadline: computed.fedHeadline,
        verdictTone: 'info' as ObsidianBadgeTone,
        stressed: false,
        explainerTitle: '联储资产负债表分项 · 怎么看',
        explainerSteps: [
          '采用双纵轴独立拆分：左轴承载大尺度的总资产（WALCL）与银行准备金（WRESBAL），右轴承载财政部账户（TGA）与 ON RRP。',
          '点击「Δ13W ($B)」可切换查看过去 13 周各分项的独立边际增减量，直接识别是准备金缩水、TGA 抽水还是 RRP 释放。',
          '严格遵守因果与诚实口径：四项数据保持独立展示，严禁人为加减构造合成净流动性标量。',
        ],
        chartFocus: {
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
        },
      }
    }
    return {
      title: 'SPX 宏观价格体制与 200 日均线',
      ariaLabel: 'SPX 宏观价格体制与 200 日均线',
      subtitle: `截至 ${data?.as_of ?? '—'} · 区间 ${range}`,
      verdictHeadline: computed.spxHeadline,
      verdictTone: (computed.spxVsMa200Pct == null ? 'neutral' : computed.spxVsMa200Pct < 0 ? 'warn' : 'pos') as ObsidianBadgeTone,
      stressed: computed.spxVsMa200Pct != null && computed.spxVsMa200Pct < -5,
      explainerTitle: 'SPX 体制 · 怎么看',
      explainerSteps: [
        '对比 SPX 收盘价与 200 日均线判断长周期趋势背景，红色/琥珀阴影区标识历史高压与警戒区间。',
        '所有时间跨度（3M–MAX）均由单次 MAX 请求在浏览器本地 0ms 切片完成。',
      ],
      chartFocus: {
        chartId: 'macro-spx-regime',
        title: 'SPX 宏观价格体制与 200 日均线',
        summaryMetrics: { range, spx: computed.lastSpx, sma200: computed.lastSma200, vs_ma200_pct: computed.spxVsMa200Pct },
      },
    }
  })()

  return (
    <div className="flex flex-col gap-4">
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
                label: '单画布四视角 · 0ms 本地切片',
                detail: 'SPX 体制、收益率曲线、信用利差与联储 H.4.1 共用单次 range=MAX 查询，切换时间跨度与视角均在前端即时完成。',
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
        <section aria-label="宏观图表异常" className="rounded-lg border border-neg/30 bg-neg/10 p-4 text-table text-neg">
          {macroQuery.error.message}
        </section>
      ) : !data || !computed ? (
        <section aria-label="宏观图表空态" className="tb-plate p-6 text-center text-table text-secondary">
          <p className="font-medium text-primary">暂无多年度宏观图表数据</p>
          <p className="mt-1 text-xs text-muted">请先完成本地宏观与日线数据同步后查看跨周期联动走势。</p>
        </section>
      ) : (
        /* 8/4 Split-Pane Macro Stage */
        <div
          id="rates"
          data-testid="macro-chart-stage"
          className="grid scroll-mt-16 grid-cols-1 items-start gap-4 lg:grid-cols-12"
        >
          <div className="lg:col-span-8">
            <TelemetryPlate
              title={stageMeta.title}
              ariaLabel={stageMeta.ariaLabel}
              subtitle={stageMeta.subtitle}
              verdictHeadline={stageMeta.verdictHeadline}
              verdictTone={stageMeta.verdictTone}
              stressed={stageMeta.stressed}
              explainerTitle={stageMeta.explainerTitle}
              explainerSteps={stageMeta.explainerSteps}
              chartFocus={stageMeta.chartFocus}
              actions={
                <Segmented
                  ariaLabel="宏观图表视角切换"
                  value={stageTab}
                  options={STAGE_OPTIONS}
                  onChange={setStageTab}
                  size="xs"
                />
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
                      <span className="text-muted">严禁合成净流动性</span>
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
                    <LightweightChartWrapper
                      frameless
                      series={computed.fedSeries}
                      height={284}
                      leftAxisVisible={computed.effectiveFedMode === 'levels'}
                      priceLines={
                        computed.effectiveFedMode === 'delta13w'
                          ? [{ price: 0, color: '#64748B', title: '$0B', lineStyle: 'dashed' }]
                          : undefined
                      }
                      emptyMessage="暂无联储 H.4.1 分项序列"
                      testId="macro-fed-bs-chart"
                    />
                  </>
                )}
              </div>
            </TelemetryPlate>
          </div>

          {/* Right 4-Col Docked Macro Telemetry Selector Rail */}
          <aside
            aria-label="宏观四维快照导航"
            className="tb-plate flex flex-col gap-2.5 p-4 lg:col-span-4"
          >
            <div className="flex items-center justify-between gap-2 text-xs">
              <span className="font-semibold text-primary">四维宏观读数</span>
              <span className="font-mono text-muted">点击切换主图</span>
            </div>

            {(
              [
                {
                  key: 'spx' as const,
                  label: 'SPX 体制',
                  value: isNum(computed.lastSpx) ? computed.lastSpx.toLocaleString('en-US', { maximumFractionDigits: 1 }) : '—',
                  sub: computed.spxVsMa200Pct != null ? `200DMA ${computed.spxVsMa200Pct > 0 ? '+' : ''}${computed.spxVsMa200Pct.toFixed(2)}%` : '相对 200DMA 暂缺',
                  toneCls: computed.spxVsMa200Pct == null ? 'text-muted' : computed.spxVsMa200Pct < 0 ? 'text-warn' : 'text-pos',
                },
                {
                  key: 'rates' as const,
                  label: '收益率曲线 (2s10s)',
                  value: isNum(computed.last2s10s) ? `${computed.last2s10s > 0 ? '+' : ''}${computed.last2s10s.toFixed(2)}%` : '—',
                  sub: ycRegime ? ycRegime.label_zh : '3M–30Y 曲线形态',
                  toneCls: isNum(computed.last2s10s) && computed.last2s10s < 0 ? 'text-neg' : 'text-pos',
                },
                {
                  key: 'credit' as const,
                  label: '信用利差 (HY_OAS)',
                  value: isNum(computed.lastHy) ? `${computed.lastHy.toFixed(2)}%` : '—',
                  sub: `BAA10Y ${isNum(computed.lastBaa) ? `${computed.lastBaa.toFixed(2)}%` : '—'}`,
                  toneCls: !isNum(computed.lastHy) ? 'text-muted' : computed.lastHy >= 5 ? 'text-neg' : computed.lastHy >= 3.5 ? 'text-warn' : 'text-pos',
                },
                {
                  key: 'fed' as const,
                  label: '联储流动性 (H.4.1)',
                  value: isNum(computed.lastWalcl) ? `$${computed.lastWalcl.toFixed(2)}T` : '—',
                  sub: `准备金 ${isNum(computed.lastWresbal) ? `$${computed.lastWresbal.toFixed(2)}T` : '—'} · RRP ${isNum(computed.lastRrp) ? `$${(computed.lastRrp * 1000).toFixed(0)}B` : '—'}`,
                  toneCls: 'text-info',
                },
              ] as const
            ).map((item) => {
              const active = stageTab === item.key
              return (
                <button
                  key={item.key}
                  type="button"
                  onClick={() => setStageTab(item.key)}
                  className={cn(
                    'tb-porcelain flex flex-col gap-1 px-3.5 py-3 text-left transition-all tabular-nums',
                    active
                      ? 'border-info/45 ring-1 ring-inset ring-info/25'
                      : 'hover:border-border-strong',
                  )}
                >
                  <div className="flex items-center justify-between gap-2 text-xs">
                    <span className={cn('font-medium', active ? 'text-info' : 'text-secondary')}>{item.label}</span>
                    <span className={cn('font-mono text-table font-semibold', item.toneCls)}>{item.value}</span>
                  </div>
                  <span className="truncate text-xs text-muted">{item.sub}</span>
                </button>
              )
            })}
          </aside>
        </div>
      )}

      {/* Fed Pivot 3-Trigger, RMP vs QE & JPY Carry Strip */}
      {fedPivots && <FedPivotsAndCarryStrip model={fedPivots} />}

      {/* Plumbing Detail Disclosure */}
      <div id="plumbing" className="flex scroll-mt-16 flex-col gap-4">
        {plumbing && (
          <section aria-label="联储资金管道与杠杆明细" className="tb-plate overflow-hidden">
            <button
              type="button"
              aria-expanded={plumbingOpen}
              onClick={() => setPlumbingOverride({ key: plumbingTriggerKey, open: !plumbingOpen })}
              className="flex w-full items-center justify-between gap-3 px-4 py-2.5 text-left text-table transition-colors hover:bg-hover/70"
            >
              <div className="flex min-w-0 flex-1 items-center gap-2">
                {plumbingOpen ? (
                  <ChevronDown className="h-4 w-4 shrink-0 text-secondary" aria-hidden="true" />
                ) : (
                  <ChevronRight className="h-4 w-4 shrink-0 text-secondary" aria-hidden="true" />
                )}
                <span className="shrink-0 font-medium text-primary">流动性与隔夜融资管道明细</span>
                <span className="min-w-0 truncate text-xs text-secondary tabular-nums">
                  {`SOFR−IORB 5d ${plumbing.summary.sofr_iorb_5d_median_bp != null ? `${plumbing.summary.sofr_iorb_5d_median_bp > 0 ? '+' : ''}${plumbing.summary.sofr_iorb_5d_median_bp.toFixed(1)}bp` : '—'} · 准备金 ${plumbing.summary.reserves_tn != null ? `$${plumbing.summary.reserves_tn.toFixed(2)}T` : '—'} · ON RRP ${plumbing.summary.rrp_buffer_bn != null ? `$${plumbing.summary.rrp_buffer_bn.toFixed(1)}B` : '—'}`}
                </span>
              </div>
              <span className="shrink-0">
                <StatusBadge tone={FUNDING_STATE_STYLE[plumbing.summary.funding_state].tone}>
                  {FUNDING_STATE_STYLE[plumbing.summary.funding_state].shortLabel}
                </StatusBadge>
              </span>
            </button>
            {plumbingOpen && (
              <div className="border-t border-border p-4">
                <div className="tb-porcelain p-3">
                  <PlumbingPanel data={plumbing} range={range} embeddedInDisclosure />
                </div>
              </div>
            )}
          </section>
        )}
      </div>
    </div>
  )
}
