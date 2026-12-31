import { useQuery } from '@tanstack/react-query'
import { AlertTriangle, Bell, FileText, Newspaper, Target, X } from 'lucide-react'
import { useNavigate } from 'react-router'
import {
  type EvaluatedWatchlistTriggerModel,
  type QuickFactActiveDossierSummaryModel,
  type QuickFactPendingDossierReviewModel,
  quickFactQuery,
} from '@/api/queries'
import { useReportAiContext } from '@/components/AiWorkspaceContext'
import { AI_NAME } from '@/components/dshDrag'
import { FairValueDumbbell } from '@/components/FairValueDumbbell'
import { StatusBadge, type StatusBadgeTone } from '@/components/Primitives'
import { changeColor, price } from '@/lib/format'
import { ESC_PRIORITY, useEscHandler } from '@/lib/hotkeysStore'
import { CATALYST_LABELS, isSafeHttpsUrl } from '@/lib/urlAndLabels'
import { cn } from '@/lib/utils'
import { classifyEarningsWindow, formatTriggerRuleText, formatTriggerValue } from '@/lib/watchlistLabels'

const isFin = (v: number | null | undefined): v is number => typeof v === 'number' && Number.isFinite(v)
const fmtPct = (v: number | null | undefined, d = 1, signed = true) =>
  !isFin(v) ? '—' : `${signed && v > 0 ? '+' : ''}${v.toFixed(d)}%`

function MetricTile({
  label,
  value,
  toneClass,
}: {
  label: string
  value: string
  toneClass?: string
}) {
  return (
    <div className="rounded-md border border-border bg-canvas/70 px-2.5 py-2 tabular-nums">
      <div className="text-xs text-muted">{label}</div>
      <div className={cn('mt-0.5 font-mono text-xs font-semibold text-primary', toneClass)}>{value}</div>
    </div>
  )
}

function ActiveDossierCard({
  summary,
  currentPrice,
}: {
  summary: QuickFactActiveDossierSummaryModel
  currentPrice: number | null | undefined
}) {
  return (
    <section className="space-y-2.5 rounded-lg border border-accent-violet/35 bg-accent-violet/[0.05] p-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-1.5 text-xs font-semibold text-primary">
          <FileText className="h-3.5 w-3.5 text-accent-violet" aria-hidden="true" />
          <span>TA 研究档案 v{summary.version}</span>
          <StatusBadge tone="pos">已生效</StatusBadge>
        </div>
        <span className="font-mono text-xs text-muted">
          基准日 {summary.research_as_of}
          {summary.review_by ? ` · 复核 ${summary.review_by}` : ''}
        </span>
      </div>
      <div className="text-xs font-medium text-primary">{summary.title}</div>
      <p className="text-xs leading-relaxed text-secondary">{summary.thesis_headline}</p>
      <FairValueDumbbell
        bear={summary.bear_target}
        base={summary.base_target}
        bull={summary.bull_target}
        currentPrice={currentPrice}
        ariaLabel={`${summary.symbol} TA 档案目标区间`}
      />
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted">
        <span>方法：{summary.method}</span>
        {summary.base_upside_pct != null && (
          <span className={cn('font-mono font-semibold', changeColor(summary.base_upside_pct))}>
            距 Base {fmtPct(summary.base_upside_pct)}
          </span>
        )}
      </div>
    </section>
  )
}

function PendingDossierCard({ review }: { review: QuickFactPendingDossierReviewModel }) {
  return (
    <section className="space-y-2 rounded-lg border border-info/40 bg-info/[0.06] p-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-1.5 text-xs font-semibold text-primary">
          <Target className="h-3.5 w-3.5 text-info" aria-hidden="true" />
          <span>待审档案 v{review.version}</span>
          <StatusBadge tone="info">待人工复核</StatusBadge>
        </div>
      </div>
      {review.trigger_reason && <p className="text-xs text-secondary">{review.trigger_reason}</p>}
      <FairValueDumbbell
        variant="compact"
        oldBase={review.old_base_target}
        base={review.new_base_target}
        bear={review.bear_target}
        bull={review.bull_target}
        currentPrice={review.current_price}
      />
      {review.critic_summary && (
        <div className="text-xs text-warn">反方质疑：{review.critic_summary}</div>
      )}
    </section>
  )
}

