import { AlertTriangle, ArrowRight, Info, Radio } from 'lucide-react'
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
  type RadarMacroCatalyst,
  type RadarResolvedMarketVerdict,
  type RadarVolTermHysteresisModel,
} from './radarContracts'

function VolTermHysteresisGauge({ volTerm }: { volTerm: RadarVolTermHysteresisModel }) {
  const total = Math.max(1, volTerm.unlock_required || 2)
  const filled = Math.max(0, Math.min(total, volTerm.contango_streak || 0))
  const label = volTerm.streak_label || `${filled}/${total}`
  const ratioText = isNum(volTerm.ratio) ? volTerm.ratio.toFixed(2) : '—'

  return (
    <div
      data-testid="vol-term-hysteresis-gauge"
      title={volTerm.summary_zh || `VIX/VIX3M=${ratioText} · VIX期限结构（远高近低）解锁 ${label}`}
      className={cn(
        'inline-flex items-center gap-2 text-xs tabular-nums',
        volTerm.throttle_active
          ? 'text-warn'
          : volTerm.tone === 'pos'
            ? 'text-pos'
            : 'text-secondary',
      )}
    >
      <span className="font-medium text-primary">VIX期限结构（远高近低）解锁 {label}</span>
      <span aria-hidden="true" className="inline-flex items-center gap-0.5">
        {Array.from({ length: total }, (_, idx) => (
          <span
            key={idx}
            className={cn(
              'h-2 w-2.5 rounded-[2px]',
              idx < filled
                ? 'bg-pos'
                : volTerm.throttle_active
                  ? 'bg-warn/30 ring-1 ring-warn/50'
                  : 'bg-white/10',
            )}
          />
        ))}
      </span>
      <span className="font-mono text-xs text-muted">
        {ratioText}
        {volTerm.throttle_active ? ' · 节流中' : volTerm.term_state === 'backwardation' ? ' · 近高远低' : ''}
      </span>
    </div>
  )
}

/**
 * Compact 2-Row Macro Posture Header for Tab 1 (今日决策 / Radar):
 * - Row 1: Title ("今日宏观与监控概览") + <=2 StatusBadge pills + asOf + quiet "查看市场归因 →" link (/market)
 * - Row 2: Verdict headline + 2-3 drivers + compact 1-line status pills
 *   (Collateral State, VIX期限结构（远高近低）解锁 X/2, Post-Close 4-Column Confirmation) + optional Warning Banner.
 * - Duplicate 4-pillar sparkline strip & 4-anchor sparkline grid removed (owned by /market).
 */
