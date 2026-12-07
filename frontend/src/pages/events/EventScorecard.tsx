import { AlertTriangle, CheckCircle2, Play, ShieldAlert, XCircle } from 'lucide-react'
import { Fragment } from 'react'
import { cn } from '@/lib/utils'
import {
  type DriftedRef,
  fmtSignedPct,
  fmtSignedPp,
  fmtWinRate,
  LOW_EPISODE_THRESHOLD,
  type ParsedBacktestReport,
  type ParsedBucketStats,
  type ParsedHorizonComparison,
} from './eventsHelpers'

type BucketRowDef = {
  key: 'triggered' | 'control' | 'unconditional'
  label: string
  stats: ParsedBucketStats
  emphasize: boolean
}

function horizonRows(h: ParsedHorizonComparison, controlLabel: string): BucketRowDef[] {
  return [
    { key: 'triggered', label: '触发组', stats: h.triggered, emphasize: true },
    { key: 'control', label: controlLabel, stats: h.control, emphasize: false },
    { key: 'unconditional', label: '无条件全样本', stats: h.unconditional, emphasize: false },
  ]
}

export function EventScorecard({
  report,
  driftedRefs,
  latestVersionByKey,
  onRunBacktest,
  backtestPending,
}: {
  report: ParsedBacktestReport | null
  driftedRefs: DriftedRef[]
  latestVersionByKey: Map<string, number>
  onRunBacktest: () => void
  backtestPending: boolean
}) {
  if (!report) {
    return (
      <section
        aria-label="回测记分卡"
        className="flex flex-col items-start gap-3 rounded-lg border border-dashed bg-neutral-50/70 p-6 text-xs"
      >
        <div className="space-y-1">
          <h2 className="text-sm font-medium text-foreground">该版本尚未运行回测</h2>
          <p className="text-muted-foreground">
            事件规则必须经过全历史防前瞻回测，并满足硬门槛（主核对窗口 ≥63 日、触发样本 ≥100、独立事件 ≥4 轮、同向中位差
            ≥1.5 pp）后，方可挂出到页 1 总览。
          </p>
        </div>
        <button
          type="button"
          onClick={onRunBacktest}
          disabled={backtestPending}
          className="inline-flex h-8 items-center gap-1.5 rounded-md bg-foreground px-3 text-xs font-medium text-background transition-opacity hover:opacity-90 disabled:opacity-50"
        >
          <Play className="h-3.5 w-3.5" aria-hidden="true" />
          <span>{backtestPending ? '回测计算中…' : '立即运行回测'}</span>
        </button>
      </section>
    )
  }

  const { gate } = report
  const metricLabel = gate.metric === 'return' ? '收益中位数' : '回撤中位数'
  const directionLabel = gate.direction === 'better' ? '更好' : '更差'
  const controlLabel = report.control_mode === 'condition_subset' ? '对照组 (条件子集)' : '对照组 (未触发日)'
  const lowEpisodes = report.triggered_days > 0 && report.independent_episodes < LOW_EPISODE_THRESHOLD
  const pinnedEntries = Object.entries(report.referenced_event_versions)

  return (
    <section aria-label="回测记分卡" className="flex flex-col gap-3">
      {/* Hard Gate Verdict Banner */}
      <div
        className={cn(
          'rounded-lg border px-3.5 py-2.5 text-xs',
          gate.passed ? 'border-emerald-200 bg-emerald-50/70' : 'border-red-200 bg-red-50/70',
        )}
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            {gate.passed ? (
              <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-700" aria-hidden="true" />
            ) : (
              <XCircle className="h-4 w-4 shrink-0 text-red-700" aria-hidden="true" />
            )}
            <span className={cn('font-semibold', gate.passed ? 'text-emerald-950' : 'text-red-950')}>
              {gate.passed ? 'PASS · 通过硬门槛' : 'FAIL · 未通过硬门槛'}
            </span>
            <span className="text-muted-foreground tabular-nums">
              {gate.primary_horizon}日{metricLabel} · 预期{directionLabel} · 样本 {gate.observed_samples}（≥
              {gate.min_samples}） · 独立轮次 {gate.observed_episodes ?? report.independent_episodes}（≥
              {gate.min_independent_episodes}） · 同向中位差{' '}
              {gate.observed_spread_pp != null ? fmtSignedPp(gate.observed_spread_pp) : '—'}（≥
              {gate.min_spread_pp.toFixed(2)} pp）
            </span>
          </div>
          <span className="text-[11px] text-muted-foreground tabular-nums">引擎 {report.events_version}</span>
        </div>
        {!gate.passed && gate.reasons.length > 0 && (
          <ul className="mt-2 list-disc space-y-0.5 pl-5 text-red-900">
            {gate.reasons.map((reason) => (
              <li key={reason}>{reason}</li>
            ))}
          </ul>
        )}
      </div>

      {/* Reference Version Drift Banner */}
      {driftedRefs.length > 0 && (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-300 bg-amber-50 px-3.5 py-2.5 text-xs text-amber-950"
        >
          <div className="flex items-start gap-2">
            <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-amber-700" aria-hidden="true" />
            <div className="space-y-0.5">
              <p className="font-medium">引用子事件版本已漂移，禁止直接挂出</p>
              <ul className="list-disc pl-4 text-[11px]">
                {driftedRefs.map((ref) => (
                  <li key={ref.key}>{ref.reason}</li>
                ))}
              </ul>
            </div>
          </div>
          <button
            type="button"
            onClick={onRunBacktest}
            disabled={backtestPending}
            className="inline-flex h-7 shrink-0 items-center gap-1 rounded border border-amber-400 bg-background px-2.5 text-xs font-medium text-amber-950 hover:bg-amber-100/60 disabled:opacity-50"
          >
            <Play className="h-3 w-3" aria-hidden="true" />
            <span>{backtestPending ? '重跑中…' : '重新回测'}</span>
          </button>
        </div>
      )}

      {/* Headline Overfitting & Sample KPI Strip — Prominently Highlights Independent Episodes */}
      <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-4">
        <div
          className={cn(
            'rounded-lg border px-3 py-2 text-xs',
            lowEpisodes ? 'border-amber-300 bg-amber-50/70' : 'bg-background',
          )}
        >
          <div className="flex items-center justify-between gap-1 text-[11px] text-muted-foreground">
            <span>独立触发段</span>
            {lowEpisodes ? (
              <span className="inline-flex items-center gap-0.5 rounded bg-amber-200/80 px-1.5 py-0 text-[10px] font-medium text-amber-950">
                <AlertTriangle className="h-2.5 w-2.5" aria-hidden="true" />
                <span>&lt;{LOW_EPISODE_THRESHOLD} 聚集风险</span>
              </span>
            ) : report.independent_episodes >= LOW_EPISODE_THRESHOLD ? (
              <span className="rounded bg-emerald-100 px-1.5 py-0 text-[10px] font-medium text-emerald-900">
                ≥{LOW_EPISODE_THRESHOLD} 独立轮次
              </span>
            ) : (
              <span className="text-[10px]">无触发</span>
            )}
          </div>
          <div className="mt-1 flex items-baseline gap-1.5 tabular-nums">
            <span className={cn('text-lg font-semibold', lowEpisodes ? 'text-amber-950' : 'text-foreground')}>
              {report.independent_episodes}
            </span>
            <span className="text-[11px] text-muted-foreground">段（按 ≥{gate.primary_horizon}日去重叠）</span>
          </div>
        </div>

        <div className="rounded-lg border bg-background px-3 py-2 text-xs">
          <div className="text-[11px] text-muted-foreground">回测区间</div>
          <div className="mt-1 font-medium text-foreground tabular-nums">
            {report.date_start ?? '—'} ~ {report.date_end ?? '—'}
          </div>
          <div className="mt-0.5 text-[11px] text-muted-foreground tabular-nums">
            共 {report.total_calendar_days} 个交易日
          </div>
        </div>

        <div className="rounded-lg border bg-background px-3 py-2 text-xs">
          <div className="text-[11px] text-muted-foreground">触发日 / 对照日</div>
          <div className="mt-1 flex items-baseline gap-1.5 tabular-nums">
            <span className="text-base font-semibold text-foreground">{report.triggered_days}</span>
            <span className="text-muted-foreground">/</span>
            <span className="text-sm font-medium text-muted-foreground">{report.control_days}</span>
          </div>
          <div className="mt-0.5 text-[11px] text-muted-foreground">{controlLabel}</div>
        </div>

        <div className="rounded-lg border bg-background px-3 py-2 text-xs">
          <div className="text-[11px] text-muted-foreground">有效评估 / 数据不足日</div>
          <div className="mt-1 flex items-baseline gap-1.5 tabular-nums">
            <span className="text-base font-semibold text-foreground">{report.evaluated_days}</span>
            <span className="text-muted-foreground">/</span>
            <span className="text-sm font-medium text-muted-foreground">{report.insufficient_days}</span>
          </div>
          <div className="mt-0.5 text-[11px] text-muted-foreground">缺失日不补零、不混入对照桶</div>
        </div>
      </div>

      {/* Overfitting & Sample Warnings */}
      {report.overfitting_warnings.length > 0 && (
        <div
          aria-label="过拟合与样本警示"
          className="rounded-lg border border-amber-200 bg-amber-50/70 px-3.5 py-2.5 text-xs text-amber-950"
        >
          <div className="flex items-center gap-1.5 font-medium">
            <AlertTriangle className="h-3.5 w-3.5 shrink-0 text-amber-700" aria-hidden="true" />
            <span>过拟合与样本外风险提示（{report.overfitting_warnings.length}）</span>
          </div>
          <ul className="mt-1.5 list-disc space-y-0.5 pl-5 text-[11px]">
            {report.overfitting_warnings.map((w) => (
              <li key={w}>{w}</li>
            ))}
          </ul>
        </div>
      )}

      {/* Multi-Horizon 3-Group Forward Comparison Table */}
      <div className="overflow-x-auto rounded-lg border bg-background">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b bg-neutral-50/80 px-3 py-1.5 text-xs">
          <span className="font-medium text-foreground">分周期前瞻收益与回撤对照（SPX 基准）</span>
          <span className="text-[11px] text-muted-foreground">
            ★ 为主核对窗口（{gate.primary_horizon}日）；中位差 = 触发组中位数 − 对照组中位数
          </span>
        </div>
        <table className="w-full text-xs tabular-nums">
          <thead className="border-b bg-neutral-50/40 text-[11px] text-muted-foreground">
            <tr>
              <th className="px-2.5 py-1.5 text-left font-normal">窗口</th>
              <th className="px-2.5 py-1.5 text-left font-normal">分组</th>
              <th className="px-2 py-1.5 text-right font-normal">样本数</th>
              <th className="px-2 py-1.5 text-right font-normal">胜率</th>
              <th className="px-2 py-1.5 text-right font-normal">收益中位</th>
              <th className="px-2 py-1.5 text-right font-normal">收益均值</th>
              <th className="px-2 py-1.5 text-right font-normal">回撤中位</th>
              <th className="px-2 py-1.5 text-right font-normal">最大回撤</th>
              <th className="px-2.5 py-1.5 text-right font-normal">中位差 (收益 / 回撤)</th>
            </tr>
          </thead>
          <tbody>
            {report.horizons.map((h) => {
              const isPrimary = h.horizon_days === gate.primary_horizon
              const rows = horizonRows(h, controlLabel)
              return (
                <Fragment key={h.horizon_days}>
                  {rows.map((r, rowIdx) => (
                    <tr
                      key={`${h.horizon_days}-${r.key}`}
                      className={cn(
                        'border-b last:border-b-0',
                        rowIdx === rows.length - 1 && 'border-b-neutral-300',
                        isPrimary && r.emphasize ? 'bg-sky-50/50' : isPrimary ? 'bg-neutral-50/40' : '',
                      )}
                    >
                      <td className="px-2.5 py-1.5 font-medium whitespace-nowrap">
                        {rowIdx === 0 ? (
                          <span className="inline-flex items-center gap-1">
                            <span>{h.horizon_days}日</span>
                            {isPrimary && (
                              <span className="rounded bg-foreground px-1 py-0 text-[10px] font-medium text-background">
                                ★ 主核对
                              </span>
                            )}
                          </span>
                        ) : (
                          <span className="text-muted-foreground/40">↳</span>
                        )}
                      </td>
                      <td
                        className={cn(
                          'px-2.5 py-1.5 whitespace-nowrap',
                          r.emphasize ? 'font-medium text-foreground' : 'text-muted-foreground',
                        )}
                      >
                        {r.label}
                      </td>
                      <td className="px-2 py-1.5 text-right">{r.stats.sample_count}</td>
                      <td className="px-2 py-1.5 text-right">{fmtWinRate(r.stats.win_rate_pct)}</td>
                      <td
                        className={cn(
                          'px-2 py-1.5 text-right',
                          r.emphasize && 'font-medium',
                          r.stats.median_return_pct != null && r.stats.median_return_pct > 0
                            ? 'text-emerald-700'
                            : r.stats.median_return_pct != null && r.stats.median_return_pct < 0
                              ? 'text-red-700'
                              : 'text-muted-foreground',
                        )}
                      >
                        {fmtSignedPct(r.stats.median_return_pct)}
                      </td>
                      <td className="px-2 py-1.5 text-right text-muted-foreground">
                        {fmtSignedPct(r.stats.mean_return_pct)}
                      </td>
                      <td className="px-2 py-1.5 text-right text-muted-foreground">
                        {fmtSignedPct(r.stats.median_drawdown_pct)}
                      </td>
                      <td className="px-2 py-1.5 text-right text-muted-foreground">
                        {fmtSignedPct(r.stats.max_drawdown_pct)}
                      </td>
                      <td className="px-2.5 py-1.5 text-right whitespace-nowrap">
                        {rowIdx === 0 ? (
                          <span className="inline-flex items-center justify-end gap-1.5">
                            <span
                              className={cn(
                                isPrimary && gate.metric === 'return' ? 'font-semibold text-foreground' : 'text-muted-foreground',
                              )}
                              title="收益中位差 (触发 − 对照)"
                            >
                              {fmtSignedPp(h.spread_median_return_pp)}
                            </span>
                            <span className="text-muted-foreground/50">/</span>
                            <span
                              className={cn(
                                isPrimary && gate.metric === 'drawdown'
                                  ? 'font-semibold text-foreground'
                                  : 'text-muted-foreground',
                              )}
                              title="回撤中位差 (触发 − 对照)"
                            >
                              {fmtSignedPp(h.spread_median_drawdown_pp)}
                            </span>
                          </span>
                        ) : (
                          <span className="text-muted-foreground/40">—</span>
                        )}
                      </td>
                    </tr>
                  ))}
                </Fragment>
              )
            })}
          </tbody>
        </table>
      </div>

      {/* Bottom Metadata: Invalidation Conditions & Pinned Reference Versions */}
      <div className="grid gap-3 md:grid-cols-2">
        <div className="rounded-lg border bg-background p-3 text-xs">
          <h3 className="font-medium text-foreground">失效条件</h3>
          {report.invalidation_conditions.length === 0 ? (
            <p className="mt-1.5 text-muted-foreground">未填写自定义失效条件</p>
          ) : (
            <ul className="mt-1.5 list-disc space-y-1 pl-4 text-[11px] text-muted-foreground">
              {report.invalidation_conditions.map((item) => (
                <li key={item}>{item}</li>
              ))}
            </ul>
          )}
        </div>

        <div className="rounded-lg border bg-background p-3 text-xs">
          <h3 className="font-medium text-foreground">引用子事件版本基线</h3>
          {pinnedEntries.length === 0 ? (
            <p className="mt-1.5 text-[11px] text-muted-foreground">独立规则，未引用其他子事件。</p>
          ) : (
            <ul className="mt-1.5 flex flex-wrap gap-1.5">
              {pinnedEntries.map(([depKey, pinnedVer]) => {
                const latestVer = latestVersionByKey.get(depKey)
                const drifted = latestVer == null || latestVer !== pinnedVer
                return (
                  <li
                    key={depKey}
                    className={cn(
                      'inline-flex items-center gap-1 rounded border px-2 py-0.5 font-mono text-[11px]',
                      drifted
                        ? 'border-amber-300 bg-amber-50 text-amber-950'
                        : 'border-neutral-200 bg-neutral-50 text-foreground',
                    )}
                  >
                    <span>
                      {depKey} v{pinnedVer}
                    </span>
                    <span className="font-sans text-[10px] text-muted-foreground">
                      {drifted
                        ? latestVer == null
                          ? '已缺失 ⚠'
                          : `最新 v${latestVer} ⚠`
                        : '一致'}
                    </span>
                  </li>
                )
              })}
            </ul>
          )}
        </div>
      </div>
    </section>
  )
}
