import {
  AlertTriangle,
  Archive,
  ArrowRight,
  ChevronDown,
  ChevronUp,
  Clock,
  Layers,
  Lock,
  Radio,
  ShieldAlert,
  TrendingDown,
  TrendingUp,
} from 'lucide-react'
import { type ReactNode, useState } from 'react'
import type {
  ConfluenceHorizonStatsModel,
  EventsRadarResponse,
  PublishedRadarEventItem,
  WatchPoolRadarItem,
} from '@/api/queries'
import { cn } from '@/lib/utils'
import {
  EVENT_CATEGORY_META,
  fmtSignedPct,
  fmtSignedPp,
  fmtWinRate,
  normalizeEventCategory,
  PROTOCOL_V2_MAX_OOS_PEEKS,
  TRIAL_VERDICT_META,
  type TrialVerdict,
} from './eventsHelpers'

function ConfluenceSplitTable({
  title,
  rows,
}: {
  title: string
  rows: ConfluenceHorizonStatsModel[]
}) {
  const hasAny = rows.some((r) => r.single_episodes > 0 || r.multi_episodes > 0)
  if (!hasAny) {
    return (
      <div className="rounded border bg-neutral-50/50 px-2.5 py-2 text-[11px] text-muted-foreground">
        {title}：当前已挂出事件暂无历史触发样本。
      </div>
    )
  }
  return (
    <div className="overflow-x-auto rounded border bg-background">
      <div className="border-b bg-neutral-50/80 px-2.5 py-1 text-[11px] font-medium text-foreground">
        {title}
      </div>
      <table className="w-full text-[11px] tabular-nums">
        <thead className="border-b bg-neutral-50/40 text-[10px] text-muted-foreground">
          <tr>
            <th className="px-2 py-1 text-left font-normal">窗口</th>
            <th className="px-2 py-1 text-right font-normal">单支柱 (轮 / 中位 / 胜率)</th>
            <th className="px-2 py-1 text-right font-normal">≥2 正交共振 (轮 / 中位 / 胜率)</th>
            <th className="px-2 py-1 text-right font-normal">共振差值</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.horizon_days} className="border-b last:border-b-0">
              <td className="px-2 py-1 font-medium text-foreground">{r.horizon_days}日</td>
              <td className="px-2 py-1 text-right text-muted-foreground">
                {r.single_episodes > 0 ? (
                  <span>
                    {r.single_episodes}轮 · {fmtSignedPct(r.single_median_return_pct)} ·{' '}
                    {fmtWinRate(r.single_win_rate_pct)}
                    {r.single_descriptive_only && (
                      <span className="ml-1 rounded bg-neutral-100 px-1 text-[9px]">描述性</span>
                    )}
                  </span>
                ) : (
                  '—'
                )}
              </td>
              <td className="px-2 py-1 text-right font-medium text-foreground">
                {r.multi_episodes > 0 ? (
                  <span>
                    {r.multi_episodes}轮 · {fmtSignedPct(r.multi_median_return_pct)} ·{' '}
                    {fmtWinRate(r.multi_win_rate_pct)}
                    {r.multi_descriptive_only && (
                      <span className="ml-1 rounded bg-amber-100 px-1 text-[9px] text-amber-900">
                        &lt;8轮描述性
                      </span>
                    )}
                  </span>
                ) : (
                  '—'
                )}
              </td>
              <td className="px-2 py-1 text-right font-medium text-foreground whitespace-nowrap tabular-nums">
                {fmtSignedPp(r.spread_median_return_pp)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function PublishedRadarCard({
  item,
  isSelected,
  onSelect,
  onPrefetch,
}: {
  item: PublishedRadarEventItem
  isSelected: boolean
  onSelect: () => void
  onPrefetch: () => void
}) {
  const catMeta = EVENT_CATEGORY_META[normalizeEventCategory(item.category)]
  const isWorse = item.direction === 'worse'
  const cardTone = item.triggered_today
    ? isWorse
      ? 'border-amber-300 bg-amber-50/40'
      : 'border-sky-300 bg-sky-50/40'
    : item.status === 'data_incomplete'
      ? 'border-amber-200 bg-amber-50/20'
      : 'border-neutral-200 bg-background'

  return (
    <div
      role="button"
      tabIndex={0}
      onClick={onSelect}
      onMouseEnter={onPrefetch}
      onFocus={onPrefetch}
      onKeyDown={(e) => {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault()
          onSelect()
        }
      }}
      className={cn(
        'flex cursor-pointer flex-col gap-2 rounded-lg border p-3 text-left text-xs transition-colors hover:border-neutral-400',
        cardTone,
        isSelected && 'ring-1 ring-neutral-900',
      )}
    >
      {/* Top Row: Key + Category + Target + Status */}
      <div className="flex flex-wrap items-center justify-between gap-1.5">
        <div className="flex min-w-0 flex-wrap items-center gap-1.5">
          <span className="truncate font-mono font-semibold text-foreground">{item.key}</span>
          <span className="rounded bg-neutral-100 px-1 py-0 font-mono text-[10px] text-foreground">
            {item.target_symbol}
          </span>
          <span className={cn('rounded border px-1.5 py-0 text-[10px] font-medium', catMeta.chip)}>
            {catMeta.shortLabel}
          </span>
          <span
            className={cn(
              'inline-flex items-center gap-0.5 rounded px-1 py-0 text-[10px] font-medium',
              isWorse ? 'bg-amber-100 text-amber-950' : 'bg-emerald-100 text-emerald-950',
            )}
          >
            {isWorse ? (
              <TrendingDown className="h-2.5 w-2.5" aria-hidden="true" />
            ) : (
              <TrendingUp className="h-2.5 w-2.5" aria-hidden="true" />
            )}
            <span>{isWorse ? '风险预警' : '机会窗口'}</span>
          </span>
        </div>
        <span
          className={cn(
            'shrink-0 rounded px-1.5 py-0.5 text-[10px] font-medium',
            item.triggered_today
              ? isWorse
                ? 'bg-amber-200/80 text-amber-950'
                : 'bg-sky-200/80 text-sky-950'
              : item.recently_active
                ? 'bg-neutral-200/80 text-foreground'
                : item.status === 'data_incomplete'
                  ? 'bg-amber-100 text-amber-900'
                  : 'bg-neutral-100 text-muted-foreground',
          )}
        >
          {item.triggered_today
            ? '今日已触发'
            : item.recently_active
              ? '近30日生效'
              : item.status === 'data_incomplete'
                ? '数据未齐'
                : '暂未触发'}
        </span>
      </div>

      {/* Name + Activation Date */}
      <div className="space-y-0.5">
        <div className="font-medium text-foreground">{item.name}</div>
        <div className="flex flex-wrap items-center gap-x-2.5 gap-y-0.5 text-[11px] text-muted-foreground tabular-nums">
          {item.current_episode_start ? (
            <>
              <span>
                最近生效起点：<strong className="font-mono text-foreground">{item.current_episode_start}</strong>
              </span>
              <span>已持续 {item.active_trading_days} 个触发日</span>
              {item.days_since_activation != null && <span>距今 {item.days_since_activation} 交易日</span>}
            </>
          ) : (
            <span>暂无历史生效记录</span>
          )}
        </div>
      </div>

      {/* 5D / 21D / 63D / 126D / 252D Historical Episode Impact Strip */}
      {(item.historical_impact ?? []).length > 0 && (
        <div className="grid grid-cols-2 gap-1.5 sm:grid-cols-5">
          {(item.historical_impact ?? []).map((h) => (
            <div key={h.horizon_days} className="rounded border bg-background/90 px-2 py-1 tabular-nums">
              <div className="flex items-center justify-between text-[10px] text-muted-foreground">
                <span className="whitespace-nowrap">{h.horizon_days}日</span>
                <span className="whitespace-nowrap">{h.n_episodes}轮</span>
              </div>
              <div
                className={cn(
                  'mt-0.5 text-xs font-semibold whitespace-nowrap tabular-nums',
                  h.median_return_pct == null
                    ? 'text-muted-foreground'
                    : h.median_return_pct >= 0
                      ? 'text-emerald-700'
                      : 'text-red-700',
                )}
              >
                {fmtSignedPct(h.median_return_pct)}
              </div>
              <div className="mt-0.5 flex flex-wrap items-center gap-x-1.5 gap-y-0 text-[10px] text-muted-foreground tabular-nums">
                <span className="whitespace-nowrap">胜率 {fmtWinRate(h.win_rate_pct)}</span>
                <span className="whitespace-nowrap">超额 {fmtSignedPp(h.excess_median_return_pp)}</span>
              </div>
            </div>
          ))}
        </div>
      )}

      {/* Recent Historical Analogs */}
      {(item.recent_analogs ?? []).length > 0 && (
        <div className="flex flex-wrap items-center gap-1 border-t pt-1.5 text-[10px] text-muted-foreground tabular-nums">
          <span className="shrink-0 font-medium text-foreground whitespace-nowrap">近次历史类比：</span>
          {(item.recent_analogs ?? []).slice(0, 4).map((an) => (
            <span
              key={an.start_date}
              className="inline-flex items-center gap-0.5 rounded border bg-background px-1.5 py-0.5 font-mono whitespace-nowrap"
              title={`63日收益 ${fmtSignedPct(an.return_63d_pct)} / 126日 ${fmtSignedPct(an.return_126d_pct)} / 252日 ${fmtSignedPct(an.return_252d_pct)}`}
            >
              <span>{an.start_date}</span>
              <span className="text-neutral-300">→</span>
              <span
                className={cn(
                  'whitespace-nowrap tabular-nums',
                  an.return_63d_pct != null && an.return_63d_pct >= 0
                    ? 'text-emerald-700'
                    : an.return_63d_pct != null
                      ? 'text-red-700'
                      : 'text-muted-foreground',
                )}
              >
                63d {fmtSignedPct(an.return_63d_pct)}
              </span>
            </span>
          ))}
        </div>
      )}
    </div>
  )
}

function WatchPoolChip({
  item,
  isSelected,
  onSelect,
  onPrefetch,
}: {
  item: WatchPoolRadarItem
  isSelected: boolean
  onSelect: () => void
  onPrefetch: () => void
}) {
  const catMeta = EVENT_CATEGORY_META[normalizeEventCategory(item.category)]
  const verdictKey = (item.latest_verdict ?? '') as TrialVerdict
  const verdictMeta = verdictKey in TRIAL_VERDICT_META ? TRIAL_VERDICT_META[verdictKey] : null

  return (
    <button
      type="button"
      onClick={onSelect}
      onMouseEnter={onPrefetch}
      onFocus={onPrefetch}
      className={cn(
        'flex flex-col gap-1 rounded-md border border-dashed border-neutral-300 bg-neutral-50/80 px-2.5 py-2 text-left text-xs text-muted-foreground transition-colors hover:border-neutral-400 hover:bg-neutral-100/70',
        isSelected && 'border-solid border-neutral-700 bg-neutral-100/90 text-foreground',
      )}
    >
      <div className="flex items-center justify-between gap-1.5">
        <span className="truncate font-mono font-medium text-foreground/85">{item.key}</span>
        <span
          className={cn(
            'shrink-0 rounded px-1.5 py-0 text-[10px] font-medium',
            item.triggered_today
              ? 'bg-neutral-700 text-white'
              : item.triggered_last_30d
                ? 'bg-neutral-200 text-neutral-800'
                : 'bg-neutral-100 text-muted-foreground',
          )}
        >
          {item.triggered_today ? '今日触发' : item.triggered_last_30d ? '近30日触发' : '近30日未触发'}
        </span>
      </div>
      <div className="truncate text-[11px] text-foreground/80">{item.name}</div>
      <div className="flex flex-wrap items-center justify-between gap-1 text-[10px] tabular-nums">
        <span className="inline-flex items-center gap-1">
          <span>{catMeta.shortLabel}</span>
          <span>·</span>
          <span>{item.target_symbol}</span>
          {item.recent_trigger_date && (
            <>
              <span>·</span>
              <span className="font-mono">{item.recent_trigger_date}</span>
            </>
          )}
        </span>
        <span className="inline-flex items-center gap-1">
          {verdictMeta ? (
            <span className={cn('rounded px-1 py-0 text-[9px] font-medium', verdictMeta.chip)}>
              {item.latest_verdict?.toUpperCase()}
            </span>
          ) : item.legacy_version ? (
            <span className="inline-flex items-center gap-0.5 rounded bg-neutral-200 px-1 py-0 text-[9px] font-medium text-neutral-800">
              <Archive className="h-2.5 w-2.5" aria-hidden="true" />
              <span>{item.legacy_version} 归档</span>
            </span>
          ) : null}
          <Lock className="h-2.5 w-2.5 text-neutral-400" aria-hidden="true" />
        </span>
      </div>
    </button>
  )
}

function WaitingOosCard({
  item,
  onReview,
  onPrefetch,
}: {
  item: WatchPoolRadarItem
  onReview: () => void
  onPrefetch: () => void
}) {
  const catMeta = EVENT_CATEGORY_META[normalizeEventCategory(item.category)]
  const snap = item.oos_snapshot ?? null

  return (
    <div
      onMouseEnter={onPrefetch}
      onFocus={onPrefetch}
      className="flex flex-col gap-2 rounded-lg border border-amber-200/90 bg-amber-50/30 p-3 text-left text-xs"
    >
      <div className="flex flex-wrap items-center justify-between gap-1.5">
        <div className="flex min-w-0 flex-wrap items-center gap-1.5">
          <span className="truncate font-mono font-semibold text-foreground">{item.key}</span>
          <span className="rounded bg-neutral-100 px-1 py-0 font-mono text-[10px] text-foreground">
            {item.target_symbol}
          </span>
          <span className={cn('rounded border px-1.5 py-0 text-[10px] font-medium', catMeta.chip)}>
            {catMeta.shortLabel}
          </span>
          <span className="rounded bg-amber-100 px-1.5 py-0 text-[10px] font-medium text-amber-950">
            Dev+FDR 已通过 · 待 OOS 样本
          </span>
        </div>
        <span
          className={cn(
            'shrink-0 rounded px-1.5 py-0.5 text-[10px] font-medium',
            item.triggered_today
              ? 'bg-sky-200/80 text-sky-950'
              : item.triggered_last_30d
                ? 'bg-neutral-200 text-neutral-800'
                : 'bg-neutral-100 text-muted-foreground',
          )}
        >
          {item.triggered_today ? '今日触发' : item.triggered_last_30d ? '近30日触发' : '近30日未触发'}
        </span>
      </div>

      <div className="font-medium text-foreground">{item.name}</div>

      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-muted-foreground tabular-nums">
        {item.live_fdr_q != null && (
          <span className="font-medium text-emerald-800">
            实时 FDR q={item.live_fdr_q.toFixed(4)} (PASS)
          </span>
        )}
        <span>
          OOS 查看 {item.oos_peek_count}/{PROTOCOL_V2_MAX_OOS_PEEKS}
        </span>
        {item.promote_recheck_after && (
          <span className="inline-flex items-center gap-1 text-amber-950">
            <Clock className="h-3 w-3 text-amber-700" aria-hidden="true" />
            <span>复检解锁 {item.promote_recheck_after}</span>
          </span>
        )}
        {item.recent_trigger_date && (
          <span>
            最近触发 <span className="font-mono text-foreground">{item.recent_trigger_date}</span>
          </span>
        )}
      </div>

      {snap && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded border border-amber-200/70 bg-background/90 px-2.5 py-1.5 text-[11px] tabular-nums">
          <div className="flex flex-wrap items-center gap-x-2.5 gap-y-0.5">
            <span className="inline-flex items-center gap-1 text-[10px] font-medium text-amber-950">
              <Lock className="h-2.5 w-2.5 text-amber-700" aria-hidden="true" />
              <span>冻结 OOS 快照 (Trial #{snap.trial_id})：</span>
            </span>
            <span className="font-medium text-foreground whitespace-nowrap tabular-nums">
              {snap.n_episodes}/2 轮 · {fmtSignedPp(snap.mean_excess_pp)}
            </span>
            {snap.win_rate != null && (
              <span className="text-muted-foreground whitespace-nowrap tabular-nums">
                胜率 {(snap.win_rate * 100).toFixed(0)}%
              </span>
            )}
            {(snap.onset_dates ?? []).map((dt, idx) => (
              <span
                key={`${dt}-${idx}`}
                className="rounded bg-neutral-100 px-1.5 py-0 font-mono text-[10px] text-foreground whitespace-nowrap tabular-nums"
              >
                {dt} ({fmtSignedPp(snap.onset_excess_pp?.[idx])})
              </span>
            ))}
          </div>
          <button
            type="button"
            onClick={onReview}
            className="inline-flex shrink-0 items-center gap-1 text-[11px] font-medium text-sky-800 hover:underline"
          >
            <span>查看审核档案</span>
            <ArrowRight className="h-3 w-3" aria-hidden="true" />
          </button>
        </div>
      )}
    </div>
  )
}

export function ActiveRadarPanel({
  radar,
  isPending,
  selectedKey,
  pendingPromotableCount,
  onSelectEvent,
  onReviewEvent,
  onPrefetchEvent,
  onOpenReview,
  reviewLinkLabel,
  afterPublished,
}: {
  radar: EventsRadarResponse | undefined
  isPending: boolean
  selectedKey: string | null
  pendingPromotableCount: number
  onSelectEvent: (key: string, version: number) => void
  onReviewEvent?: (key: string) => void
  onPrefetchEvent: (eventId: number) => void
  onOpenReview: () => void
  reviewLinkLabel?: string
  afterPublished?: ReactNode
}) {
  const [showAllPublished, setShowAllPublished] = useState(false)
  const [showConfluenceHistory, setShowConfluenceHistory] = useState(false)
  const watchPool = radar?.watch_pool ?? []
  const waitingOosPool = radar?.waiting_oos_pool ?? []
  const [watchPoolOverride, setWatchPoolOverride] = useState<boolean | null>(null)
  const showWatchPool = watchPoolOverride ?? watchPool.length <= 4

  const publishedActive = radar?.published_active ?? []
  const publishedAll = radar?.published_all ?? []
  const confluence = radar?.confluence

  const displayedPublished = showAllPublished
    ? publishedAll
    : publishedActive.length > 0
      ? publishedActive
      : publishedAll

  const riskLive = confluence?.live_risk_warning
  const oppLive = confluence?.live_opportunity

  return (
    <section aria-label="生效事件雷达" className="flex flex-col gap-3 rounded-lg border bg-background p-3.5">
      {/* Layer 1 Subheader (summary lives solely in RadarPage top header) */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-1.5 text-xs font-semibold text-foreground">
          <Radio className="h-3.5 w-3.5 text-emerald-700" aria-hidden="true" />
          <span>已挂出生效事件</span>
        </div>

        <div className="flex flex-wrap items-center gap-2 text-xs">
          {publishedAll.length > publishedActive.length && publishedActive.length > 0 && (
            <button
              type="button"
              onClick={() => setShowAllPublished((v) => !v)}
              className="rounded border px-2 py-0.5 text-[11px] text-muted-foreground hover:bg-neutral-50 hover:text-foreground whitespace-nowrap"
            >
              {showAllPublished ? `仅看近期生效 (${publishedActive.length})` : `展开全部已挂出 (${publishedAll.length})`}
            </button>
          )}
          <button
            type="button"
            onClick={onOpenReview}
            className="inline-flex items-center gap-1 text-[11px] font-medium text-sky-800 hover:underline whitespace-nowrap"
          >
            <span>
              {reviewLinkLabel ??
                (pendingPromotableCount > 0
                  ? `${pendingPromotableCount} 个候选可挂出`
                  : '晋升审核档案')}
            </span>
            <ArrowRight className="h-3 w-3" aria-hidden="true" />
          </button>
        </div>
      </div>

      {/* Orthogonal Pillar Signal Confluence Strip (strictly over verified published events) */}
      {confluence && publishedAll.length > 0 && (
        <div className="rounded-md border bg-neutral-50/70 px-3 py-2 text-xs">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2">
              <span className="inline-flex items-center gap-1 font-medium text-foreground">
                <Layers className="h-3.5 w-3.5 text-neutral-600" aria-hidden="true" />
                <span>正交多支柱共振（近 {confluence.window_days} 交易日因果回看）</span>
              </span>
              <span
                className={cn(
                  'rounded px-1.5 py-0.5 text-[10px] font-medium tabular-nums',
                  riskLive?.resonance_active
                    ? 'bg-amber-200 text-amber-950'
                    : (riskLive?.orthogonal_pillar_count ?? 0) > 0
                      ? 'bg-amber-100 text-amber-900'
                      : 'bg-neutral-100 text-muted-foreground',
                )}
              >
                风险预警支柱 {riskLive?.orthogonal_pillar_count ?? 0}
                {riskLive?.resonance_active ? ' · 共振激活' : ''}
              </span>
              <span
                className={cn(
                  'rounded px-1.5 py-0.5 text-[10px] font-medium tabular-nums',
                  oppLive?.resonance_active
                    ? 'bg-emerald-200 text-emerald-950'
                    : (oppLive?.orthogonal_pillar_count ?? 0) > 0
                      ? 'bg-emerald-100 text-emerald-900'
                      : 'bg-neutral-100 text-muted-foreground',
                )}
              >
                机会窗口支柱 {oppLive?.orthogonal_pillar_count ?? 0}
                {oppLive?.resonance_active ? ' · 共振激活' : ''}
              </span>
              {confluence.conflicting && (
                <span className="inline-flex items-center gap-1 rounded bg-red-100 px-1.5 py-0.5 text-[10px] font-medium text-red-900">
                  <ShieldAlert className="h-3 w-3" aria-hidden="true" />
                  <span>正反向信号冲突</span>
                </span>
              )}
            </div>
            <button
              type="button"
              onClick={() => setShowConfluenceHistory((v) => !v)}
              className="inline-flex items-center gap-1 text-[11px] text-muted-foreground hover:text-foreground"
            >
              <span>{showConfluenceHistory ? '收起历史共振对照' : '历史共振对照 (Dev / OOS)'}</span>
              {showConfluenceHistory ? (
                <ChevronUp className="h-3.5 w-3.5" aria-hidden="true" />
              ) : (
                <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
              )}
            </button>
          </div>

          {((riskLive?.hits.length ?? 0) > 0 || (oppLive?.hits.length ?? 0) > 0) && (
            <div className="mt-1.5 flex flex-wrap gap-1.5 text-[10px]">
              {[...(riskLive?.hits ?? []), ...(oppLive?.hits ?? [])].map((hit) => (
                <span
                  key={`${hit.direction}-${hit.event_id}`}
                  className={cn(
                    'inline-flex items-center gap-1 rounded border px-1.5 py-0.5 font-mono',
                    hit.is_orthogonal_pillar
                      ? hit.direction === 'worse'
                        ? 'border-amber-300 bg-amber-50 text-amber-950'
                        : 'border-emerald-300 bg-emerald-50 text-emerald-950'
                      : 'border-dashed border-neutral-300 bg-background text-muted-foreground',
                  )}
                  title={
                    hit.is_orthogonal_pillar
                      ? `独立正交支柱（类别 ${hit.category} · 族 ${hit.hypothesis_family} · 因子根 ${hit.reading_roots.join(',')}）`
                      : `同类别/同族或同因子根重叠事件（不重复计入正交支柱数）`
                  }
                >
                  <span>{hit.key}</span>
                  <span className="text-[9px] opacity-75">{hit.trigger_date}</span>
                  {!hit.is_orthogonal_pillar && <span className="font-sans text-[9px]">重叠</span>}
                </span>
              ))}
            </div>
          )}

          {showConfluenceHistory && (
            <div className="mt-2 grid gap-2 md:grid-cols-2">
              <ConfluenceSplitTable
                title={`风险预警（worse）· Dev (< ${confluence.oos_start}) · ${confluence.benchmark_symbol}`}
                rows={confluence.history_risk_warning.dev}
              />
              <ConfluenceSplitTable
                title={`机会窗口（better）· Dev (< ${confluence.oos_start}) · ${confluence.benchmark_symbol}`}
                rows={confluence.history_opportunity.dev}
              />
              <ConfluenceSplitTable
                title={`风险预警（worse）· OOS (≥ ${confluence.oos_start}) · ${confluence.benchmark_symbol}`}
                rows={confluence.history_risk_warning.oos}
              />
              <ConfluenceSplitTable
                title={`机会窗口（better）· OOS (≥ ${confluence.oos_start}) · ${confluence.benchmark_symbol}`}
                rows={confluence.history_opportunity.oos}
              />
            </div>
          )}
        </div>
      )}

      {/* Layer 1: Published Active Events */}
      {isPending ? (
        <div className="h-[72px] animate-pulse rounded-md bg-neutral-100" />
      ) : displayedPublished.length === 0 ? (
        <div className="flex items-start gap-2 rounded-md border border-dashed bg-neutral-50/70 px-3 py-3 text-xs text-muted-foreground">
          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-600" aria-hidden="true" />
          <div className="space-y-0.5">
            <p className="font-medium text-foreground">当前暂无已通过完整验证并挂出可用的事件（0 项）</p>
            <p className="text-[11px] leading-relaxed">
              严格遵循 Protocol {radar?.events_version ?? 'v2.1'} 封存样本外纪律：仅同时通过 Dev 稳健性 + 实时两级 FDR +
              封存 OOS（≥ 2 轮独立触发）并由人工批准挂出的事件才会进入实战雷达并展示 5/21/63/126/252 日影响与正交多支柱共振。
            </p>
          </div>
        </div>
      ) : (
        <div className={cn('grid gap-2', displayedPublished.length > 1 && 'lg:grid-cols-2')}>
          {displayedPublished.map((item) => (
            <PublishedRadarCard
              key={`${item.key}-v${item.version}`}
              item={item}
              isSelected={selectedKey === item.key}
              onSelect={() => onSelectEvent(item.key, item.version)}
              onPrefetch={() => onPrefetchEvent(item.event_id)}
            />
          ))}
        </div>
      )}

      {afterPublished}

      {/* Layer 2: Dev+FDR Passed · Waiting for OOS Episodes (live FDR gated, frozen OOS snapshot only) */}
      {waitingOosPool.length > 0 && (
        <div aria-label="待 OOS 样本候选池" className="flex flex-col gap-2 border-t pt-3">
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
            <div className="flex flex-wrap items-center gap-1.5">
              <Clock className="h-3.5 w-3.5 text-amber-700" aria-hidden="true" />
              <span className="font-semibold text-foreground">
                Dev+FDR 已通过 · 待 OOS 样本（{waitingOosPool.length} 项）
              </span>
              <span className="text-[11px] text-muted-foreground">
                实时两级 FDR 通过，因封存 OOS 触发轮次尚不足 2 轮暂不挂出；仅展示上次入账冻结快照，零新增泄露
              </span>
            </div>
          </div>
          <div className="grid gap-2">
            {waitingOosPool.map((item) => (
              <WaitingOosCard
                key={`${item.key}-v${item.version}`}
                item={item}
                onReview={() => (onReviewEvent ? onReviewEvent(item.key) : onSelectEvent(item.key, item.version))}
                onPrefetch={() => onPrefetchEvent(item.event_id)}
              />
            ))}
          </div>
        </div>
      )}

      {/* Layer 3: Read-Only Greyed Research Watch Pool (ZERO 2023+ OOS Outcome Leakage) */}
      {watchPool.length > 0 && (
        <div className="border-t pt-2.5">
          <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
            <div className="flex items-center gap-1.5 text-muted-foreground">
              <Lock className="h-3 w-3 shrink-0" aria-hidden="true" />
              <span className="font-medium text-foreground/80">
                研究观察池（未挂出 · 共 {watchPool.length} 项）
              </span>
              <span>仅展示近 30 日触发感知，严禁泄露 ≥ {radar?.oos_start ?? '2022-12-01'} OOS 收益；点击可在实验室查看</span>
            </div>
            <button
              type="button"
              onClick={() => setWatchPoolOverride(!showWatchPool)}
              className="rounded border px-2 py-0.5 text-[11px] text-muted-foreground hover:bg-neutral-50 hover:text-foreground"
            >
              {showWatchPool ? '收起观察池' : `展开观察池 (${watchPool.length})`}
            </button>
          </div>

          {showWatchPool && (
            <div className="mt-2 grid gap-1.5 sm:grid-cols-2 lg:grid-cols-4">
              {watchPool.map((item) => (
                <WatchPoolChip
                  key={`${item.key}-v${item.version}`}
                  item={item}
                  isSelected={selectedKey === item.key}
                  onSelect={() => onSelectEvent(item.key, item.version)}
                  onPrefetch={() => onPrefetchEvent(item.event_id)}
                />
              ))}
            </div>
          )}
        </div>
      )}
    </section>
  )
}