export function DailyWarRoomVerdictCard({
  dailyVerdict,
  marketVerdict,
  collateralState,
  volTermHysteresis,
  rawFundingKey,
  showFundingBadge,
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
  macroCatalysts?: readonly RadarMacroCatalyst[]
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
  const pillars = marketVerdict?.pillars ?? []
  const isStressed =
    dailyVerdict?.posture_code === 'defensive' ||
    collateralState?.state_code === 'state_2_centripetal' ||
    collateralState?.state_code === 'state_3_macro_washout'

  // Cap header StatusBadge pills to <= 2
  const showRegimePill = Boolean(marketVerdict?.regimeLabel)
  const showHeaderFundingPill = showFundingBadge && (!showRegimePill || fundingKey !== 'unknown')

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
      {/* Row 1: Editorial Frosted-Quartz Header Rail (<= 2 StatusBadge pills) */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-white/10 px-6 py-3">
        <div className="flex flex-wrap items-center gap-2.5 tabular-nums">
          <h1 className="inline-flex items-center gap-2 text-table font-medium tracking-tight text-secondary">
            <Radio className="h-3.5 w-3.5 text-pos" aria-hidden="true" />
            <span>今日宏观与监控概览</span>
          </h1>
          {showRegimePill && marketVerdict?.regimeLabel && (
            <StatusBadge tone={STATE_TONE[marketVerdict.overallState]}>{marketVerdict.regimeLabel}</StatusBadge>
          )}
          {showHeaderFundingPill && <StatusBadge tone={funding.tone}>资金{funding.shortLabel}</StatusBadge>}
        </div>

        <div className="flex flex-wrap items-center gap-3 text-xs tabular-nums">
          <span className="text-secondary">
            已上线策略 <strong className="font-mono font-medium text-primary">{promotedCount}</strong>
          </span>
          <span aria-hidden="true" className="h-3.5 w-px bg-white/10" />
          <span className="text-secondary">
            历史特征{' '}
            <strong className="font-mono font-medium text-primary">
              {activeEventCount}/{allEventCount}
            </strong>
          </span>
          {asOf && (
            <>
              <span aria-hidden="true" className="h-3.5 w-px bg-white/10" />
              <span className="font-mono text-muted">截至 {asOf}</span>
            </>
          )}
          <MethodologyPopover
            label="口径"
            title="今日宏观与监控口径"
            items={[
              {
                label: '宏观姿态与状态门控',
                detail:
                  '顶部 2 行汇总确定性宏观姿态、抵押品三态机、VIX 期限结构 2 日滞回解锁门控与盘后四柱确认；完整四柱走势与锚点归因请前往市场全景。',
              },
              {
                label: '历史统计特征与策略边界',
                detail:
                  '历史风险特征与历史低位特征仅作统计参考（非交易执行指令）；仅已通过完整门控并上线的策略才具备目标敞口信号。',
              },
              {
                label: '样本外零泄漏与纯只读',
                detail:
                  'Web 看板 100% 纯只读；样本内候选严禁展示未解封样本外曲线；写操作仅经 AI 助手确认卡授权。',
              },
            ]}
          />
          <Link
            to="/market"
            className="inline-flex items-center gap-1 font-medium text-info transition-colors hover:text-primary"
          >
            <span>查看市场归因</span>
            <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
          </Link>
        </div>
      </div>

      {/* Row 2: Swiss-Light Editorial Posture Headline + Hairline-Separated Telemetry */}
      <div aria-label="今日态势综合结论" className="flex flex-col gap-4 px-6 py-5">
        {dailyVerdict && postureStyle && (
          <div className="flex flex-wrap items-baseline gap-4">
            <span
              data-testid="daily-posture-badge"
              data-posture={dailyVerdict.posture_code}
              className={cn('text-3xl font-light tracking-[-0.03em]', postureStyle.heroText)}
            >
              {dailyVerdict.posture_label || postureStyle.label}
            </span>
            <p className="min-w-0 flex-1 text-body leading-relaxed text-secondary">{dailyVerdict.headline}</p>
          </div>
        )}

        {dailyVerdict && (dailyVerdict.drivers?.length ?? 0) > 0 && (
          <ul className="grid gap-3 border-t border-white/10 pt-3.5 text-xs text-secondary md:grid-cols-3">
            {(dailyVerdict.drivers ?? []).slice(0, 3).map((drv, idx) => (
              <li key={`${idx}-${drv.slice(0, 16)}`} className="flex items-start gap-2.5">
                <span
                  aria-hidden="true"
                  className={cn('mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full', postureStyle?.dot ?? 'bg-info')}
                />
                <span className="leading-relaxed">{drv}</span>
              </li>
            ))}
          </ul>
        )}

        {/* Hairline-Separated Macro Gate Telemetry (ZERO box-in-box clutter) */}
        {(collateralState || volTermHysteresis || pillars.length > 0) && (
          <div
            aria-label="宏观状态门控条"
            className="flex flex-wrap items-center gap-x-5 gap-y-2 border-t border-white/10 pt-3.5 text-xs tabular-nums"
          >
            {collateralState && (
              <span
                data-testid="collateral-state-badge"
                data-collateral-state={collateralState.state_code}
                title={collateralState.summary_zh}
                className={cn(
                  'inline-flex items-center gap-1.5 text-xs font-medium',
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
                {(collateralState.cashification_signals?.length ?? 0) > 0 && (
                  <span className="text-muted">
                    ({collateralState.cashification_signals!.slice(0, 2).join(' / ')})
                  </span>
                )}
              </span>
            )}

            {collateralState && volTermHysteresis && <span aria-hidden="true" className="h-3.5 w-px bg-white/12" />}

            {volTermHysteresis && <VolTermHysteresisGauge volTerm={volTermHysteresis} />}

            {(collateralState || volTermHysteresis) && pillars.length > 0 && (
              <span aria-hidden="true" className="h-3.5 w-px bg-white/12" />
            )}

            {pillars.length > 0 && (
              <Link
                to="/market"
                aria-label="盘后四柱确认摘要"
                className="inline-flex flex-wrap items-center gap-2.5 text-xs text-secondary transition-colors hover:text-primary"
              >
                <span className="font-medium text-muted">盘后四柱确认</span>
                {pillars.slice(0, 4).map((p) => {
                  const st = PILLAR_STATE_STYLE[p.state] ?? PILLAR_STATE_STYLE.unknown
                  return (
                    <span key={p.key} className="inline-flex items-center gap-1">
                      <span className={cn('h-1.5 w-1.5 rounded-full', st.dot)} aria-hidden="true" />
                      <span className="text-primary">{p.title}</span>
                      <span className={cn(st.text)}>{p.stateLabel}</span>
                    </span>
                  )
                })}
              </Link>
            )}
          </div>
        )}

        {banner && (
          <div
            role="status"
            aria-label="历史风险与低位特征横幅"
            className={cn(
              'flex flex-wrap items-start justify-between gap-2 rounded-xl border border-white/10 px-4 py-2.5 text-xs',
              banner.kind === 'bottom_fishing'
                ? 'bg-emerald-400/[0.07] text-pos'
                : banner.kind === 'mixed'
                  ? 'bg-amber-300/[0.07] text-warn'
                  : 'bg-rose-400/[0.08] text-neg',
            )}
          >
            <div className="flex min-w-0 items-start gap-2">
              {banner.kind === 'bottom_fishing' ? (
                <Info className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
              ) : (
                <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
              )}
              <div className="min-w-0 space-y-0.5">
                <div className="font-semibold">
                  {banner.title}
                  <span className="ml-2 font-normal text-secondary">（仅统计参考 · 非交易执行）</span>
                </div>
                <p className="text-primary/90">{banner.detail}</p>
              </div>
            </div>
            <span className="shrink-0 font-mono text-xs font-semibold">{banner.count} 项触发</span>
          </div>
        )}
      </div>
    </section>
  )
}
