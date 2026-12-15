import { Clock } from 'lucide-react'
import { Link } from 'react-router'
import {
  type FourPillarItemModel,
  type FourPillarKey,
  type FourPillarsRadarModel,
  PILLAR_STATE_STYLE,
  type PillarMetricModel,
  type PillarState,
  type SlowCycleFootnoteModel,
} from '@/api/macroQueries'
import type {
  BreadthScreen,
  MarketCard,
  MarketScreen,
  PlumbingSummary,
  TrendBenchmark,
} from '@/api/queries'
import { MethodNote } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { percent, reading } from '@/lib/format'
import type { StaleStatus } from '@/lib/stale'
import { cn } from '@/lib/utils'

const PILLAR_DEST: Record<FourPillarKey, { to: string; cta: string; shortLabel: string }> = {
  trend_breadth: { to: '/market?tab=breadth_sectors', cta: '广度 & 板块 →', shortLabel: '趋势 & 广度' },
  vol_tail: { to: '/market?tab=cross_asset#iv', cta: 'IV & 波动 →', shortLabel: '波动 & 尾部' },
  credit_funding: { to: '/market?tab=cross_asset#credit', cta: '信用 & 管道 →', shortLabel: '信用 & 资金' },
  rates_carry: { to: '/market?tab=macro', cta: '宏观图表 →', shortLabel: '利率 & 套息' },
}

const QUICK_FACT_TICKER_KEYS = new Set([
  'SPY',
  'QQQ',
  'IWM',
  'RSP',
  'HYG',
  'IEF',
  'TLT',
  'GLD',
  'USO',
  'UUP',
])

function extractTickerForQuickFact(metricKey: string): string | null {
  const upper = metricKey.trim().toUpperCase()
  if (QUICK_FACT_TICKER_KEYS.has(upper)) return upper
  if (upper.startsWith('SPY_')) return 'SPY'
  if (upper.startsWith('QQQ_')) return 'QQQ'
  if (upper === 'RSP_SPY') return 'RSP'
  if (upper === 'HYG_IEF') return 'HYG'
  return null
}

function formatPillarMetricValue(m: PillarMetricModel): string {
  if (m.value == null || !Number.isFinite(m.value)) return '—'
  const u = m.unit.trim()
  if (u === '%') {
    const abs = Math.abs(m.value)
    const digits = abs >= 100 ? 1 : abs >= 10 ? 1 : 2
    return `${m.value.toFixed(digits)}%`
  }
  if (u === 'pp') {
    const sign = m.value > 0 ? '+' : ''
    return `${sign}${m.value.toFixed(2)} pp`
  }
  if (u === 'bp') {
    const sign = m.value > 0 ? '+' : ''
    return `${sign}${m.value.toFixed(1)} bp`
  }
  if (u === 'x' || u === '×') {
    return `${m.value.toFixed(2)}×`
  }
  const abs = Math.abs(m.value)
  const digits = abs >= 1000 ? 0 : abs >= 10 ? 2 : 3
  const base = m.value.toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits })
  return u ? `${base} ${u}` : base
}

export type FourPillarFallbackContext = {
  channels: MarketScreen['summary']['channels']
  trendBenchmarks: TrendBenchmark[]
  breadth: BreadthScreen | undefined
  breadthError: boolean
  plumbing: PlumbingSummary | undefined
  cardByKey: Map<string, MarketCard>
  cardByLabel: Map<string, MarketCard>
  staleByCardKey: Map<string, StaleStatus>
}

