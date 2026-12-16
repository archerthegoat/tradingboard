import { ArrowUpRight, Clock } from 'lucide-react'
import { Link } from 'react-router'
import {
  type BreadthScreen,
  type FourPillarItemModel,
  type FourPillarKey,
  type FourPillarsRadarModel,
  type MarketCard,
  type MarketScreen,
  PILLAR_STATE_STYLE,
  type PillarMetricModel,
  type PillarState,
  type PlumbingSummary,
  type SlowCycleFootnoteModel,
  type TrendBenchmark,
} from '@/api/queries'
import { KpiMetric, MethodNote, Section, StatusBadge } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { percent, reading } from '@/lib/format'
import type { StaleStatus } from '@/lib/stale'
import { cn } from '@/lib/utils'
import { isNum, STATE_TONE } from './marketFormat'

const PILLAR_DEST: Record<FourPillarKey, { to: string; cta: string }> = {
  trend_breadth: { to: '/market?tab=breadth_sectors', cta: '广度 & 板块' },
  vol_tail: { to: '/market?tab=cross_asset&sub=iv', cta: 'IV & 波动' },
  credit_funding: { to: '/market?tab=macro#plumbing', cta: '信用 & 管道' },
  rates_carry: { to: '/market?tab=macro', cta: '宏观图表' },
}

const QUICK_TICKERS = new Set(['SPY', 'QQQ', 'IWM', 'RSP', 'HYG', 'IEF', 'TLT', 'GLD', 'USO', 'UUP'])

function quickTicker(key: string): string | null {
  const k = key.trim().toUpperCase()
  if (QUICK_TICKERS.has(k)) return k
  if (k.startsWith('SPY_')) return 'SPY'
  if (k.startsWith('QQQ_')) return 'QQQ'
  return k === 'RSP_SPY' ? 'RSP' : k === 'HYG_IEF' ? 'HYG' : null
}

