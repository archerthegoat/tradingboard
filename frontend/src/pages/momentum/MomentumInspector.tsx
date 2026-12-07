import { Check, X } from 'lucide-react'
import { Link } from 'react-router'
import type { DossierSummaryItem, MomentumCandidate } from '@/api/queries'
import { Inspector } from '@/components/Primitives'
import { percent, price, ratio } from '@/lib/format'
import { cn } from '@/lib/utils'
import {
  EARNINGS,
  REASON_CHECKS,
  REASON_LABELS,
  TREND_STYLE,
  deltaText,
  deltaTone,
  dollars,
  formatAtrDollars,
  formatVolatilityPct,
  isVolumeContracting,
  pctFromMa,
  r2Tone,
  shortSignedZ,
  signedZ,
  topPercentRank,
  zTone,
} from './momentumUtils'

export function PullbackBadge({ c }: { c: MomentumCandidate }) {
  if (c.is_featured) {
    return (
      <span
        title={c.featured_reason ?? '前 10 精选回调买点'}
        className="inline-block rounded bg-emerald-700 px-1.5 py-0.5 text-xs font-medium text-white whitespace-nowrap"
      >
        精选 #{c.featured_rank}
      </span>
    )
  }
  if (c.pullback_ready) {
    return (
      <span className="inline-block rounded bg-emerald-50 px-1.5 py-0.5 text-xs font-medium text-emerald-700 whitespace-nowrap">
        买点
      </span>
    )
  }
  const detail = c.pullback_reasons.map((r) => REASON_LABELS[r] ?? r).join('、')
  return (
    <span title={detail || undefined} className="text-xs text-muted-foreground">
      —
    </span>
  )
}

export function Earnings({ c }: { c: MomentumCandidate }) {
  const style = EARNINGS[c.earnings_status]
  return (
    <span title={style.note} className="whitespace-nowrap text-xs">
      <span className={style.text}>{style.label}</span>
      {c.next_earnings && (
        <span className="ml-1 text-[11px] text-muted-foreground">
          {c.next_earnings}（{c.days_to_earnings} 天）
        </span>
      )}
    </span>
  )
}

