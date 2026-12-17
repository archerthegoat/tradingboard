import { AlertTriangle, ArrowRight, ExternalLink, Newspaper, Radio, Sparkles } from 'lucide-react'
import { Link } from 'react-router'
import { PILLAR_STATE_STYLE, type PillarRiskState, type RadarMarketAnchorModel } from '@/api/queries'
import { AmbientSparklineSvg } from '@/components/charts/AmbientSparklineSvg'
import { CHART_COLORS } from '@/components/charts/chartTheme'
import { MethodologyPopover, StatusBadge } from '@/components/Primitives'
import { cn } from '@/lib/utils'
import { FUNDING_STATE_STYLE, isNum, STATE_TONE } from '@/pages/market/marketFormat'
import {
  formatPillarLabel,
  formatPublishedTimeShort,
  POSTURE_STYLE,
  type RadarDailyVerdict,
  type RadarMacroCatalyst,
  type RadarResolvedMarketVerdict,
  safeExternalUrl,
} from './radarContracts'

const NAV_LINKS = [
  { to: '/valuation?filter=attention', label: '估值关注' },
  { to: '/market', label: '市场全景' },
  { to: '/quant', label: '量化验证' },
] as const

function sparkColorForState(state: PillarRiskState | null | undefined): string {
  if (state === 'high') return CHART_COLORS.neg
  if (state === 'alert') return CHART_COLORS.warn
  if (state === 'normal') return CHART_COLORS.info
  return CHART_COLORS.benchB
}

function formatAnchorValue(anchor: RadarMarketAnchorModel): string {
  if (!isNum(anchor.value)) return '—'
  const u = anchor.unit?.trim() ?? ''
  if (anchor.key === 'SPX') return anchor.value.toFixed(0)
  const digits = Math.abs(anchor.value) >= 100 ? 1 : 2
  return u ? `${anchor.value.toFixed(digits)}${u}` : anchor.value.toFixed(digits)
}

function formatAnchorDelta(anchor: RadarMarketAnchorModel): string | null {
  const d = isNum(anchor.change_1d) ? anchor.change_1d : isNum(anchor.change_1w) ? anchor.change_1w : null
  if (d == null) return null
  const suffix = isNum(anchor.change_1d) ? '1D' : '1W'
  const unit = anchor.key === 'SPX' ? '%' : anchor.unit?.trim() === '%' ? 'pp' : ''
  return `${suffix} ${d > 0 ? '+' : ''}${d.toFixed(2)}${unit}`
}

function sentimentMeta(sentiment: number): { dot: string; label: string; text: string } {
  if (sentiment > 0) return { dot: 'bg-emerald-400', label: '偏正面', text: 'text-pos' }
  if (sentiment < 0) return { dot: 'bg-rose-400', label: '偏谨慎', text: 'text-neg' }
  return { dot: 'bg-slate-400', label: '中性', text: 'text-secondary' }
}

/**
 * Layer 1 of the v7.0 `/radar` 3-Layer Battle Desk (今日作战决策台):
 * - Deterministic Daily Posture Verdict (`posture_label`, 1-line `headline`, 2-4 `drivers`, optional Warning Banner)
 * - 4-Pillar macro status strip + 4 Macro Anchors (`SPX / VIX / HY_OAS / US10Y` sparkline pills)
 * - Top 3 GrokBot Macro Catalysts with sentiment dots & source links
 */