function fmtMetric(m: PillarMetricModel): string {
  if (m.detail?.trim() && (m.value == null || m.key.includes('VS_MA200') || m.key === 'ABOVE_MA50' || m.key === 'RSP_SPY')) return m.detail
  if (!isNum(m.value)) return '—'
  const u = m.unit.trim()
  if (u === '%') return `${m.value.toFixed(Math.abs(m.value) >= 10 ? 1 : 2)}%`
  if (u === 'pp') return `${m.value > 0 ? '+' : ''}${m.value.toFixed(2)} pp`
  if (u === 'bp') return `${m.value > 0 ? '+' : ''}${m.value.toFixed(1)} bp`
  if (u === 'x' || u === '×') return `${m.value.toFixed(2)}×`
  const digits = Math.abs(m.value) >= 1000 ? 0 : Math.abs(m.value) >= 10 ? 2 : 3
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
  const pick = (key: string, label: string, alt?: string): PillarMetricModel | null => {
    const c = ctx.cardByKey.get(key) ?? (alt ? ctx.cardByLabel.get(alt) : undefined)
    return c ? { key: c.key, label, value: c.value, unit: c.unit, as_of: c.as_of, state: c.state } : null
  }
  const trendMetrics: PillarMetricModel[] = ctx.trendBenchmarks
    .filter((b) => b.symbol === 'SPY' || b.symbol === 'QQQ')
    .map((b) => ({
      key: `${b.symbol}_VS_MA200`,
      label: `${b.symbol} 相对 200DMA`,
      value: b.vs_ma200,
      unit: '%',
      as_of: b.as_of,
      state: b.above_ma200 === false ? 'alert' : b.above_ma200 ? 'normal' : null,
      detail: b.vs_ma200 == null ? '历史不足' : `${b.above_ma200 === false ? '跌破' : '站上'} ${percent(b.vs_ma200)}`,
    }))
  if (!ctx.breadthError && ctx.breadth?.internal.coverage.gate_passed) {
    const it = ctx.breadth.internal
    trendMetrics.push({ key: 'ABOVE_MA50', label: 'SP500 > 50MA / 200MA', value: it.above_ma50_pct, unit: '%', as_of: it.as_of, detail: `50MA ${it.above_ma50_pct?.toFixed(1) ?? '—'}% · 200MA ${it.above_ma200_pct?.toFixed(1) ?? '—'}%` })
    const rsp = ctx.breadth.divergence_ratios.find((r) => r.key === 'RSP_SPY')
    if (rsp?.above_ma50 != null) trendMetrics.push({ key: 'RSP_SPY', label: 'RSP ÷ SPY', value: rsp.value, unit: '', as_of: rsp.as_of, detail: rsp.above_ma50 ? '50日线上' : '50日线下' })
  } else {
    const spx = ctx.cardByKey.get('SPX')
    if (spx) trendMetrics.push({ key: 'SPX', label: spx.label, value: spx.value, unit: spx.unit, as_of: spx.as_of, detail: reading(spx.value, spx.unit) })
  }
  const rank: Record<PillarState, number> = { unknown: 0, normal: 1, alert: 2, high: 3 }
  const ratesMetrics = (['US10Y', 'REAL10Y', 'MOVE', 'USDJPY'] as const).map((k) => pick(k, k)).filter((m): m is PillarMetricModel => m != null)
  const ratesState = ratesMetrics.reduce<PillarState>((acc, m) => {
    const st = m.state ?? (m.value != null ? 'normal' : 'unknown')
    return rank[st] > rank[acc] ? st : acc
  }, 'unknown')
  const mk = (key: FourPillarKey, title: string, state: PillarState, metrics: PillarMetricModel[]): FourPillarItemModel => ({
    key, title, state, state_label: PILLAR_STATE_STYLE[state].label, summary: '', metrics,
  })
  return [
    mk('trend_breadth', '趋势 & 广度', byCh.trend?.state ?? 'unknown', trendMetrics),
    mk('vol_tail', '波动 & 尾部', byCh.volatility?.state ?? 'unknown', [pick('VIX', 'VIX', 'VIX'), pick('VIX_RATIO', 'VIX ÷ VIX3M', 'VIX ÷ VIX3M')].filter((m): m is PillarMetricModel => m != null)),
    mk('credit_funding', '信用 & 资金', byCh.credit?.state ?? 'unknown', [
      pick('HY_OAS', 'HY_OAS', '高收益债利差'),
      pick('HYG_IEF', 'HYG ÷ IEF', 'HYG ÷ IEF'),
      ctx.plumbing ? { key: 'SOFR_IORB_5D', label: 'SOFR−IORB (5d)', value: ctx.plumbing.sofr_iorb_5d_median_bp, unit: 'bp', as_of: ctx.plumbing.as_of } : null,
    ].filter((m): m is PillarMetricModel => m != null)),
    mk('rates_carry', '利率 & 套息', ratesState, ratesMetrics),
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
  const pillars = fourPillars?.pillars?.length ? fourPillars.pillars : fallback ? deriveFallbackPillars(fallback) : []
  if (pillars.length === 0) return null
  const provenance = fourPillars?.provenance ?? 'descriptive_telemetry'

  return (
    <Section
      ariaLabel="四柱双平面雷达"
      title="四柱宏观雷达"
      subtitle={
        <span className="inline-flex flex-wrap items-center gap-2">
          <span>纯描述性遥测</span>
          <span className="sr-only">({provenance})</span>
          {fourPillars?.regime_label && <StatusBadge tone={STATE_TONE[fourPillars.overall_state]}>{fourPillars.regime_label}</StatusBadge>}
        </span>
      }
      actions={
        <div className="flex items-center gap-2 text-xs text-muted tabular-nums">
          {fourPillars?.as_of && <span className="font-mono">截至 {fourPillars.as_of}</span>}
          <MethodNote label="四柱口径" title="双平面四柱正交宏观遥测口径">
            <p>
              <strong>纯描述性遥测（{provenance}）</strong>：四柱正交监测趋势广度、波动尾部、信用资金与利率套息，不含黑箱打分或买卖指令。第 4 柱独立跟踪 <code>US10Y</code>、<code>REAL10Y</code>、<code>ΔREAL10Y_63d</code>、<code>MOVE</code> 与 <code>USDJPY</code>；慢周期 CAPE / SPX ERP 仅作非择时背景。
            </p>
          </MethodNote>
        </div>
      }
      divided={false}
    >
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {pillars.map((pillar) => {
          const st = PILLAR_STATE_STYLE[pillar.state] ?? PILLAR_STATE_STYLE.unknown
          const dest = PILLAR_DEST[pillar.key]
          const staleKeys = fallback ? pillar.metrics.map((m) => m.key).filter((k) => fallback.staleByCardKey.get(k)?.stale) : []
          const [lead, ...rest] = pillar.metrics
          const leadStale = lead ? Boolean(fallback?.staleByCardKey.get(lead.key)?.stale) : false
          const leadQuick = lead ? quickTicker(lead.key) : null
          return (
            <article key={pillar.key} aria-label={`${pillar.title}雷达卡`} data-pillar={pillar.key} className="flex flex-col overflow-hidden rounded-lg border border-border bg-surface transition-colors hover:border-border-strong">
              <div className={cn('h-0.5 w-full shrink-0', st.bar)} aria-hidden="true" />
              <div className="flex flex-1 flex-col gap-3 p-4">
                <div className="flex items-center justify-between gap-2">
                  <Link to={dest.to} title={dest.cta} className="inline-flex min-w-0 items-center gap-1 text-table font-semibold text-primary hover:text-info">
                    <span className="truncate">{pillar.title}</span>
                    <ArrowUpRight className="h-3.5 w-3.5 shrink-0 text-muted" aria-hidden="true" />
                  </Link>
                  <div className="flex shrink-0 items-center gap-1.5">
                    {staleKeys.length > 0 && (
                      <StatusBadge tone="stale" title={`含滞后输入：${staleKeys.join('、')}`}>
                        <Clock className="h-3 w-3" aria-hidden="true" />
                        <span>滞后</span>
                      </StatusBadge>
                    )}
                    <StatusBadge tone={STATE_TONE[pillar.state] ?? 'neutral'}>
                      <span className={cn('h-1.5 w-1.5 rounded-full', st.dot)} aria-hidden="true" />
                      <span>{pillar.state_label || st.label}</span>
                    </StatusBadge>
                  </div>
                </div>
                {lead ? (
                  <KpiMetric
                    label={
                      leadQuick ? (
                        <button type="button" onClick={() => openQuickFact(leadQuick)} title={`打开 ${leadQuick} 标的速览`} className="text-left text-secondary hover:text-info hover:underline">
                          {lead.label}
                        </button>
                      ) : lead.label
                    }
                    value={fmtMetric(lead)}
                    valueClassName={leadStale ? 'text-muted' : lead.state ? PILLAR_STATE_STYLE[lead.state].text : 'text-primary'}
                  />
                ) : (
                  <p className="text-table text-muted">暂无该支柱细分读数</p>
                )}
                {rest.length > 0 && (
                  <dl className="flex flex-col gap-1.5 border-t border-border pt-2.5 text-table tabular-nums">
                    {rest.map((m) => {
                      const ms = m.state ? PILLAR_STATE_STYLE[m.state] : null
                      const qt = quickTicker(m.key)
                      const isStale = Boolean(fallback?.staleByCardKey.get(m.key)?.stale)
                      return (
                        <div key={m.key} className="flex items-baseline justify-between gap-2">
                          <dt className="flex min-w-0 items-center gap-1.5 text-secondary">
                            {ms && <span className={cn('h-1.5 w-1.5 shrink-0 rounded-full', ms.dot)} aria-hidden="true" />}
                            {qt ? (
                              <button type="button" onClick={() => openQuickFact(qt)} title={`打开 ${qt} 标的速览`} className="truncate text-left hover:text-info hover:underline">
                                {m.label}
                              </button>
                            ) : (
                              <span className="truncate">{m.label}</span>
                            )}
                          </dt>
                          <dd className={cn('shrink-0 font-mono font-medium', isStale ? 'text-muted' : ms ? ms.text : 'text-primary')} title={m.as_of ? `截至 ${m.as_of}` : undefined}>
                            {fmtMetric(m)}
                          </dd>
                        </div>
                      )
                    })}
                  </dl>
                )}
              </div>
            </article>
          )
        })}
      </div>

      {slowCycleFootnote && (
        <section aria-label="慢周期估值注脚" className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1 rounded-md border border-dashed border-border bg-surface px-3.5 py-2 text-xs text-secondary tabular-nums">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <StatusBadge tone="neutral">慢周期注脚 · 非择时</StatusBadge>
            <span>
              CAPE <strong className="font-mono font-medium text-primary">{slowCycleFootnote.cape != null ? `${slowCycleFootnote.cape.toFixed(1)}×` : '—'}</strong>
              {slowCycleFootnote.cape_percentile != null && <span className="ml-1 text-muted">（分位 {slowCycleFootnote.cape_percentile.toFixed(0)}%）</span>}
            </span>
            <span className="text-border-strong">|</span>
            <span>SPX ERP <strong className="font-mono font-medium text-primary">{slowCycleFootnote.spx_erp_pct != null ? `${slowCycleFootnote.spx_erp_pct.toFixed(2)}%` : '—'}</strong></span>
          </div>
          <span className="text-muted">{slowCycleFootnote.disclaimer}</span>
        </section>
      )}
    </Section>
  )
}