export function MomentumInspector({
  candidate: c,
  win,
  maxPullbackRvol,
  variant,
  className,
  dossierSummary,
  onClose,
}: {
  candidate: MomentumCandidate
  win: number
  maxPullbackRvol: number
  variant: 'docked' | 'overlay'
  className?: string
  dossierSummary?: DossierSummaryItem | null
  onClose: () => void
}) {
  const failedReasons = new Set(c.pullback_reasons)
  const passedCount = REASON_CHECKS.filter((chk) => !failedReasons.has(chk.key)).length
  const contracting = isVolumeContracting(c.rvol_5d, maxPullbackRvol)
  const atrDollars = formatAtrDollars(c.atr14_pct, c.close)
  const topPct = topPercentRank(c.momentum_rank_pct)
  const sectorSummary = c.primary_sector
    ? `${c.primary_sector_label ?? c.primary_sector} ${c.primary_sector}`
    : '—'

  const maLadder = [
    { label: 'EMA20', value: c.ema20, diff: pctFromMa(c.close, c.ema20) },
    { label: 'EMA50', value: c.ema50, diff: pctFromMa(c.close, c.ema50) },
    { label: 'MA200', value: c.ma200, diff: pctFromMa(c.close, c.ma200) },
  ]

  return (
    <Inspector
      ariaLabel={`${c.symbol} 动量详情`}
      title={c.symbol}
      subtitle={`总榜 #${c.rank} · ${sectorSummary} · 收盘 ${price(c.close)}`}
      variant={variant}
      className={cn(variant === 'overlay' ? 'max-w-[500px]' : '', className)}
      onClose={onClose}
      actions={
        <div className="flex items-center gap-1.5">
          {c.primary_sector && (
            <Link
              to={`/sectors?group=xl&symbol=${encodeURIComponent(c.primary_sector)}`}
              className="rounded border px-1.5 py-0.5 text-[11px] text-muted-foreground hover:bg-neutral-100 hover:text-foreground whitespace-nowrap"
            >
              板块中查看 {c.primary_sector} →
            </Link>
          )}
          <Link
            to={`/valuation?symbols=${encodeURIComponent(c.symbol)}&symbol=${encodeURIComponent(c.symbol)}`}
            className="rounded border px-1.5 py-0.5 text-[11px] text-muted-foreground hover:bg-neutral-100 hover:text-foreground whitespace-nowrap"
          >
            估值研究台 →
          </Link>
          <Link
            to={`/valuation?symbols=${encodeURIComponent(c.symbol)}&symbol=${encodeURIComponent(c.symbol)}&tab=dossier`}
            className={cn(
              'rounded border px-1.5 py-0.5 text-[11px] whitespace-nowrap transition-colors',
              dossierSummary
                ? dossierSummary.fired_trigger_count > 0
                  ? 'border-red-300 bg-red-50 font-medium text-red-800 hover:bg-red-100'
                  : 'border-sky-300 bg-sky-50 font-medium text-sky-900 hover:bg-sky-100'
                : 'text-muted-foreground hover:bg-neutral-100 hover:text-foreground',
            )}
          >
            {dossierSummary ? `档案 v${dossierSummary.version} →` : '档案 →'}
          </Link>
        </div>
      }
    >
      <div className="flex flex-col gap-2.5 text-xs tabular-nums">
        {/* Top fact conclusion strip (pure deterministic facts, zero opinions) */}
        <div
          aria-label="结论条"
          className="flex flex-wrap items-center gap-x-2 gap-y-1 rounded-md border bg-neutral-50 px-2.5 py-1.5 text-[11px] text-foreground"
        >
          <span className={cn('rounded px-1.5 py-0 font-medium', TREND_STYLE[c.trend_state])}>{c.trend_state}</span>
          <span>质量分前 {topPct}%</span>
          <span aria-hidden="true" className="text-muted-foreground">
            ·
          </span>
          <span>
            Z {shortSignedZ(c.z_63d)}/{shortSignedZ(c.z_126d)}/{shortSignedZ(c.z_252d)}
          </span>
          <span aria-hidden="true" className="text-muted-foreground">
            ·
          </span>
          <span>
            回调 {percent(c.pullback_pct)}
            {contracting ? ' 缩量' : ''}
          </span>
          <span aria-hidden="true" className="text-muted-foreground">
            ·
          </span>
          <span>
            回调条件 {passedCount}/{REASON_CHECKS.length}
          </span>
        </div>

        {/* 1. Why ranked: quality score breakdown */}
        <section className="rounded-md border p-2.5">
          <div className="mb-2 flex items-center justify-between gap-2">
            <h3 className="font-medium text-foreground">① 为什么在榜（质量分拆解）</h3>
            <span className="font-semibold text-foreground whitespace-nowrap">
              {c.score.toFixed(3)}（分位 {c.momentum_rank_pct.toFixed(1)}%）
            </span>
          </div>
          <dl className="grid grid-cols-2 gap-x-4 gap-y-1.5">
            <div className="flex justify-between gap-2">
              <dt className="text-muted-foreground">63d / 126d / 252d Z</dt>
              <dd className="whitespace-nowrap">
                <span className={zTone(c.z_63d)}>{signedZ(c.z_63d)}</span> /{' '}
                <span className={zTone(c.z_126d)}>{signedZ(c.z_126d)}</span> /{' '}
                <span className={zTone(c.z_252d)}>{signedZ(c.z_252d)}</span>
              </dd>
            </div>
            <div className="flex justify-between gap-2">
              <dt className="text-muted-foreground">合成 Z-Score</dt>
              <dd className="font-medium">{signedZ(c.z_composite)}</dd>
            </div>
            <div className="flex justify-between gap-2">
              <dt className="text-muted-foreground">126d 平滑度 R²</dt>
              <dd className={r2Tone(c.r2_126d)}>{c.r2_126d == null ? '—' : c.r2_126d.toFixed(2)}</dd>
            </div>
            <div className="flex justify-between gap-2">
              <dt className="text-muted-foreground">年化下行波动率</dt>
              <dd>{c.downside_vol == null ? '—' : `${c.downside_vol.toFixed(1)}%`}</dd>
            </div>
            <div className="flex justify-between gap-2 col-span-2">
              <dt className="text-muted-foreground">1月 / 3月相对强度</dt>
              <dd>
                {percent(c.rel_1m)} / {percent(c.rel_3m)}
              </dd>
            </div>
          </dl>
        </section>

        {/* 2. Trend health: MA ladder */}
        <section className="rounded-md border p-2.5">
          <div className="mb-2 flex items-center justify-between">
            <h3 className="font-medium text-foreground">② 趋势健康（趋势阶梯）</h3>
            <span className={cn('rounded px-1.5 py-0.5 text-[11px]', TREND_STYLE[c.trend_state])}>
              {c.trend_state}
            </span>
          </div>
          <div className="grid grid-cols-3 gap-2">
            {maLadder.map((m) => (
              <div key={m.label} className="rounded bg-neutral-50 px-2 py-1.5">
                <div className="text-[11px] text-muted-foreground">{m.label}</div>
                <div className="mt-0.5 font-semibold text-foreground">{price(m.value)}</div>
                <div
                  className={cn(
                    'text-[11px]',
                    m.diff == null ? 'text-muted-foreground' : m.diff >= 0 ? 'text-emerald-700' : 'text-red-600',
                  )}
                >
                  {percent(m.diff)}
                </div>
              </div>
            ))}
          </div>
        </section>

        {/* 3. Pullback checklist (7 objective checks) */}
        <section aria-label="回调买点检查表" className="rounded-md border p-2.5">
          <div className="mb-2 flex items-center justify-between">
            <h3 className="font-medium text-foreground">③ 回调条件（{passedCount}/{REASON_CHECKS.length}）</h3>
            <PullbackBadge c={c} />
          </div>
          <div className="mb-2 flex flex-wrap gap-3 rounded bg-neutral-50 px-2 py-1 text-[11px] text-muted-foreground">
            <span>距20日高点：{percent(c.pullback_pct)}</span>
            <span>均线偏离：{c.ema_gap_pct.toFixed(2)}%</span>
            <span>5日量比：{ratio(c.rvol_5d)}</span>
          </div>
          <ul className="flex flex-col gap-1">
            {REASON_CHECKS.map((chk) => {
              const failed = failedReasons.has(chk.key)
              return (
                <li key={chk.key} className="flex items-center gap-1.5 text-[11px]">
                  {failed ? (
                    <X className="h-3.5 w-3.5 shrink-0 text-red-600" aria-label="未通过" />
                  ) : (
                    <Check className="h-3.5 w-3.5 shrink-0 text-emerald-700" aria-label="通过" />
                  )}
                  <span className={failed ? 'text-foreground' : 'text-muted-foreground'}>{chk.label}</span>
                </li>
              )
            })}
          </ul>
          {c.featured_reason && (
            <p className="mt-2 border-t pt-1.5 text-[11px] text-emerald-800">{c.featured_reason}</p>
          )}
        </section>

        {/* 4. Persistence & sector rank */}
        <section className="rounded-md border p-2.5">
          <h3 className="mb-1.5 font-medium text-foreground">④ 持续性与行业排名</h3>
          <dl className="grid grid-cols-2 gap-y-1 text-[11px]">
            <dt className="text-muted-foreground">连续在榜 / 近 {win} 日累计</dt>
            <dd className="text-right">
              {c.is_new_entry ? '新进' : `连 ${c.streak_days} 天`} · {c.days_in_top_20d}/{win}
            </dd>
            <dt className="text-muted-foreground">1日 / 5日排名变动</dt>
            <dd className="text-right">
              <span className={deltaTone(c.rank_change_1d)}>{deltaText(c.rank_change_1d)}</span> /{' '}
              <span className={deltaTone(c.rank_change_5d)}>{deltaText(c.rank_change_5d)}</span>
            </dd>
            <dt className="text-muted-foreground">本周增量视角</dt>
            <dd className="text-right">
              {c.weekly_status === 'new_entrant'
                ? '本周新进'
                : c.weekly_status === 'sustained_leader'
                  ? '持续领涨'
                  : '—'}
              {c.prior_rank != null && (
                <span className="ml-1 text-muted-foreground">(原 #{c.prior_rank})</span>
              )}
            </dd>
            <dt className="text-muted-foreground">行业内排名</dt>
            <dd className="text-right">
              {c.sector_rank && c.sector_total ? `#${c.sector_rank} / ${c.sector_total}` : '—'}
            </dd>
          </dl>
        </section>

        {/* 5. Risk window, volatility elasticity & liquidity */}
        <section className="rounded-md border p-2.5">
          <h3 className="mb-1.5 font-medium text-foreground">⑤ 风险窗口与流动性</h3>
          <dl className="grid grid-cols-2 gap-y-1 text-[11px]">
            <dt className="text-muted-foreground">财报窗口</dt>
            <dd className="text-right">
              <Earnings c={c} />
            </dd>
            <dt className="text-muted-foreground">20日日均振幅 (ADR20%)</dt>
            <dd className="text-right">{formatVolatilityPct(c.adr20_pct)}</dd>
            <dt className="text-muted-foreground">14日 Wilder ATR%</dt>
            <dd className="text-right">
              {formatVolatilityPct(c.atr14_pct)}
              {atrDollars && <span className="ml-1 text-muted-foreground">({atrDollars})</span>}
            </dd>
            <dt className="text-muted-foreground">63日年化波动率</dt>
            <dd className="text-right">{formatVolatilityPct(c.ann_vol_63d)}</dd>
            <dt className="text-muted-foreground">126日最大单日跳空</dt>
            <dd className="text-right">{formatVolatilityPct(c.max_single_day_gap_126d)}</dd>
            {c.market_cap != null && (
              <>
                <dt className="text-muted-foreground">点时市值</dt>
                <dd className="text-right">${dollars(c.market_cap)}</dd>
              </>
            )}
            <dt className="text-muted-foreground">20日日均成交额</dt>
            <dd className="text-right">{dollars(c.avg_dollar_volume_20d)}</dd>
          </dl>
        </section>

        {c.valuation_brief && (
          <section className="rounded-md border p-2.5">
            <h3 className="mb-1.5 font-medium text-foreground">⑥ 客观估值摘要</h3>
            <dl className="grid grid-cols-2 gap-y-1 text-[11px]">
              <dt className="text-muted-foreground">商业模式 / 口径</dt>
              <dd className="text-right">{c.valuation_brief.business_model}</dd>
              <dt className="text-muted-foreground">TTM 营收 / 经营现金流</dt>
              <dd className="text-right">
                {c.valuation_brief.revenue_ttm != null ? `$${dollars(c.valuation_brief.revenue_ttm)}` : '—'} /{' '}
                {c.valuation_brief.ocf_ttm != null ? `$${dollars(c.valuation_brief.ocf_ttm)}` : '—'}
              </dd>
              <dt className="text-muted-foreground">PE(TTM) / PB / EV·Sales</dt>
              <dd className="text-right">
                {c.valuation_brief.ttm_pe != null ? `${c.valuation_brief.ttm_pe.toFixed(1)}x` : '—'} /{' '}
                {c.valuation_brief.pb_now != null ? `${c.valuation_brief.pb_now.toFixed(1)}x` : '—'} /{' '}
                {c.valuation_brief.ev_sales_ttm != null ? `${c.valuation_brief.ev_sales_ttm.toFixed(1)}x` : '—'}
              </dd>
            </dl>
          </section>
        )}
      </div>
    </Inspector>
  )
}