export function DailyWarRoomVerdictCard({
  dailyVerdict,
  marketVerdict,
  rawFundingKey,
  showFundingBadge,
  macroCatalysts,
  promotedCount,
  activeEventCount,
  allEventCount,
  asOf,
}: {
  dailyVerdict: RadarDailyVerdict | null
  marketVerdict: RadarResolvedMarketVerdict | null
  rawFundingKey: string
  showFundingBadge: boolean
  macroCatalysts: readonly RadarMacroCatalyst[]
  promotedCount: number
  activeEventCount: number
  allEventCount: number
  asOf: string | null
}) {
  const fundingKey: keyof typeof FUNDING_STATE_STYLE =
    rawFundingKey in FUNDING_STATE_STYLE ? (rawFundingKey as keyof typeof FUNDING_STATE_STYLE) : 'unknown'
  const funding = FUNDING_STATE_STYLE[fundingKey]

  const postureStyle = dailyVerdict
    ? (POSTURE_STYLE[dailyVerdict.posture_code] ?? POSTURE_STYLE.balanced)
    : null
  const banner = dailyVerdict?.warning_banner ?? null
  const topCatalysts = macroCatalysts.slice(0, 3)
  const anchors = marketVerdict?.anchors ?? []

  return (
    <section
      aria-label="实战雷达概览"
      className={cn(
        'tb-glass flex flex-col gap-3.5 rounded-xl p-4',
        postureStyle && `border-l-2 ${postureStyle.accent}`,
      )}
    >
      {/* Row 1: Cockpit Title + Posture Badge + Funding/Regime + Counters + Nav */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2.5 tabular-nums">
          <h1 className="inline-flex items-center gap-2 text-heading font-semibold tracking-tight text-primary">
            <Radio className="h-4 w-4 text-pos" aria-hidden="true" />
            <span>今日作战决策台</span>
          </h1>
          {dailyVerdict && postureStyle && (
            <span
              data-testid="daily-posture-badge"
              data-posture={dailyVerdict.posture_code}
              className={cn(
                'inline-flex items-center gap-1.5 rounded-md border px-2.5 py-0.5 text-xs font-semibold',
                postureStyle.ring,
              )}
            >
              <span aria-hidden="true" className={cn('h-2 w-2 rounded-full', postureStyle.dot)} />
              <span>{dailyVerdict.posture_label || postureStyle.label}</span>
            </span>
          )}
          {marketVerdict?.regimeLabel && (
            <StatusBadge tone={STATE_TONE[marketVerdict.overallState]}>{marketVerdict.regimeLabel}</StatusBadge>
          )}
          {showFundingBadge && <StatusBadge tone={funding.tone}>资金{funding.shortLabel}</StatusBadge>}
        </div>

        <div className="flex flex-wrap items-center gap-2 text-xs tabular-nums">
          <span className="text-secondary">
            已晋升策略 <strong className="font-mono text-primary">{promotedCount}</strong> · 预警模式{' '}
            <strong className="font-mono text-primary">
              {activeEventCount}/{allEventCount}
            </strong>
          </span>
          {asOf && <span className="font-mono text-muted">截至 {asOf}</span>}
          <MethodologyPopover
            label="口径"
            title="实战雷达口径与风控边界"
            items={[
              {
                label: '三层今日作战决策台',
                detail:
                  '第 1 层汇总确定性宏观态势、四大锚点与 GrokBot 宏观催化；第 2 层聚合实盘/样本内策略暴露与风险预警 Pattern；第 3 层跟踪自选观察池个股条件提醒。',
              },
              {
                label: '风险预警 Pattern 与策略边界',
                detail:
                  '宏观事件仅用于风险预警与底部历史赔率特征参考（非交易执行指令）；仅已通过完整门控并晋升的策略才具备实盘仓位信号。',
              },
              {
                label: '样本外零泄漏与纯只读',
                detail:
                  'Top Dev 观察名单仅展示截断至样本内末日的单点暴露，严禁渲染任何样本外曲线；Web 看板 100% 纯只读。',
              },
            ]}
          />
          {NAV_LINKS.map((l) => (
            <Link
              key={l.to}
              to={l.to}
              className="inline-flex h-7 items-center gap-1 rounded-md border border-border-strong bg-canvas/85 px-2.5 font-medium text-secondary transition-colors hover:bg-hover hover:text-primary"
            >
              <span>{l.label}</span>
              <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
            </Link>
          ))}
        </div>
      </div>

      {/* Row 2: Deterministic Daily Verdict Headline + 2-4 Drivers + Optional Warning Banner */}
      {dailyVerdict && (
        <div
          aria-label="今日态势综合结论"
          className="flex flex-col gap-2.5 rounded-lg border border-border bg-canvas/80 px-3.5 py-3"
        >
          <p className="text-body font-semibold text-primary">{dailyVerdict.headline}</p>
          {(dailyVerdict.drivers?.length ?? 0) > 0 && (
            <ul className="grid gap-1.5 text-xs text-secondary md:grid-cols-2">
              {(dailyVerdict.drivers ?? []).slice(0, 4).map((drv, idx) => (
                <li key={`${idx}-${drv.slice(0, 16)}`} className="flex items-start gap-2">
                  <span aria-hidden="true" className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-sky-400/80" />
                  <span className="leading-relaxed">{drv}</span>
                </li>
              ))}
            </ul>
          )}

          {banner && (
            <div
              role="status"
              aria-label="风险与抄底模式横幅"
              className={cn(
                'mt-0.5 flex flex-wrap items-start justify-between gap-2 rounded-lg border px-3 py-2 text-xs',
                banner.kind === 'bottom_fishing'
                  ? 'border-emerald-500/35 bg-emerald-500/10 text-pos'
                  : banner.kind === 'mixed'
                    ? 'border-amber-500/35 bg-amber-500/12 text-warn'
                    : 'border-rose-500/35 bg-rose-500/12 text-neg',
              )}
            >
              <div className="flex min-w-0 items-start gap-2">
                {banner.kind === 'bottom_fishing' ? (
                  <Sparkles className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                ) : (
                  <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                )}
                <div className="min-w-0 space-y-0.5">
                  <div className="font-semibold">
                    {banner.title}
                    <span className="ml-2 font-normal text-secondary">（Pattern 参考 · 非交易执行）</span>
                  </div>
                  <p className="text-primary/90">{banner.detail}</p>
                </div>
              </div>
              <StatusBadge
                tone={banner.kind === 'bottom_fishing' ? 'pos' : banner.kind === 'mixed' ? 'warn' : 'neg'}
              >
                {banner.count} 项触发
              </StatusBadge>
            </div>
          )}
        </div>
      )}

      {/* Row 3: 4-Pillar Status Strip + 4 Macro Anchor Sparkline Pills (SPX / VIX / HY_OAS / US10Y) */}
      <div className="flex flex-col gap-2.5">
        {marketVerdict && marketVerdict.pillars.length > 0 && (
          <div
            role="region"
            aria-label="四支柱宏观状态条"
            className="flex flex-wrap items-center gap-1.5 text-xs"
          >
            {marketVerdict.pillars.map((p) => {
              const st = PILLAR_STATE_STYLE[p.state] ?? PILLAR_STATE_STYLE.unknown
              return (
                <Link
                  key={p.key}
                  to="/market"
                  title={`${p.title}：${p.stateLabel}`}
                  className="inline-flex items-center gap-1.5 rounded-md border border-border bg-canvas/85 px-2.5 py-1 text-primary transition-colors hover:border-border-strong hover:bg-hover"
                >
                  <span className={cn('h-2 w-2 rounded-full', st.dot)} aria-hidden="true" />
                  <span className="font-medium">{p.title}</span>
                  <span className={cn('text-xs font-medium', st.text)}>{p.stateLabel}</span>
                  {p.sparkline.length >= 2 && (
                    <AmbientSparklineSvg
                      values={p.sparkline}
                      color={sparkColorForState(p.state)}
                      width={42}
                      height={16}
                      showEndDot={false}
                      interactive={false}
                      glow={false}
                      ariaLabel={`${p.title} 30日走势`}
                    />
                  )}
                </Link>
              )
            })}
          </div>
        )}

        {anchors.length > 0 && (
          <div
            role="region"
            aria-label="四大宏观锚点"
            className="grid grid-cols-2 gap-2.5 lg:grid-cols-4 tabular-nums"
          >
            {anchors.map((anchor) => {
              const st = PILLAR_STATE_STYLE[anchor.state ?? 'unknown'] ?? PILLAR_STATE_STYLE.unknown
              const deltaText = formatAnchorDelta(anchor)
              return (
                <Link
                  key={anchor.key}
                  to="/market"
                  aria-label={`宏观锚点 ${anchor.key}`}
                  className="flex items-center justify-between gap-2 rounded-lg border border-border bg-canvas/85 px-3 py-2 text-xs transition-colors hover:border-border-strong hover:bg-hover/60"
                >
                  <div className="min-w-0">
                    <div className="flex items-center gap-1.5">
                      <span className={cn('h-2 w-2 shrink-0 rounded-full', st.dot)} aria-hidden="true" />
                      <span className="font-mono font-semibold text-primary">{anchor.key}</span>
                      <span className="truncate text-muted">{anchor.label}</span>
                    </div>
                    <div className="mt-0.5 flex items-baseline gap-2 font-mono">
                      <span className="text-table font-semibold text-primary">{formatAnchorValue(anchor)}</span>
                      {deltaText && <span className="text-xs text-secondary">{deltaText}</span>}
                    </div>
                  </div>
                  {anchor.sparkline && anchor.sparkline.length >= 2 && (
                    <AmbientSparklineSvg
                      values={anchor.sparkline}
                      color={sparkColorForState(anchor.state)}
                      width={64}
                      height={22}
                      showEndDot={false}
                      interactive={false}
                      glow={false}
                      ariaLabel={`${anchor.key} 近期走势`}
                    />
                  )}
                </Link>
              )
            })}
          </div>
        )}
      </div>

      {/* Row 4: Top 3 GrokBot Macro Catalysts */}
      {topCatalysts.length > 0 && (
        <div
          role="region"
          aria-label="GrokBot 宏观催化"
          className="flex flex-col gap-2 border-t border-border pt-3"
        >
          <div className="flex items-center justify-between gap-2 text-xs">
            <span className="inline-flex items-center gap-1.5 font-semibold text-primary">
              <Newspaper className="h-3.5 w-3.5 text-info" aria-hidden="true" />
              <span>GrokBot 宏观催化</span>
            </span>
            <span className="font-mono text-muted">Top {topCatalysts.length}</span>
          </div>
          <div className="grid gap-2.5 lg:grid-cols-3">
            {topCatalysts.map((cat) => {
              const sm = sentimentMeta(cat.sentiment)
              const pillarZh = formatPillarLabel(cat.pillar)
              const safeUrl = safeExternalUrl(cat.source_url)
              return (
                <article
                  key={cat.id}
                  aria-label={`宏观催化 ${cat.title}`}
                  className="flex flex-col justify-between gap-1.5 rounded-lg border border-border bg-canvas/85 p-3 text-xs"
                >
                  <div className="space-y-1">
                    <div className="flex items-center justify-between gap-2">
                      <span className="inline-flex items-center gap-1.5">
                        <span className={cn('h-2 w-2 rounded-full', sm.dot)} aria-hidden="true" />
                        <span className={cn('font-medium', sm.text)}>{sm.label}</span>
                        {pillarZh && <StatusBadge tone="neutral">{pillarZh}</StatusBadge>}
                      </span>
                      <span className="font-mono text-muted" aria-label={`重要度 ${cat.importance}`}>
                        {'★'.repeat(Math.max(1, Math.min(3, cat.importance)))}
                      </span>
                    </div>
                    <h3 className="line-clamp-1 text-table font-semibold text-primary" title={cat.title}>
                      {cat.title}
                    </h3>
                    <p className="line-clamp-2 leading-relaxed text-secondary">{cat.summary}</p>
                  </div>
                  <div className="flex items-center justify-between gap-2 border-t border-border/70 pt-1.5 text-xs text-muted">
                    <span className="truncate font-mono">
                      {cat.source_name}
                      {cat.published_at ? ` · ${formatPublishedTimeShort(cat.published_at)}` : ''}
                    </span>
                    {safeUrl && (
                      <a
                        href={safeUrl}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="inline-flex shrink-0 items-center gap-1 font-medium text-info hover:underline"
                      >
                        <span>来源</span>
                        <ExternalLink className="h-3 w-3" aria-hidden="true" />
                      </a>
                    )}
                  </div>
                </article>
              )
            })}
          </div>
        </div>
      )}
    </section>
  )
}
