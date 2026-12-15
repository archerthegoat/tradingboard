import { useMemo, useState } from 'react'
import type { SectorRow, SectorStretch, SectorsScreen } from '@/api/queries'
import { MethodNote, SortHeader } from '@/components/Primitives'
import { percent, ratio } from '@/lib/format'
import { cn } from '@/lib/utils'

type StretchSortKey =
  | 'ext50_pct'
  | 'ext200_pct'
  | 'sigma_200d'
  | 'rv20_pct'
  | 'rv20_rv60_ratio'
  | 'rel63_pct'

const NULL_REASON_LABEL: Record<NonNullable<SectorStretch['rank_null_reason']>, string> = {
  insufficient_obs: '有效历史不足最小分位窗口',
  stale: '行情滞后于 SPY 最新交易日',
  invalid_price: '窗口含无效价格，拒绝补零估算',
  incomplete_basket_membership: '2026 篮子成员历史未齐，仅全成员期计分位',
}

function fmtSigma(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(value)) return '—'
  return `${value > 0 ? '+' : ''}${value.toFixed(2)}σ`
}

function fmtVol(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(value)) return '—'
  return `${value.toFixed(1)}%`
}

function rankTooltip(
  metricLabel: string,
  rank: number | null | undefined,
  obs: number,
  minObs: number,
  basisStart: string | null | undefined,
  nullReason: SectorStretch['rank_null_reason'],
): string {
  const basis = basisStart ? ` · 分位起点 ${basisStart}` : ''
  if (rank == null) {
    const why = nullReason ? NULL_REASON_LABEL[nullReason] : `有效观测 ${obs} < ${minObs} 日`
    return `${metricLabel}分位 N/A（${why}；有效样本 ${obs}/${minObs} 日${basis}）`
  }
  return `${metricLabel}自身历史分位 ${rank.toFixed(1)}%（有效样本 ${obs} 日${basis}；跨行上市起点不同，仅限自身对比）`
}

/** Single-hue neutral sequential percentile bar (zero red/green diverging or threshold alarms). */
function NeutralRankCell({
  valueText,
  rank,
  obs,
  minObs,
  basisStart,
  nullReason,
  metricLabel,
}: {
  valueText: string
  rank: number | null | undefined
  obs: number
  minObs: number
  basisStart: string | null | undefined
  nullReason: SectorStretch['rank_null_reason']
  metricLabel: string
}) {
  const clamped = rank == null ? 0 : Math.min(100, Math.max(0, rank))
  const tip = rankTooltip(metricLabel, rank, obs, minObs, basisStart, nullReason)
  return (
    <div className="flex flex-col items-end gap-0.5" title={tip}>
      <span className="font-mono text-foreground">{valueText}</span>
      <div className="flex items-center gap-1">
        <div className="h-1 w-10 overflow-hidden rounded-full bg-elevated">
          {rank != null && <div className="h-full rounded-full bg-slate-400/80" style={{ width: `${clamped}%` }} />}
        </div>
        <span className="w-7 text-right font-mono text-[10px] text-muted-foreground">
          {rank == null ? 'N/A' : `${rank.toFixed(0)}%`}
        </span>
      </div>
    </div>
  )
}

function obsSummary(st: SectorStretch | null | undefined, minObs: number): { text: string; title: string } {
  if (!st || st.obs_days === 0) {
    return { text: '0 日', title: '暂无日线数据' }
  }
  const start = st.rank_basis_start ?? st.history_start
  const yearTag = start ? `自 ${start.slice(0, 4)}` : '未齐'
  const text = `${st.obs_days.toLocaleString('en-US')}日 · ${yearTag}`
  const reason = st.rank_null_reason ? `；${NULL_REASON_LABEL[st.rank_null_reason]}` : ''
  const title = `有效收盘 ${st.obs_days} 日（起于 ${st.history_start ?? '—'}）；分位统计起点 ${st.rank_basis_start ?? '未满足'}；各指标有效样本：50日 ${st.ext50_obs}、200日 ${st.ext200_obs}、σ ${st.sigma_200d_obs}、RV20 ${st.rv20_obs}（最小窗口 ${minObs} 日${reason}）`
  return { text, title }
}