function deriveFallbackPillars(ctx: FourPillarFallbackContext): FourPillarItemModel[] {
  const byCh = Object.fromEntries(ctx.channels.map((ch) => [ch.key, ch]))
  const trendCh = byCh.trend
  const volCh = byCh.volatility
  const creditCh = byCh.credit

  const spy = ctx.trendBenchmarks.find((b) => b.symbol === 'SPY')
  const qqq = ctx.trendBenchmarks.find((b) => b.symbol === 'QQQ')
  const cov = ctx.breadth?.internal.coverage
  const rspSpy = ctx.breadth?.divergence_ratios.find((r) => r.key === 'RSP_SPY')

  const trendMetrics: PillarMetricModel[] = []
  if (spy) {
    trendMetrics.push({
      key: 'SPY_VS_MA200',
      label: 'SPY 相对 200DMA',
      value: spy.vs_ma200,
      unit: '%',
      as_of: spy.as_of,
      state: spy.above_ma200 === false ? 'alert' : spy.above_ma200 ? 'normal' : null,
      detail: spy.vs_ma200 == null ? '历史不足' : `${spy.above_ma200 === false ? '跌破' : '站上'} ${percent(spy.vs_ma200)}`,
    })
  }
  if (qqq) {
    trendMetrics.push({
      key: 'QQQ_VS_MA200',
      label: 'QQQ 相对 200DMA',
      value: qqq.vs_ma200,
      unit: '%',
      as_of: qqq.as_of,
      state: qqq.above_ma200 === false ? 'alert' : qqq.above_ma200 ? 'normal' : null,
      detail: qqq.vs_ma200 == null ? '历史不足' : `${qqq.above_ma200 === false ? '跌破' : '站上'} ${percent(qqq.vs_ma200)}`,
    })
  }
  if (!ctx.breadthError && ctx.breadth && cov?.gate_passed) {
    trendMetrics.push({
      key: 'ABOVE_MA50',
      label: 'SP500 > 50MA / 200MA',
      value: ctx.breadth.internal.above_ma50_pct,
      unit: '%',
      as_of: ctx.breadth.internal.as_of,
      detail: `50MA ${ctx.breadth.internal.above_ma50_pct?.toFixed(1) ?? '—'}% · 200MA ${ctx.breadth.internal.above_ma200_pct?.toFixed(1) ?? '—'}%`,
    })
    if (rspSpy?.above_ma50 != null) {
      trendMetrics.push({
        key: 'RSP_SPY',
        label: 'RSP ÷ SPY',
        value: rspSpy.value,
        unit: '',
        as_of: rspSpy.as_of,
        detail: rspSpy.above_ma50 ? '50日线上' : '50日线下',
      })
    }
  } else {
    const spxCard = ctx.cardByKey.get('SPX')
    if (spxCard) {
      trendMetrics.push({
        key: 'SPX',
        label: spxCard.label,
        value: spxCard.value,
        unit: spxCard.unit,
        as_of: spxCard.as_of,
        detail: reading(spxCard.value, spxCard.unit),
      })
    }
  }

  const vixCard = ctx.cardByKey.get('VIX') ?? ctx.cardByLabel.get('VIX')
  const vixRatioCard = ctx.cardByKey.get('VIX_RATIO') ?? ctx.cardByLabel.get('VIX ÷ VIX3M')
  const vixInverted = vixRatioCard?.value != null && vixRatioCard.value > 1.0
  const volMetrics: PillarMetricModel[] = []
  if (vixCard) {
    volMetrics.push({
      key: 'VIX',
      label: 'VIX',
      value: vixCard.value,
      unit: vixCard.unit,
      as_of: vixCard.as_of,
      state: vixCard.state,
    })
  }
  if (vixRatioCard) {
    volMetrics.push({
      key: 'VIX_RATIO',
      label: 'VIX ÷ VIX3M',
      value: vixRatioCard.value,
      unit: vixRatioCard.unit,
      as_of: vixRatioCard.as_of,
      state: vixRatioCard.state,
    })
  }

  const hyOasCard = ctx.cardByKey.get('HY_OAS') ?? ctx.cardByLabel.get('高收益债利差')
  const hygIefCard = ctx.cardByKey.get('HYG_IEF') ?? ctx.cardByLabel.get('HYG ÷ IEF')
  const creditMetrics: PillarMetricModel[] = []
  if (hyOasCard) {
    creditMetrics.push({
      key: 'HY_OAS',
      label: 'HY_OAS',
      value: hyOasCard.value,
      unit: hyOasCard.unit,
      as_of: hyOasCard.as_of,
      state: hyOasCard.state,
    })
  }
  if (hygIefCard) {
    creditMetrics.push({
      key: 'HYG_IEF',
      label: 'HYG ÷ IEF',
      value: hygIefCard.value,
      unit: hygIefCard.unit,
      as_of: hygIefCard.as_of,
      state: hygIefCard.state,
    })
  }
  if (ctx.plumbing) {
    creditMetrics.push({
      key: 'SOFR_IORB_5D',
      label: 'SOFR−IORB (5d)',
      value: ctx.plumbing.sofr_iorb_5d_median_bp,
      unit: 'bp',
      as_of: ctx.plumbing.as_of,
    })
  }

  const ratesKeys = [
    { key: 'US10Y', label: 'US10Y' },
    { key: 'REAL10Y', label: 'REAL10Y' },
    { key: 'MOVE', label: 'MOVE' },
    { key: 'USDJPY', label: 'USDJPY' },
  ] as const
  const ratesMetrics: PillarMetricModel[] = []
  let ratesState: PillarState = 'unknown'
  const stateRank: Record<PillarState, number> = { unknown: 0, normal: 1, alert: 2, high: 3 }
  for (const rk of ratesKeys) {
    const card = ctx.cardByKey.get(rk.key)
    if (!card) continue
    ratesMetrics.push({
      key: card.key,
      label: rk.label,
      value: card.value,
      unit: card.unit,
      as_of: card.as_of,
      state: card.state,
    })
    const st = card.state ?? (card.value != null ? 'normal' : 'unknown')
    if (stateRank[st] > stateRank[ratesState]) {
      ratesState = st
    }
  }

  const trendState: PillarState = trendCh?.state ?? 'unknown'
  const volState: PillarState = volCh?.state ?? 'unknown'
  const creditState: PillarState = creditCh?.state ?? 'unknown'

  return [
    {
      key: 'trend_breadth',
      title: '趋势 & 广度',
      state: trendState,
      state_label: PILLAR_STATE_STYLE[trendState].label,
      summary: cov
        ? cov.gate_passed
          ? `200DMA 主趋势基线 · SP500 覆盖 ${cov.aligned}/${cov.total}`
          : `SP500 覆盖 ${cov.aligned}/${cov.total}（低于门禁）`
        : 'SPY/QQQ 200DMA 主趋势基线',
      metrics: trendMetrics,
    },
    {
      key: 'vol_tail',
      title: '波动 & 尾部',
      state: volState,
      state_label: PILLAR_STATE_STYLE[volState].label,
      summary: vixInverted
        ? '倒挂 · 次日尾部波动放大状态（实证次日 -2% 风险放大约 3.2×–4.6×）'
        : 'VIX/VIX3M > 1 为次日尾部波动放大状态（实证约 3.2×–4.6×）',
      metrics: volMetrics,
    },
    {
      key: 'credit_funding',
      title: '信用 & 资金',
      state: creditState,
      state_label: PILLAR_STATE_STYLE[creditState].label,
      summary:
        creditState === 'alert' || creditState === 'high'
          ? '当前已出现同步压力（非前瞻降仓信号）'
          : '信用利差与隔夜资金管道同步读数',
      metrics: creditMetrics,
    },
    {
      key: 'rates_carry',
      title: '利率 & 套息',
      state: ratesState,
      state_label: PILLAR_STATE_STYLE[ratesState].label,
      summary: '名义/实际利率、MOVE 债市波动与套息汇率读数',
      metrics: ratesMetrics,
    },
  ]
}