const BUCKET_LABELS_ZH: Readonly<Record<string, string>> = {
  portfolio: '核心持仓',
  plan: '计划关注',
  watchlist: '自选观察',
  sector: '板块ETF',
  theme: '主题ETF',
  benchmark: '基准指数',
}

const SEVERITY_LABELS_ZH: Readonly<Record<string, string>> = {
  high: '高',
  medium: '中',
  low: '低',
  info: '提示',
}

function humanizeBucket(raw: string): string {
  const key = raw.trim().toLowerCase()
  return BUCKET_LABELS_ZH[key] ?? raw
}

function humanizeSeverity(raw: string): string {
  const key = raw.trim().toLowerCase()
  return SEVERITY_LABELS_ZH[key] ?? raw
}

function TriggerList({ triggers }: { triggers: readonly EvaluatedWatchlistTriggerModel[] }) {
  if (triggers.length === 0) return <div className="text-xs text-muted">暂无条件提醒。</div>
  return (
    <ul className="divide-y divide-border/70 rounded-md border border-border bg-canvas/50 text-xs">
      {triggers.map((t) => (
        <li key={t.id} className="flex items-center justify-between gap-2 px-3 py-2 tabular-nums">
          <div className="min-w-0">
            <div className="font-mono font-medium text-primary">
              {formatTriggerRuleText(t.metric, t.op, t.value)}
            </div>
            {t.note && <div className="truncate text-xs text-muted">{t.note}</div>}
          </div>
          <div className="flex shrink-0 items-center gap-1.5">
            <span className="font-mono text-xs text-secondary">
              {t.current_value != null ? formatTriggerValue(t.metric, t.current_value) : '—'}
            </span>
            <StatusBadge tone={t.triggered ? 'neg' : 'neutral'}>
              {t.triggered ? '已触发' : '监控中'}
            </StatusBadge>
          </div>
        </li>
      ))}
    </ul>
  )
}

/**
 * Slimmed Quick Fact Inspector Drawer (`v23 PR 1`):
 * OHLCV, EMA20/MA50/MA200/ATR14/ATR14%/52W range, earnings, triggers, catalysts,
 * and TA `dossier/1` card ONLY (ZERO auto-valuation models, ZERO ValLite, ZERO auto-peers).
 */
