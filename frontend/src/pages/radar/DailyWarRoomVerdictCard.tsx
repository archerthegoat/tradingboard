import { AlertTriangle, ArrowRight, ExternalLink, Newspaper, Radio, Sparkles } from 'lucide-react'
import { Link } from 'react-router'
import { PILLAR_STATE_STYLE, type PillarRiskState, type RadarMarketAnchorModel } from '@/api/queries'
import { useAiWorkspace } from '@/components/AiWorkspaceContext'
import { AmbientSparklineSvg } from '@/components/charts/AmbientSparklineSvg'
import { CHART_COLORS } from '@/components/charts/chartTheme'
import { MethodologyPopover, StatusBadge } from '@/components/Primitives'
import { cn } from '@/lib/utils'
import { FUNDING_STATE_STYLE, isNum, STATE_TONE } from '@/pages/market/marketFormat'
import {
  formatCollateralBadgeCode,
  formatPillarLabel,
  formatPublishedTimeShort,
  POSTURE_STYLE,
  type RadarCollateralStateModel,
  type RadarDailyVerdict,
  type RadarMacroCatalyst,
  type RadarResolvedMarketVerdict,
  type RadarVolTermHysteresisModel,
  safeExternalUrl,
} from './radarContracts'

const NAV_LINKS = [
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

function VolTermHysteresisGauge({ volTerm }: { volTerm: RadarVolTermHysteresisModel }) {
  const total = Math.max(1, volTerm.unlock_required || 2)
  const filled = Math.max(0, Math.min(total, volTerm.contango_streak || 0))
  const label = volTerm.streak_label || `${filled}/${total}`
  const ratioText = isNum(volTerm.ratio) ? volTerm.ratio.toFixed(2) : '—'

  return (
    <div
      data-testid="vol-term-hysteresis-gauge"
      title={volTerm.summary_zh || `VIX/VIX3M=${ratioText} · 连续贴水解锁 ${label}`}
      className={cn(
        'inline-flex items-center gap-2 rounded-md border px-2.5 py-1 text-xs tabular-nums',
        volTerm.throttle_active
          ? 'border-amber-500/35 bg-amber-500/10 text-warn'
          : volTerm.tone === 'pos'
            ? 'border-emerald-500/30 bg-emerald-500/10 text-pos'
            : 'border-border-strong bg-canvas/80 text-secondary',
      )}
    >
      <span className="font-mono font-medium text-primary">vol_term {label}</span>
      <span aria-hidden="true" className="inline-flex items-center gap-0.5">
        {Array.from({ length: total }, (_, idx) => (
          <span
            key={idx}
            className={cn(
              'h-2.5 w-3 rounded-[2px]',
              idx < filled
                ? 'bg-emerald-400'
                : volTerm.throttle_active
                  ? 'bg-amber-400/30 ring-1 ring-amber-400/50'
                  : 'bg-elevated',
            )}
          />
        ))}
      </span>
      <span className="font-mono text-xs text-muted">
        {ratioText}
        {volTerm.throttle_active ? ' · 节流中' : volTerm.term_state === 'contango' ? ' · 贴水' : ''}
      </span>
    </div>
  )
}

/**
 * Layer 1 of the v8.0 Obsidian `/radar` Battle Desk:
 * - Razor-thin `#0A0D16` hairline layout (zero box-in-box nesting)
 * - `--text-hero` (36px) primary posture + `State 1/2/3` Collateral Badge + `vol_term 0/2` Hysteresis Gauge
 * - 4-Pillar macro status strip + 4 Macro Anchors (`SPX / VIX / HY_OAS / US10Y`)
 * - Top 3 GrokBot Macro Catalysts
 */
export function DailyWarRoomVerdictCard({
  dailyVerdict,
  marketVerdict,
  collateralState,
  volTermHysteresis,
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
  collateralState?: RadarCollateralStateModel | null
  volTermHysteresis?: RadarVolTermHysteresisModel | null
  rawFundingKey: string
  showFundingBadge: boolean
  macroCatalysts: readonly RadarMacroCatalyst[]
  promotedCount: number
  activeEventCount: number
  allEventCount: number
  asOf: string | null
}) {
  const { openCopilot } = useAiWorkspace()
  const fundingKey: keyof typeof FUNDING_STATE_STYLE =
    rawFundingKey in FUNDING_STATE_STYLE ? (rawFundingKey as keyof typeof FUNDING_STATE_STYLE) : 'unknown'
  const funding = FUNDING_STATE_STYLE[fundingKey]

  const postureStyle = dailyVerdict
    ? (POSTURE_STYLE[dailyVerdict.posture_code] ?? POSTURE_STYLE.balanced)
    : null
  const banner = dailyVerdict?.warning_banner ?? null
  const topCatalysts = macroCatalysts.slice(0, 3)
  const anchors = marketVerdict?.anchors ?? []
  const isStressed =
    dailyVerdict?.posture_code === 'defensive' ||
    collateralState?.state_code === 'state_2_centripetal' ||
    collateralState?.state_code === 'state_3_macro_washout'

  return (
    <section
      aria-label="实战雷达概览"
      data-tone={dailyVerdict?.posture_code === 'cautious' ? 'warn' : undefined}
      className={cn(
        'tb-plate flex flex-col overflow-hidden',
        postureStyle && `border-l-2 ${postureStyle.accent}`,
        isStressed && 'tb-glow-stress',
      )}
    >
      {/* Header Rail: Title + Collateral State 1/2/3 + vol_term 0/2 Hysteresis + Actions */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border px-5 py-3">
        <div className="flex flex-wrap items-center gap-2.5 tabular-nums">
          <h1 className="inline-flex items-center gap-2 text-heading font-semibold tracking-tight text-primary">
            <Radio className="h-4 w-4 text-pos" aria-hidden="true" />
            <span>今日作战决策台</span>
          </h1>
          {marketVerdict?.regimeLabel && (
            <StatusBadge tone={STATE_TONE[marketVerdict.overallState]}>{marketVerdict.regimeLabel}</StatusBadge>
          )}
          {showFundingBadge && <StatusBadge tone={funding.tone}>资金{funding.shortLabel}</StatusBadge>}
          {collateralState && (
            <span
              data-testid="collateral-state-badge"
              data-collateral-state={collateralState.state_code}
              title={collateralState.summary_zh}
              className="inline-flex items-center"
            >
              <StatusBadge tone={collateralState.tone}>
                {formatCollateralBadgeCode(collateralState.state_code)} · {collateralState.label_zh}
              </StatusBadge>
            </span>
          )}
          {volTermHysteresis && <VolTermHysteresisGauge volTerm={volTermHysteresis} />}
        </div>

        <div className="flex flex-wrap items-center gap-2 text-xs tabular-nums">
          <span className="text-secondary">
            已晋升策略 <strong className="font-mono text-primary">{promotedCount}</strong> · 预警模式{' '}
            <strong className="font-mono text-primary">
              {activeEventCount}/{allEventCount}
            </strong>
          </span>
          {asOf && <span className="font-mono text-muted">截至 {asOf}</span>}
          <button
            type="button"
            onClick={() =>
              openCopilot({
                prompt: '请结合今日实战雷达的宏观态势、抵押品状态、波动期限滞回与自选告警，给我 3 条今日优先核查清单。',
              })
            }
            className="inline-flex h-7 items-center gap-1.5 rounded-md border border-accent-violet/35 bg-accent-violet/10 px-2.5 font-medium text-primary transition-colors hover:border-accent-violet/65 hover:bg-accent-violet/18"
          >
            <span aria-hidden="true" className="text-accent-violet">
              ✦
            </span>
            <span>AI 解读雷达</span>
          </button>
          <MethodologyPopover
            label="口径"
            title="实战雷达口径与风控边界"
            items={[
              {
                label: 'Obsidian 今日作战决策台',
                detail:
                  '第 1 层汇总确定性宏观态势、抵押品三态机、vol_term 2 日滞回门控、四大锚点与 GrokBot 宏观催化；第 2 层聚合 AI 待审研报、实盘策略敞口与风险预警 Pattern；第 3 层提供自选作战清单与提醒中心。',
              },
              {
                label: '风险预警 Pattern 与策略边界',
                detail:
                  '宏观事件仅用于风险预警与底部历史赔率特征参考（非交易执行指令）；仅已通过完整门控并晋升的策略才具备实盘仓位信号。',
              },
              {
                label: '样本外零泄漏与纯只读',
                detail:
                  '样本内候选严禁渲染任何未揭封样本外曲线；Web 看板 100% 纯只读，所有写操作仅经 Copilot 确认卡授权。',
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

      {/* Hero Posture Row: 36px `--text-hero` Primary Posture + Headline + Concise Drivers */}
      {dailyVerdict && postureStyle && (
        <div aria-label="今日态势综合结论" className="flex flex-col gap-3 border-b border-border px-5 py-4">
          <div className="flex flex-wrap items-baseline justify-between gap-4">
            <div className="flex min-w-0 flex-wrap items-baseline gap-3.5">
              <span
                data-testid="daily-posture-badge"
                data-posture={dailyVerdict.posture_code}
                className={cn('text-hero font-semibold tracking-tight', postureStyle.heroText)}
              >
                {dailyVerdict.posture_label || postureStyle.label}
              </span>
              <p className="min-w-0 flex-1 text-body font-medium leading-snug text-primary">{dailyVerdict.headline}</p>
            </div>
            {collateralState && (collateralState.cashification_signals?.length ?? 0) > 0 && (
              <div className="flex flex-wrap items-center gap-1.5 text-xs">
                {collateralState.cashification_signals!.slice(0, 3).map((sig) => (
                  <StatusBadge key={sig} tone={collateralState.tone}>
                    {sig}
                  </StatusBadge>
                ))}
              </div>
            )}
          </div>

          {(dailyVerdict.drivers?.length ?? 0) > 0 && (
            <ul className="grid gap-1.5 text-xs text-secondary md:grid-cols-2">
              {(dailyVerdict.drivers ?? []).slice(0, 4).map((drv, idx) => (
                <li key={`${idx}-${drv.slice(0, 16)}`} className="flex items-start gap-2">
                  <span aria-hidden="true" className={cn('mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full', postureStyle.dot)} />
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
                'flex flex-wrap items-start justify-between gap-2 rounded-md border px-3 py-2 text-xs',
                banner.kind === 'bottom_fishing'
                  ? 'border-emerald-500/30 bg-emerald-500/[0.07] text-pos'
                  : banner.kind === 'mixed'
                    ? 'border-amber-500/30 bg-amber-500/[0.08] text-warn'
                    : 'border-rose-500/30 bg-rose-500/[0.08] text-neg',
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

      {/* Flat Hairline Telemetry Strip: 4-Pillar Status + 4 Macro Anchors */}
      {((marketVerdict && marketVerdict.pillars.length > 0) || anchors.length > 0) && (
        <div className="flex flex-col divide-y divide-border">
          {marketVerdict && marketVerdict.pillars.length > 0 && (
            <div
              role="region"
              aria-label="四支柱宏观状态条"
              className="flex flex-wrap items-center gap-x-5 gap-y-2 px-5 py-2.5 text-xs"
            >
              {marketVerdict.pillars.map((p) => {
                const st = PILLAR_STATE_STYLE[p.state] ?? PILLAR_STATE_STYLE.unknown
                return (
                  <Link
                    key={p.key}
                    to="/market"
                    title={`${p.title}：${p.stateLabel}`}
                    className="inline-flex items-center gap-1.5 text-primary transition-colors hover:text-info"
                  >
                    <span className={cn('h-2 w-2 rounded-full', st.dot)} aria-hidden="true" />
                    <span className="font-medium">{p.title}</span>
                    <span className={cn('text-xs font-medium', st.text)}>{p.stateLabel}</span>
                    {p.sparkline.length >= 2 && (
                      <AmbientSparklineSvg
                        values={p.sparkline}
                        color={sparkColorForState(p.state)}
                        width={40}
                        height={15}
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
              className="grid grid-cols-2 divide-y divide-border sm:divide-y-0 lg:grid-cols-4 lg:divide-x tabular-nums"
            >
              {anchors.map((anchor) => {
                const st = PILLAR_STATE_STYLE[anchor.state ?? 'unknown'] ?? PILLAR_STATE_STYLE.unknown
                const deltaText = formatAnchorDelta(anchor)
                return (
                  <Link
                    key={anchor.key}
                    to="/market"
                    aria-label={`宏观锚点 ${anchor.key}`}
                    className="flex items-center justify-between gap-2 px-5 py-2.5 text-xs transition-colors hover:bg-hover/45"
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
                        width={60}
                        height={20}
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
      )}

      {/* Top 3 GrokBot Macro Catalysts (Hairline Divided) */}
      {topCatalysts.length > 0 && (
        <div
          role="region"
          aria-label="GrokBot 宏观催化"
          className="flex flex-col border-t border-border"
        >
          <div className="flex items-center justify-between gap-2 border-b border-border/70 px-5 py-2 text-xs">
            <span className="inline-flex items-center gap-1.5 font-semibold text-primary">
              <Newspaper className="h-3.5 w-3.5 text-info" aria-hidden="true" />
              <span>GrokBot 宏观催化</span>
            </span>
            <span className="font-mono text-muted">Top {topCatalysts.length}</span>
          </div>
          <div className="grid divide-y divide-border lg:grid-cols-3 lg:divide-x lg:divide-y-0">
            {topCatalysts.map((cat) => {
              const sm = sentimentMeta(cat.sentiment)
              const pillarZh = formatPillarLabel(cat.pillar)
              const safeUrl = safeExternalUrl(cat.source_url)
              return (
                <article
                  key={cat.id}
                  aria-label={`宏观催化 ${cat.title}`}
                  className="flex flex-col justify-between gap-1.5 px-5 py-3 text-xs"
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
                  <div className="flex items-center justify-between gap-2 pt-1 text-xs text-muted">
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