export function FourPillarRadar({
  fourPillars,
  slowCycleFootnote,
  fallback,
}: {
  fourPillars?: FourPillarsRadarModel | null
  slowCycleFootnote?: SlowCycleFootnoteModel | null
  fallback?: FourPillarFallbackContext
}) {
  const { openQuickFact } = useQuickFact()

  const pillars: FourPillarItemModel[] = fourPillars?.pillars?.length
    ? fourPillars.pillars
    : fallback
      ? deriveFallbackPillars(fallback)
      : []

  if (pillars.length === 0) return null

  const provenance = fourPillars?.provenance ?? 'descriptive_telemetry'
  const asOf = fourPillars?.as_of ?? null

  return (
    <section aria-label="四柱双平面雷达" className="flex flex-col gap-2">
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="text-xs font-semibold tracking-tight text-foreground">
            四柱双平面雷达（趋势广度 · 波动尾部 · 信用资金 · 利率套息）
          </h2>
          <span
            title={`数据溯源标识：${provenance}`}
            className="rounded border border-border-strong bg-inset px-1.5 py-0.5 text-[10px] text-muted-foreground"
          >
            纯描述性遥测
            <span className="sr-only"> ({provenance})</span>
          </span>
          {fourPillars?.regime_label && (
            <span
              className={cn(
                'rounded border px-1.5 py-0.5 text-[10px] font-medium',
                PILLAR_STATE_STYLE[fourPillars.overall_state].chip,
              )}
            >
              {fourPillars.regime_label}
            </span>
          )}
        </div>
        <div className="flex items-center gap-2 text-[11px] text-muted-foreground tabular-nums">
          {asOf && <span>截至 {asOf}</span>}
          <MethodNote label="四柱口径" title="双平面四柱正交宏观遥测口径">
            <div className="space-y-1.5">
              <p>
                <strong>纯描述性遥测（{provenance}）</strong>：四柱相互正交，分别监测趋势广度、波动尾部、信用与资金管道、利率与套息汇率，不拼凑黑箱打分，不含操作指令。
              </p>
              <p>
                第 4 柱<strong>利率 &amp; 套息</strong>独立跟踪 <code>US10Y</code>、<code>REAL10Y</code>、
                <code>ΔREAL10Y_63d</code>、<code>MOVE</code> 与 <code>USDJPY</code>，补齐利率冲击与套息平仓盲区。
              </p>
              <p>底部慢周期估值注脚（CAPE / SPX ERP）明确标记为非择时上下文，不参与任何日度告警或状态判定。</p>
            </div>
          </MethodNote>
        </div>
      </div>

      <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-4">
        {pillars.map((pillar) => {
          const st = PILLAR_STATE_STYLE[pillar.state] ?? PILLAR_STATE_STYLE.unknown
          const dest = PILLAR_DEST[pillar.key]
          const staleKeys = fallback
            ? pillar.metrics
                .map((m) => m.key)
                .filter((k) => fallback.staleByCardKey.get(k)?.stale)
            : []

          return (
            <article
              key={pillar.key}
              aria-label={`${pillar.title}雷达卡`}
              data-pillar={pillar.key}
              className="flex flex-col overflow-hidden rounded-lg border border-border bg-surface transition-colors hover:border-border-strong"
            >
              {/* Top 2px semantic status accent bar */}
              <div className={cn('h-0.5 w-full shrink-0', st.bar)} aria-hidden="true" />
              <div className="flex flex-1 flex-col justify-between gap-2 p-3">
                <div>
                  <div className="flex items-center justify-between gap-1.5">
                    <span className="truncate text-xs font-semibold text-foreground">{pillar.title}</span>
                    <div className="flex shrink-0 items-center gap-1">
                      {staleKeys.length > 0 && (
                        <span
                          title={`含滞后输入：${staleKeys.join('、')}`}
                          className="inline-flex items-center gap-0.5 rounded border border-dashed border-border-strong px-1 py-0 text-[10px] text-slate-400 whitespace-nowrap"
                        >
                          <Clock className="h-2.5 w-2.5 shrink-0" aria-hidden="true" />
                          <span>滞后</span>
                        </span>
                      )}
                      <span
                        className={cn(
                          'inline-flex shrink-0 items-center gap-1 rounded border px-1.5 py-0.5 text-[10px] font-medium whitespace-nowrap',
                          st.chip,
                        )}
                      >
                        <span className={cn('h-1.5 w-1.5 rounded-full', st.dot)} aria-hidden="true" />
                        <span>{pillar.state_label || st.label}</span>
                      </span>
                    </div>
                  </div>

                  {pillar.metrics.length > 0 ? (
                    <dl className="mt-2 space-y-1 text-xs tabular-nums">
                      {pillar.metrics.map((metric) => {
                        const metricSt = metric.state ? PILLAR_STATE_STYLE[metric.state] : null
                        const quickTicker = extractTickerForQuickFact(metric.key)
                        const isStale = Boolean(fallback?.staleByCardKey.get(metric.key)?.stale)
                        return (
                          <div key={metric.key} className="flex items-baseline justify-between gap-2">
                            <dt className="flex min-w-0 items-center gap-1 text-[11px] text-muted-foreground">
                              {metricSt && (
                                <span
                                  className={cn('h-1.5 w-1.5 shrink-0 rounded-full', metricSt.dot)}
                                  aria-hidden="true"
                                />
                              )}
                              {quickTicker ? (
                                <button
                                  type="button"
                                  onClick={() => openQuickFact(quickTicker)}
                                  title={`点击打开 ${quickTicker} 标的速览`}
                                  className="truncate text-left font-mono text-[11px] text-slate-300 underline-offset-2 transition-colors hover:text-info hover:underline"
                                >
                                  {metric.label}
                                </button>
                              ) : (
                                <span className="truncate">{metric.label}</span>
                              )}
                            </dt>
                            <dd
                              className={cn(
                                'shrink-0 font-mono text-[11px] font-medium',
                                isStale
                                  ? 'text-slate-500'
                                  : metricSt
                                    ? metricSt.text
                                    : 'text-foreground',
                              )}
                              title={metric.as_of ? `截至 ${metric.as_of}` : undefined}
                            >
                              {metric.detail && metric.detail.trim() && metric.value == null
                                ? metric.detail
                                : metric.detail && (metric.key.includes('VS_MA200') || metric.key === 'ABOVE_MA50' || metric.key === 'RSP_SPY')
                                  ? metric.detail
                                  : formatPillarMetricValue(metric)}
                            </dd>
                          </div>
                        )
                      })}
                    </dl>
                  ) : (
                    <p className="mt-2 text-[11px] text-muted-foreground">暂无该支柱细分读数</p>
                  )}
                </div>

                <div className="flex items-end justify-between gap-2 border-t border-border pt-2">
                  <p className="line-clamp-2 text-[10px] leading-snug text-muted-foreground">{pillar.summary}</p>
                  <Link
                    to={dest.to}
                    className="shrink-0 whitespace-nowrap text-[11px] font-medium text-info underline-offset-2 hover:underline"
                  >
                    {dest.cta}
                  </Link>
                </div>
              </div>
            </article>
          )
        })}
      </div>

      {slowCycleFootnote && (
        <section
          aria-label="慢周期估值注脚"
          className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1 rounded-md border border-dashed border-border bg-inset px-3 py-1.5 text-[11px] text-muted-foreground tabular-nums"
        >
          <div className="flex flex-wrap items-center gap-x-3 gap-y-0.5">
            <span className="rounded border border-border-strong bg-elevated px-1.5 py-0 font-mono text-[10px] text-slate-300">
              慢周期注脚 · 非择时
            </span>
            <span>
              CAPE{' '}
              <strong className="font-mono font-medium text-foreground">
                {slowCycleFootnote.cape != null ? `${slowCycleFootnote.cape.toFixed(1)}×` : '—'}
              </strong>
              {slowCycleFootnote.cape_percentile != null && (
                <span className="ml-1 text-slate-400">（历史分位 {slowCycleFootnote.cape_percentile.toFixed(0)}%）</span>
              )}
              {slowCycleFootnote.cape_as_of && (
                <span className="ml-1 text-[10px] text-slate-500">{slowCycleFootnote.cape_as_of}</span>
              )}
            </span>
            <span className="text-border-strong">|</span>
            <span>
              SPX ERP{' '}
              <strong className="font-mono font-medium text-foreground">
                {slowCycleFootnote.spx_erp_pct != null ? `${slowCycleFootnote.spx_erp_pct.toFixed(2)}%` : '—'}
              </strong>
              {slowCycleFootnote.spx_erp_as_of && (
                <span className="ml-1 text-[10px] text-slate-500">{slowCycleFootnote.spx_erp_as_of}</span>
              )}
            </span>
          </div>
          <span className="text-[10px] text-slate-400">{slowCycleFootnote.disclaimer}</span>
        </section>
      )}
    </section>
  )
}