export function QuickFactDrawer({
  symbol,
  onClose,
  docked = false,
  onSelectSymbol,
  onAskCopilot,
}: {
  symbol: string | null
  onClose: () => void
  docked?: boolean
  onSelectSymbol?: (symbol: string) => void
  onAskCopilot?: (symbol: string, prompt: string) => void
}) {
  useEscHandler(ESC_PRIORITY.INSPECTOR, Boolean(symbol), onClose)
  useReportAiContext(symbol ? { focusSymbol: symbol } : {})
  const navigate = useNavigate()
  void onSelectSymbol

  const q = useQuery({
    ...quickFactQuery(symbol ?? ''),
    enabled: Boolean(symbol),
  })
  const fact = q.data ?? null

  if (!symbol) return null

  const tech = fact?.technicals
  const ohlcv = fact?.ohlcv
  const earnWin = classifyEarningsWindow(fact?.earnings_countdown_days ?? null)

  const panel = (
    <aside
      aria-label={`标的速览 ${symbol}`}
      className={cn(
        'flex h-full flex-col border-l border-border-strong',
        docked ? 'w-full bg-transparent' : 'w-full max-w-[500px] bg-surface shadow-2xl',
      )}
      onClick={(e) => e.stopPropagation()}
    >
        <header className="flex items-start justify-between gap-3 border-b border-border px-4 py-3">
          <div className="min-w-0 space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="font-mono text-lg font-semibold text-primary">{symbol}</h2>
              {fact?.name && fact.name !== symbol && (
                <span className="truncate text-xs text-secondary">{fact.name}</span>
              )}
              {fact?.kind && <StatusBadge tone="neutral">{fact.kind}</StatusBadge>}
              {fact?.list_bucket && <StatusBadge tone="info">{humanizeBucket(fact.list_bucket)}</StatusBadge>}
            </div>
            <div className="flex flex-wrap items-baseline gap-2.5 tabular-nums">
              <span className="font-mono text-base font-semibold text-primary">
                {fact?.price != null ? `$${price(fact.price)}` : '—'}
              </span>
              <span className={cn('font-mono text-xs font-medium', changeColor(fact?.ret_1d_pct))}>
                1D {fmtPct(fact?.ret_1d_pct)}
              </span>
              <span className={cn('font-mono text-xs', changeColor(fact?.ret_1m_pct))}>
                20D {fmtPct(fact?.ret_1m_pct)}
              </span>
              {fact?.as_of && <span className="font-mono text-xs text-muted">{fact.as_of}</span>}
            </div>
            <div className="pt-1">
              <button
                type="button"
                data-testid="quick-fact-open-valuation-desk"
                onClick={() => {
                  onClose()
                  void navigate(`/valuation/${encodeURIComponent(symbol)}`)
                }}
                className="inline-flex items-center gap-1 rounded-md border border-info/35 bg-info/[0.08] px-2.5 py-1 text-xs font-medium text-info transition-colors hover:bg-info/15 hover:text-primary"
              >
                <span>打开估值体检台 →</span>
              </button>
            </div>
          </div>
            <button
              type="button"
              onClick={onClose}
              aria-label="关闭速览抽屉"
              className="rounded-md border border-border p-1.5 text-muted hover:bg-hover hover:text-primary"
            >
              <X className="h-4 w-4" aria-hidden="true" />
            </button>
        </header>

        <div className="flex-1 space-y-4 overflow-y-auto px-4 py-4">
          {q.isLoading && <div className="text-xs text-muted">读取中…</div>}
          {q.isError && <div className="text-xs text-neg">速览数据读取失败。</div>}

          {fact && (
            <>
              {/* Technicals & OHLCV */}
              <section className="space-y-2">
                <h3 className="text-xs font-semibold text-primary">技术面与波动</h3>
                <div className="grid grid-cols-3 gap-2">
                  <MetricTile label="EMA20" value={tech?.ema20 != null ? `$${price(tech.ema20)}` : '—'} />
                  <MetricTile
                    label="距 EMA20"
                    value={fmtPct(tech?.vs_ema20_pct)}
                    toneClass={changeColor(tech?.vs_ema20_pct)}
                  />
                  <MetricTile
                    label="ATR14 / %"
                    value={
                      tech?.atr14 != null || tech?.atr14_pct != null
                        ? `${tech?.atr14 != null ? `$${tech.atr14.toFixed(2)}` : '—'} (${tech?.atr14_pct != null ? `${tech.atr14_pct.toFixed(1)}%` : '—'})`
                        : '—'
                    }
                  />
                  <MetricTile label="MA50" value={tech?.ma50 != null ? `$${price(tech.ma50)}` : '—'} />
                  <MetricTile label="MA200" value={tech?.ma200 != null ? `$${price(tech.ma200)}` : '—'} />
                  <MetricTile
                    label="距 MA200"
                    value={fmtPct(tech?.ma200_pct)}
                    toneClass={changeColor(tech?.ma200_pct)}
                  />
                  <MetricTile label="52W 低" value={tech?.low_52w != null ? `$${price(tech.low_52w)}` : '—'} />
                  <MetricTile label="52W 高" value={tech?.high_52w != null ? `$${price(tech.high_52w)}` : '—'} />
                  <MetricTile
                    label="52W 回撤"
                    value={fmtPct(tech?.dd_52w_pct)}
                    toneClass={changeColor(tech?.dd_52w_pct)}
                  />
                </div>
                {ohlcv && (
                  <div className="flex flex-wrap gap-3 rounded border border-border/70 bg-canvas/50 px-3 py-1.5 font-mono text-xs text-secondary tabular-nums">
                    <span>O {price(ohlcv.open)}</span>
                    <span>H {price(ohlcv.high)}</span>
                    <span>L {price(ohlcv.low)}</span>
                    <span>C {price(ohlcv.close)}</span>
                    {ohlcv.volume != null && <span>Vol {Math.round(ohlcv.volume).toLocaleString()}</span>}
                  </div>
                )}
              </section>

              {/* Earnings Countdown */}
              <section className="flex items-center justify-between rounded-md border border-border bg-canvas/60 px-3 py-2 text-xs">
                <span className="text-muted">财报窗口</span>
                {fact.earnings_countdown_days != null ? (
                  <StatusBadge tone={earnWin?.level === 'high' ? 'neg' : 'neutral'}>
                    {fact.next_earnings ? `${fact.next_earnings} · ` : ''}
                    距财报 {fact.earnings_countdown_days} 天
                  </StatusBadge>
                ) : (
                  <span className="text-muted">暂无排期</span>
                )}
              </section>

              {/* Active System Alerts */}
              {fact.system_alerts && fact.system_alerts.length > 0 && (
                <section className="space-y-2">
                  <div className="flex items-center gap-1.5 text-xs font-semibold text-primary">
                    <AlertTriangle className="h-3.5 w-3.5 text-warn" aria-hidden="true" />
                    <span>活跃提醒（{fact.system_alerts.length}）</span>
                  </div>
                  <div className="space-y-1.5">
                    {fact.system_alerts.map((a, idx) => {
                      const tone: StatusBadgeTone =
                        a.severity === 'high' ? 'neg' : a.severity === 'medium' ? 'warn' : 'info'
                      return (
                        <div key={`${a.kind}-${idx}`} className="rounded border border-border bg-canvas/50 px-3 py-2 text-xs">
                          <div className="flex items-center gap-1.5 font-medium text-primary">
                            <StatusBadge tone={tone}>{humanizeSeverity(a.severity)}</StatusBadge>
                            <span>{a.title}</span>
                          </div>
                          <p className="mt-1 text-xs text-secondary">{a.detail}</p>
                        </div>
                      )
                    })}
                  </div>
                </section>
              )}

              {/* TA Dossier Card (ONLY dossier/1 targets — ZERO auto-model) */}
              {fact.pending_dossier_review && <PendingDossierCard review={fact.pending_dossier_review} />}
              {fact.active_dossier_summary ? (
                <ActiveDossierCard summary={fact.active_dossier_summary} currentPrice={fact.price} />
              ) : (
                !fact.pending_dossier_review && (
                  <section className="rounded-md border border-dashed border-border-strong px-3 py-3 text-xs text-muted">
                    暂无已归档 TA 研究档案。深度估值由外部研究流按需建档并核验发布。
                  </section>
                )
              )}

              {/* Active Triggers */}
              <section className="space-y-2">
                <div className="flex items-center gap-1.5 text-xs font-semibold text-primary">
                  <Bell className="h-3.5 w-3.5 text-info" aria-hidden="true" />
                  <span>条件提醒（{fact.active_triggers?.length ?? 0}）</span>
                </div>
                <TriggerList triggers={fact.active_triggers ?? []} />
              </section>

              {/* Recent Catalysts */}
              <section className="space-y-2">
                <div className="flex items-center gap-1.5 text-xs font-semibold text-primary">
                  <Newspaper className="h-3.5 w-3.5 text-secondary" aria-hidden="true" />
                  <span>近期催化（{fact.recent_briefs?.length ?? 0}）</span>
                </div>
                {!fact.recent_briefs || fact.recent_briefs.length === 0 ? (
                  <div className="text-xs text-muted">近 14 天暂无个股催化简报。</div>
                ) : (
                  <ul className="space-y-1.5">
                    {fact.recent_briefs.map((b) => (
                      <li key={b.id} className="rounded border border-border bg-canvas/50 px-3 py-2 text-xs">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <StatusBadge tone="neutral">
                            {CATALYST_LABELS[b.catalyst_type ?? ''] ?? b.catalyst_type ?? '催化'}
                          </StatusBadge>
                          <span className="font-medium text-primary">{b.title}</span>
                        </div>
                        <p className="mt-1 text-xs leading-relaxed text-secondary">{b.summary}</p>
                        {isSafeHttpsUrl(b.source_url) && (
                          <a
                            href={b.source_url}
                            target="_blank"
                            rel="noreferrer"
                            className="mt-1 inline-block text-xs text-info hover:underline"
                          >
                            {b.source_name || '来源链接'}
                          </a>
                        )}
                      </li>
                    ))}
                  </ul>
                )}
              </section>
              {onAskCopilot && (
                <button
                  type="button"
                  onClick={() => onAskCopilot(symbol, `请结合 ${symbol} 当前技术面、提醒与 TA 档案给出客观风险要点。`)}
                  className="w-full rounded-md border border-info/35 bg-info/[0.08] px-3 py-2 text-xs font-medium text-info hover:bg-info/[0.15]"
                >
                  问 {AI_NAME} 此标的
                </button>
              )}
            </>
          )}
        </div>
      </aside>
  )

  if (docked) return panel
  return (
    <div
      className="fixed inset-0 z-50 flex justify-end bg-black/45 backdrop-blur-[1px]"
      role="dialog"
      aria-modal="true"
      aria-label={`${symbol} 标的速览`}
      onClick={onClose}
    >
      {panel}
    </div>
  )
}