export function StretchScorecard({
  data,
  groupKey,
  clusterFilter = 'all',
  selected,
  hovered,
  onHover,
  onSelect,
}: {
  data: SectorsScreen
  groupKey: string
  clusterFilter?: string
  selected: string | null
  hovered: string | null
  onHover: (symbol: string | null) => void
  onSelect: (symbol: string) => void
}) {
  // Default order strictly preserves group/symbol order (never pre-sorted by "most stretched").
  const [sortKey, setSortKey] = useState<StretchSortKey | null>(null)
  const rawGroup = useMemo(() => data.groups.find((g) => g.key === groupKey) ?? null, [data.groups, groupKey])

  const rows = useMemo(() => {
    if (!rawGroup) return []
    const base =
      groupKey === 'themes' && clusterFilter !== 'all'
        ? rawGroup.rows.filter((r) => r.cluster === clusterFilter)
        : rawGroup.rows
    if (!sortKey) return base
    return [...base].sort((a, b) => {
      const av = a.stretch?.[sortKey]
      const bv = b.stretch?.[sortKey]
      if (av == null && bv == null) return 0
      if (av == null) return 1
      if (bv == null) return -1
      return bv - av
    })
  }, [clusterFilter, groupKey, rawGroup, sortKey])

  if (!rawGroup) return null

  const minObs = data.stretch_min_obs ?? 252
  const customBaskets = rows.filter((r) => r.stretch?.is_custom_basket)
  const basketCaveat = customBaskets.find((r) => r.stretch?.basket_caveat)?.stretch?.basket_caveat
  const toggleSort = (key: StretchSortKey) => setSortKey((cur) => (cur === key ? null : key))

  return (
    <section
      aria-label="伸展与波动分位卡"
      className="flex flex-col overflow-hidden rounded-lg border border-border bg-surface"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border bg-inset px-3 py-1.5">
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <h2 className="font-semibold text-foreground">伸展与波动分位卡</h2>
          <span className="text-[11px] text-muted-foreground">Sector Stretch &amp; Volatility Scorecard</span>
          <span className="rounded border border-border bg-elevated px-1.5 py-0.5 font-mono text-[10px] font-medium text-muted-foreground">
            纯描述性分位 · 非预测信号（{data.evidence_status ?? 'descriptive_only'}）
          </span>
        </div>
        <div className="flex flex-wrap items-center gap-2 text-[11px] text-muted-foreground">
          {sortKey && (
            <button
              type="button"
              onClick={() => setSortKey(null)}
              className="rounded border border-border-strong bg-surface px-1.5 py-0.5 text-[10px] text-foreground transition-colors hover:bg-hover"
            >
              恢复默认排序
            </button>
          )}
          <span className="tabular-nums">
            {rawGroup.title} · {data.stretch_version ?? 'stretch-v1'} · 最小分位窗口 {minObs} 交易日
          </span>
          <MethodNote label="分位口径" title="伸展与波动分位卡统计口径">
            <div className="space-y-1.5">
              <p>
                <strong>纯描述性读数（{data.evidence_status ?? 'descriptive_only'}）</strong>
                ：不设拟合权重、不拼综合评分、不做 B 规则预测告警。
              </p>
              <p>
                50/200 日伸展 = <code>(收盘 / 均线 − 1) × 100%</code>；200 日 σ ={' '}
                <code>(收盘 − 200日均线) / 200日总体标准差</code>（ddof=0）。
              </p>
              <p>
                RV20 = 20 交易日对数收益率样本标准差（ddof=1）年化 <code>× √252</code>；RV20/RV60
                为波动率扩张比（倍数 <code>×</code>，非百分比）；63 日相对 SPY 按共同交易日对齐。
              </p>
              <p>
                历史分位严格按 <code>≤ as_of</code> 自身扩展窗口中位秩计算，有效样本不足 {minObs}{' '}
                交易日诚实显示 <code>N/A</code>，不补零。各 ETF 上市起点不同，分位仅限自身历史对比，不可跨行等同。
              </p>
              <p>日线采用拆股调整后收盘价（不含分红）；自定义 2026 篮子仅在全成员上市期计算分位。</p>
            </div>
          </MethodNote>
        </div>
      </div>

      {customBaskets.length > 0 && (
        <div
          role="note"
          aria-label="2026 自定义篮子说明"
          className="flex flex-wrap items-center justify-between gap-2 border-b border-border bg-elevated/60 px-3 py-1.5 text-[11px] text-slate-300"
        >
          <span>
            <strong className="font-medium text-foreground">
              {basketCaveat ?? '2026 篮子 · 仅描述现状（含选股幸存者偏差，不作历史预测）'}
            </strong>
            <span className="ml-2 text-muted-foreground">
              涉及：{customBaskets.map((r) => r.symbol).join(' / ')}
            </span>
          </span>
          <span className="text-[10px] text-slate-400">分位仅在全成员均已上市窗口内计算，不足 {minObs} 日显示 N/A</span>
        </div>
      )}

      <div className="overflow-x-auto">
        <table className="w-full text-xs tabular-nums">
          <thead className="bg-inset text-[11px] text-muted-foreground">
            <tr className="border-b border-border">
              <th className="px-2.5 py-1.5 text-left font-normal">板块 / 代码</th>
              <th className="px-2 py-1.5 text-right font-normal">
                <SortHeader
                  label="50日伸展 / 分位"
                  active={sortKey === 'ext50_pct'}
                  onClick={() => toggleSort('ext50_pct')}
                />
              </th>
              <th className="px-2 py-1.5 text-right font-normal">
                <SortHeader
                  label="200日伸展 / 分位"
                  active={sortKey === 'ext200_pct'}
                  onClick={() => toggleSort('ext200_pct')}
                />
              </th>
              <th className="px-2 py-1.5 text-right font-normal">
                <SortHeader
                  label="200日 σ / 分位"
                  active={sortKey === 'sigma_200d'}
                  onClick={() => toggleSort('sigma_200d')}
                />
              </th>
              <th className="px-2 py-1.5 text-right font-normal">
                <SortHeader
                  label="RV20 / 分位"
                  active={sortKey === 'rv20_pct'}
                  onClick={() => toggleSort('rv20_pct')}
                />
              </th>
              <th className="px-2 py-1.5 text-right font-normal">
                <SortHeader
                  label="RV20/60"
                  active={sortKey === 'rv20_rv60_ratio'}
                  onClick={() => toggleSort('rv20_rv60_ratio')}
                />
              </th>
              <th className="px-2 py-1.5 text-right font-normal">
                <SortHeader
                  label="63日相对SPY"
                  active={sortKey === 'rel63_pct'}
                  onClick={() => toggleSort('rel63_pct')}
                />
              </th>
              <th className="px-2.5 py-1.5 text-right font-normal">有效样本</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row: SectorRow) => {
              const st = row.stretch
              const isSelected = selected === row.symbol
              const isHovered = hovered === row.symbol
              const obs = obsSummary(st, minObs)
              return (
                <tr
                  key={row.symbol}
                  data-stretch-symbol={row.symbol}
                  onClick={() => onSelect(row.symbol)}
                  onMouseEnter={() => onHover(row.symbol)}
                  onMouseLeave={() => onHover(null)}
                  className={cn(
                    'cursor-pointer border-b border-border last:border-0 transition-colors',
                    isSelected ? 'bg-hover' : isHovered ? 'bg-hover/70' : 'hover:bg-hover/50',
                  )}
                >
                  <td className="px-2.5 py-1.5 whitespace-nowrap">
                    <div className="flex items-center gap-1.5">
                      <span className="font-mono font-medium text-foreground">{row.symbol}</span>
                      <span className="text-muted-foreground">{row.label}</span>
                      {st?.is_custom_basket && (
                        <span
                          title={st.basket_caveat ?? '2026 篮子 · 仅描述现状（含选股幸存者偏差，不作历史预测）'}
                          className="rounded border border-border-strong bg-elevated px-1 py-0 text-[10px] font-medium text-slate-300"
                        >
                          2026 篮子·仅现状
                        </span>
                      )}
                      {st?.stale && (
                        <span
                          title={`最新日线 ${st.as_of ?? '—'} 滞后于 SPY`}
                          className="rounded border border-dashed border-border-strong px-1 py-0 text-[10px] text-slate-400"
                        >
                          滞后
                        </span>
                      )}
                    </div>
                  </td>
                  <td className="px-2 py-1.5 text-right">
                    <NeutralRankCell
                      metricLabel="50日伸展"
                      valueText={percent(st?.ext50_pct)}
                      rank={st?.ext50_pct_rank}
                      obs={st?.ext50_obs ?? 0}
                      minObs={minObs}
                      basisStart={st?.rank_basis_start}
                      nullReason={st?.rank_null_reason ?? null}
                    />
                  </td>
                  <td className="px-2 py-1.5 text-right">
                    <NeutralRankCell
                      metricLabel="200日伸展"
                      valueText={percent(st?.ext200_pct)}
                      rank={st?.ext200_pct_rank}
                      obs={st?.ext200_obs ?? 0}
                      minObs={minObs}
                      basisStart={st?.rank_basis_start}
                      nullReason={st?.rank_null_reason ?? null}
                    />
                  </td>
                  <td className="px-2 py-1.5 text-right">
                    <NeutralRankCell
                      metricLabel="200日 σ"
                      valueText={fmtSigma(st?.sigma_200d)}
                      rank={st?.sigma_200d_pct_rank}
                      obs={st?.sigma_200d_obs ?? 0}
                      minObs={minObs}
                      basisStart={st?.rank_basis_start}
                      nullReason={st?.rank_null_reason ?? null}
                    />
                  </td>
                  <td className="px-2 py-1.5 text-right">
                    <NeutralRankCell
                      metricLabel="RV20"
                      valueText={fmtVol(st?.rv20_pct)}
                      rank={st?.rv20_pct_rank}
                      obs={st?.rv20_obs ?? 0}
                      minObs={minObs}
                      basisStart={st?.rank_basis_start}
                      nullReason={st?.rank_null_reason ?? null}
                    />
                  </td>
                  <td className="px-2 py-1.5 text-right font-mono text-foreground">
                    {ratio(st?.rv20_rv60_ratio)}
                  </td>
                  <td
                    className="px-2 py-1.5 text-right font-mono text-foreground"
                    title={st?.rel63_as_of ? `按共同交易日对齐至 ${st.rel63_as_of}` : undefined}
                  >
                    {percent(st?.rel63_pct)}
                  </td>
                  <td className="px-2.5 py-1.5 text-right font-mono text-[11px] text-muted-foreground whitespace-nowrap" title={obs.title}>
                    {obs.text}
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
    </section>
  )
}
