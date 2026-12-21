import { AlertTriangle, ArrowRight, Info } from 'lucide-react'
import { Link } from 'react-router'
import { PILLAR_STATE_STYLE } from '@/api/queries'
import { MethodologyPopover, StatusBadge } from '@/components/Primitives'
import { cn } from '@/lib/utils'
import { FUNDING_STATE_STYLE, isNum, STATE_TONE } from '@/pages/market/marketFormat'
import {
  formatCollateralBadgeCode,
  POSTURE_STYLE,
  type RadarCollateralStateModel,
  type RadarDailyVerdict,
  type RadarResolvedMarketVerdict,
  type RadarVolTermHysteresisModel,
} from './radarContracts'

function VolTermHysteresisCompact({ volTerm }: { volTerm: RadarVolTermHysteresisModel }) {
  const total = Math.max(1, volTerm.unlock_required || 2)
  const filled = Math.max(0, Math.min(total, volTerm.contango_streak || 0))
  const label = volTerm.streak_label || `${filled}/${total}`
  const ratioText = isNum(volTerm.ratio) ? volTerm.ratio.toFixed(2) : '—'

  return (
    <span
      data-testid="vol-term-hysteresis-gauge"
      title={volTerm.summary_zh || `VIX/VIX3M=${ratioText} · 2日滞回解锁 ${label}`}
      className={cn(
        'inline-flex items-center gap-1.5 whitespace-nowrap text-xs tabular-nums',
        volTerm.throttle_active
          ? 'text-warn'
          : volTerm.tone === 'pos'
            ? 'text-pos'
            : 'text-secondary',
      )}
    >
      <span className="font-mono font-medium text-primary">VIX/VIX3M {label}</span>
      <span aria-hidden="true" className="inline-flex items-center gap-0.5">
        {Array.from({ length: total }, (_, idx) => (
          <span
            key={idx}
            className={cn(
              'h-2 w-2 rounded-[2px]',
              idx < filled
                ? 'bg-pos'
                : volTerm.throttle_active
                  ? 'bg-warn/30 ring-1 ring-warn/50'
                  : 'bg-white/15',
            )}
          />
        ))}
      </span>
      <span className="font-mono text-muted">
        {ratioText}
        {volTerm.throttle_active ? '·节流' : volTerm.term_state === 'backwardation' ? '·倒挂' : ''}
      </span>
    </span>
  )
}

/**
 * Top 64px Frosted Macro HUD Ribbon for Tab 1 (今日决策 / `/radar`):
 * Compact single-plate telemetry strip:
 * `[Posture Verdict + 1-line thesis] | [State 1/2/3 · VIX/VIX3M X/2 · 4-Pillar Status Dots] | [策略目标暴露 XX%] | [asOf · 市场归因 →]`
 */
export function DailyWarRoomVerdictCard({
  dailyVerdict,
  marketVerdict,
  collateralState,
  volTermHysteresis,
  rawFundingKey,
  showFundingBadge,
  combinedExposurePct = null,
  asOf,
}: {
  dailyVerdict: RadarDailyVerdict | null
  marketVerdict: RadarResolvedMarketVerdict | null
  collateralState?: RadarCollateralStateModel | null
  volTermHysteresis?: RadarVolTermHysteresisModel | null
  rawFundingKey: string
  showFundingBadge: boolean
  combinedExposurePct?: number | null
  asOf: string | null
}) {
  const fundingKey: keyof typeof FUNDING_STATE_STYLE =
    rawFundingKey in FUNDING_STATE_STYLE ? (rawFundingKey as keyof typeof FUNDING_STATE_STYLE) : 'unknown'
  const funding = FUNDING_STATE_STYLE[fundingKey]

  const postureStyle = dailyVerdict
    ? (POSTURE_STYLE[dailyVerdict.posture_code] ?? POSTURE_STYLE.balanced)
    : null
  const banner = dailyVerdict?.warning_banner ?? null
  const pillars = marketVerdict?.pillars ?? []
  const isStressed =
    dailyVerdict?.posture_code === 'defensive' ||
    collateralState?.state_code === 'state_2_centripetal' ||
    collateralState?.state_code === 'state_3_macro_washout'

  const postureText = dailyVerdict
    ? dailyVerdict.posture_label || postureStyle?.label || '常态均衡'
    : marketVerdict?.regimeLabel || '宏观监测'
  const rawThesis = dailyVerdict?.headline?.trim() || ''
  const thesisText = rawThesis && rawThesis !== postureText ? rawThesis : ''

  const targetLabel = isNum(combinedExposurePct) ? `${combinedExposurePct.toFixed(0)}%` : '—'

  return (
    <section
      aria-label="实战雷达概览"
      data-testid="radar-macro-hud-ribbon"
      data-tone={dailyVerdict?.posture_code === 'cautious' ? 'warn' : undefined}
      className={cn(
        'tb-plate flex flex-col overflow-hidden',
        postureStyle && `border-l-2 ${postureStyle.accent}`,
        isStressed && 'tb-glow-stress',
      )}
    >
      {/* Two-Tier Frosted Macro HUD Ribbon (prevents hero verdict colliding with State/Gates pills) */}
      <div className="flex flex-col gap-2.5 px-6 py-3.5 tabular-nums">
        {/* Tier 1: Posture Verdict dot + Regime/Funding badges + Right Exposure & Attribution Links */}
        <div className="flex flex-wrap items-center justify-between gap-x-5 gap-y-2">
          <div className="flex min-w-0 flex-wrap items-center gap-2.5">
            <h1 className="sr-only">今日决策宏观总览</h1>
            <span
              aria-hidden="true"
              className={cn(
                'h-2 w-2 shrink-0 rounded-full',
                postureStyle ? postureStyle.dot : 'bg-slate-400',
                isStressed
                  ? 'ring-4 ring-neg/15'
                  : dailyVerdict?.posture_code === 'cautious'
                    ? 'ring-4 ring-warn/15'
                    : dailyVerdict?.posture_code === 'offensive'
                      ? 'ring-4 ring-pos/15'
                      : 'ring-4 ring-info/12',
              )}
            />
            <span
              data-testid="daily-posture-badge"
              data-posture={dailyVerdict?.posture_code ?? 'unknown'}
              className={cn(
                'shrink-0 text-heading font-semibold tracking-tight whitespace-nowrap',
                postureStyle ? postureStyle.heroText : 'text-primary',
              )}
            >
              {postureText}
            </span>
            {marketVerdict?.regimeLabel && dailyVerdict && (
              <StatusBadge tone={STATE_TONE[marketVerdict.overallState]} className="shrink-0 whitespace-nowrap">
                {marketVerdict.regimeLabel}
              </StatusBadge>
            )}
            {showFundingBadge && fundingKey !== 'unknown' && (
              <StatusBadge tone={funding.tone} className="shrink-0 whitespace-nowrap">
                资金{funding.shortLabel}
              </StatusBadge>
            )}
          </div>

          <div className="flex shrink-0 flex-wrap items-center gap-3 text-xs">
            <Link
              to="/quant?tab=strategies"
              data-testid="hud-exposure-comparison"
              className="inline-flex items-center gap-1.5 whitespace-nowrap text-secondary transition-colors hover:text-primary"
            >
              <span>
                策略目标暴露 <strong className="font-mono font-semibold text-info">{targetLabel}</strong>
              </span>
            </Link>
            <span aria-hidden="true" className="h-4 w-px bg-white/[0.08]" />
            {asOf && <span className="font-mono whitespace-nowrap text-muted">{asOf}</span>}
            <MethodologyPopover
              label="口径"
              title="今日决策宏观口径"
              items={[
                {
                  label: '宏观姿态与门控',
                  detail:
                    '顶部 HUD 汇总确定性宏观姿态、抵押品三态机、VIX/VIX3M 2 日滞回解锁与盘后四柱状态；完整归因与走势见市场归因页。',
                },
                {
                  label: '策略目标暴露',
                  detail: '策略目标暴露来自已通过完整门控并上线的量化组合敞口信号。',
                },
                {
                  label: '纯只读与样本外边界',
                  detail:
                    'Web 看板 100% 纯只读；样本内候选严禁展示未解封样本外曲线；写操作仅经 AI 助手确认卡授权。',
                },
              ]}
            />
            <Link
              to="/market"
              aria-label="查看市场归因"
              className="inline-flex items-center gap-1 font-medium whitespace-nowrap text-info transition-colors hover:text-primary"
            >
              <span>市场归因</span>
              <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
            </Link>
          </div>
        </div>

        {/* Tier 2: Concise Thesis + Macro Gate Telemetry Pills separated by 1px vertical hairlines */}
        {(thesisText || collateralState || volTermHysteresis || pillars.length > 0) && (
          <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 border-t border-white/[0.06] pt-2.5 text-xs">
            {thesisText ? (
              <p
                data-testid="hud-thesis-line"
                title={thesisText}
                className="min-w-0 flex-1 text-table leading-snug text-secondary"
              >
                {thesisText}
              </p>
            ) : (
              <span />
            )}

            {(collateralState || volTermHysteresis || pillars.length > 0) && (
              <div
                aria-label="宏观状态门控条"
                className="flex shrink-0 flex-wrap items-center gap-3 text-xs"
              >
                {collateralState && (
                  <span
                    data-testid="collateral-state-badge"
                    data-collateral-state={collateralState.state_code}
                    title={collateralState.summary_zh}
                    className={cn(
                      'inline-flex items-center gap-1.5 whitespace-nowrap font-medium',
                      collateralState.tone === 'neg'
                        ? 'text-neg'
                        : collateralState.tone === 'warn'
                          ? 'text-warn'
                          : collateralState.tone === 'pos'
                            ? 'text-pos'
                            : 'text-secondary',
                    )}
                  >
                    <span
                      aria-hidden="true"
                      className={cn(
                        'h-1.5 w-1.5 rounded-full',
                        collateralState.tone === 'neg'
                          ? 'bg-neg'
                          : collateralState.tone === 'warn'
                            ? 'bg-warn'
                            : collateralState.tone === 'pos'
                              ? 'bg-pos'
                              : 'bg-slate-400',
                      )}
                    />
                    <span>
                      {formatCollateralBadgeCode(collateralState.state_code)} · {collateralState.label_zh}
                    </span>
                  </span>
                )}

                {collateralState && volTermHysteresis && (
                  <span aria-hidden="true" className="h-4 w-px bg-white/[0.08]" />
                )}

                {volTermHysteresis && <VolTermHysteresisCompact volTerm={volTermHysteresis} />}

                {(collateralState || volTermHysteresis) && pillars.length > 0 && (
                  <span aria-hidden="true" className="h-4 w-px bg-white/[0.08]" />
                )}

                {pillars.length > 0 && (
                  <Link
                    to="/market"
                    aria-label="盘后四柱确认摘要"
                    title={pillars
                      .slice(0, 4)
                      .map((p) => `${p.title}: ${p.stateLabel}`)
                      .join(' · ')}
                    className="inline-flex items-center gap-1.5 whitespace-nowrap text-xs text-secondary transition-colors hover:text-primary"
                  >
                    <span className="text-muted">四柱</span>
                    <span className="inline-flex items-center gap-1">
                      {pillars.slice(0, 4).map((p) => {
                        const st = PILLAR_STATE_STYLE[p.state] ?? PILLAR_STATE_STYLE.unknown
                        return (
                          <span
                            key={p.key}
                            title={`${p.title}：${p.stateLabel}`}
                            className="inline-flex items-center gap-1"
                          >
                            <span className={cn('h-2 w-2 rounded-full', st.dot)} aria-hidden="true" />
                            <span className="sr-only">
                              {p.title} {p.stateLabel}
                            </span>
                          </span>
                        )
                      })}
                    </span>
                  </Link>
                )}
              </div>
            )}
          </div>
        )}
      </div>

      {/* Optional Compact Warning Banner (only when historical risk/bottom-fishing banner is active) */}
      {banner && (
        <div
          role="status"
          aria-label="历史风险与低位特征横幅"
          className={cn(
            'flex flex-wrap items-center justify-between gap-2 border-t border-white/[0.07] px-6 py-2 text-xs',
            banner.kind === 'bottom_fishing'
              ? 'bg-pos/[0.045] text-pos'
              : banner.kind === 'mixed'
                ? 'bg-warn/[0.045] text-warn'
                : 'bg-neg/[0.055] text-neg',
          )}
        >
          <div className="flex min-w-0 flex-wrap items-center gap-2">
            {banner.kind === 'bottom_fishing' ? (
              <Info className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            ) : (
              <AlertTriangle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            )}
            <span className="shrink-0 font-semibold whitespace-nowrap">{banner.title}</span>
            <span className="min-w-0 truncate text-primary/85">{banner.detail}</span>
            <span className="shrink-0 whitespace-nowrap text-secondary">（仅统计参考）</span>
          </div>
          <span className="shrink-0 font-mono font-semibold whitespace-nowrap">{banner.count} 项触发</span>
        </div>
      )}
    </section>
  )
}
