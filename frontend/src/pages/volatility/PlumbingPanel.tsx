import { useMemo } from 'react'
import type { PlumbingPanel as PlumbingPanelData, PlumbingSeries } from '@/api/queries'
import { type SyncedGroupPane, SyncedPaneGroup } from '@/components/charts/SyncedPaneGroup'
import { MethodNote } from '@/components/Primitives'
import type { ChartRange } from '@/lib/chartRange'
import { cn } from '@/lib/utils'

export const FUNDING_STATE_STYLE: Record<
  PlumbingPanelData['summary']['funding_state'],
  { label: string; shortLabel: string; chip: string; dot: string }
> = {
  ample: {
    label: '充裕（ample）',
    shortLabel: '充裕',
    chip: 'border-emerald-500/25 bg-emerald-500/12 text-emerald-300',
    dot: 'bg-emerald-400',
  },
  tightening: {
    label: '边际收紧（tightening）',
    shortLabel: '边际收紧',
    chip: 'border-amber-500/28 bg-amber-500/14 text-amber-300',
    dot: 'bg-amber-400',
  },
  stressed: {
    label: '承压（stressed）',
    shortLabel: '承压',
    chip: 'border-rose-500/28 bg-rose-500/14 text-rose-300',
    dot: 'bg-rose-400',
  },
  unknown: {
    label: '数据不足（unknown）',
    shortLabel: '数据不足',
    chip: 'border-border bg-elevated text-muted-foreground',
    dot: 'bg-slate-500',
  },
}

const PERIOD_END_LABELS: Record<string, string> = {
  year_end: '年末窗口',
  quarter_end: '季末窗口',
  month_end: '月末窗口',
  tax_date: '美税日窗口',
}

function fmtOpt(value: number | null | undefined, digits: number, suffix = '', signed = false): string {
  if (value == null || !Number.isFinite(value)) return '—'
  const sign = signed && value > 0 ? '+' : ''
  return `${sign}${value.toFixed(digits)}${suffix}`
}

function fmtPctMeta(s: PlumbingSeries | undefined): string {
  if (!s) return '扩展分位 —'
  if (s.percentile_status === 'not_applicable') return '常态多为 0 · 不计分位'
  if (s.expanding_percentile == null) return `扩展分位 历史不足（${s.n_obs} 期）`
  const since = s.history_start_observed ? `自 ${s.history_start_observed.slice(0, 4)}` : ''
  return `扩展分位 ${s.expanding_percentile.toFixed(0)}%${since ? `（${since} · ${s.n_obs}期）` : ''}`
}

export function PlumbingPanel({
  data,
  range,
  embeddedInDisclosure = false,
}: {
  data: PlumbingPanelData
  range: ChartRange
  embeddedInDisclosure?: boolean
}) {
  const { summary, leverage_legend: legend } = data
  const stateStyle = FUNDING_STATE_STYLE[summary.funding_state]

  const byKey = useMemo(() => {
    const map = new Map<string, PlumbingSeries>()
    for (const s of data.series) map.set(s.key, s)
    return map
  }, [data.series])

  const bsByKey = useMemo(() => {
    return Object.fromEntries(data.balance_sheet_components.map((c) => [c.key, c]))
  }, [data.balance_sheet_components])

  const panes = useMemo<SyncedGroupPane[]>(() => {
    const spreadDaily = byKey.get('SOFR_IORB_BP')?.history ?? []
    const spread5d = data.sofr_iorb_5d_median_history ?? []
    const baaHist = byKey.get('BAA10Y')?.history ?? []
    const anfciHist = byKey.get('ANFCI')?.history ?? []
    const levHist = byKey.get('NFCILEVERAGE')?.history ?? []

    return [
      {
        id: 'plumbing-sofr-iorb',
        title: 'SOFR − IORB 利差与 5 日中位 (bp)',
        height: 160,
        emptyMessage: '暂无 SOFR / IORB / IOER 历史序列',
        series: [
          {
            id: 'sofr-iorb',
            label: 'SOFR−IORB (bp)',
            kind: 'line',
            data: spreadDaily.map((p) => ({ time: p.date, value: p.value })),
            formatValue: (v) => `${v.toFixed(1)} bp`,
          },
          {
            id: 'sofr-iorb-5d',
            label: '5日中位 (bp)',
            kind: 'line',
            data: spread5d.map((p) => ({ time: p.date, value: p.value })),
            formatValue: (v) => `${v.toFixed(1)} bp`,
          },
        ],
      },
      {
        id: 'plumbing-balance-sheet',
        title: '联储资产负债表拆解 ($T · 仅分项展示，不做净流动性加减)',
        height: 160,
        emptyMessage: '暂无 H.4.1 资产负债表拆解序列',
        series: [
          {
            id: 'walcl',
            label: 'WALCL 总资产 (周三)',
            kind: 'line',
            data: (bsByKey.WALCL?.history ?? []).map((p) => ({ time: p.date, value: p.value })),
            formatValue: (v) => `$${v.toFixed(2)}T`,
          },
          {
            id: 'wresbal',
            label: 'WRESBAL 准备金 (周均)',
            kind: 'line',
            data: (bsByKey.WRESBAL?.history ?? []).map((p) => ({ time: p.date, value: p.value })),
            formatValue: (v) => `$${v.toFixed(2)}T`,
          },
          {
            id: 'wdtgal',
            label: 'WDTGAL TGA (周三)',
            kind: 'line',
            data: (bsByKey.WDTGAL?.history ?? []).map((p) => ({ time: p.date, value: p.value })),
            formatValue: (v) => `$${v.toFixed(2)}T`,
          },
        ],
      },
      {
        id: 'plumbing-baa10y',
        title: 'BAA10Y 投资级信用利差 (%) · 1986+ 长历史',
        height: 160,
        emptyMessage: '暂无 BAA10Y 历史序列',
        series: [
          {
            id: 'baa10y',
            label: 'BAA10Y (%)',
            kind: 'line',
            data: baaHist.map((p) => ({ time: p.date, value: p.value })),
            formatValue: (v) => `${v.toFixed(2)}%`,
          },
        ],
      },
      {
        id: 'plumbing-nfci-leverage',
        title: 'ANFCI & NFCILEVERAGE (Z 分数 · >0 紧绷去杠杆 / <0 宽松扩张)',
        height: 160,
        emptyMessage: '暂无 ANFCI / NFCILEVERAGE 历史序列',
        series: [
          {
            id: 'anfci',
            label: 'ANFCI',
            kind: 'line',
            data: anfciHist.map((p) => ({ time: p.date, value: p.value })),
            formatValue: (v) => v.toFixed(2),
          },
          {
            id: 'nfcileverage',
            label: 'NFCILEVERAGE',
            kind: 'line',
            data: levHist.map((p) => ({ time: p.date, value: p.value })),
            formatValue: (v) => v.toFixed(2),
          },
        ],
      },
    ]
  }, [byKey, bsByKey, data.sofr_iorb_5d_median_history])

  const spreadSeries = byKey.get('SOFR_IORB_BP')
  const srfSeries = byKey.get('RPONTSYD')
  const rrpSeries = byKey.get('RRPONTSYD')
  const resSeries = byKey.get('WRESBAL')
  const baaSeries = byKey.get('BAA10Y')
  const anfciSeries = byKey.get('ANFCI')
  const levSeries = byKey.get('NFCILEVERAGE')

  const periodEndText = summary.is_period_end_window
    ? (PERIOD_END_LABELS[summary.period_end_reason ?? ''] ?? '期末/税日窗口')
    : null
  const missingInputs = summary.missing_inputs ?? []
  const staleInputs = summary.stale_inputs ?? []

  return (
    <section
      id={embeddedInDisclosure ? undefined : 'plumbing'}
      aria-label="Funding, Credit & Leverage Context"
      className={cn(
        'flex flex-col gap-3',
        !embeddedInDisclosure && 'rounded-lg border border-border bg-surface p-3',
      )}
    >
      {/* Panel Header */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border pb-2">
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <h2 className="text-sm font-semibold text-foreground">Funding, Credit &amp; Leverage Context</h2>
          <span className={cn('inline-flex items-center gap-1 rounded border px-2 py-0.5 font-medium', stateStyle.chip)}>
            <span className={cn('h-1.5 w-1.5 rounded-full', stateStyle.dot)} aria-hidden="true" />
            <span>{stateStyle.label}</span>
          </span>
          {periodEndText && (
            <span className="rounded border border-amber-500/28 bg-amber-500/14 px-1.5 py-0.5 text-[11px] text-amber-300">
              {periodEndText}（排除单日 SRF 毛刺）
            </span>
          )}
          <span className="rounded border border-border bg-inset px-1.5 py-0.5 text-[11px] text-muted-foreground">
            纯描述性管道水位 · 非择时或交易信号（{data.predictive_validity}）
          </span>
        </div>
        <div className="flex items-center gap-2 text-[11px] text-muted-foreground">
          <span className="font-mono tabular-nums">
            {data.methodology_version} · 截至 {data.as_of ?? '—'}
          </span>
          <MethodNote label="管道口径" title="宏观资金管道、因果滞后与分档口径">
            <div className="space-y-1.5">
              <p>
                <strong>机械分档（非拟合）</strong>：<code>ample</code>（5日中位 ≤ 0bp 且非期末 SRF = 0）；
                <code>tightening</code>（0 &lt; 5日中位 ≤ 5bp，或 ON RRP &lt; $50B 且准备金 13 周下行，或非期末 0 &lt; SRF ≤ $0.5B）；
                <code>stressed</code>（5日中位 &gt; 5bp 或非期末 SRF &gt; $0.5B）；缺数或过期一律 <code>unknown</code>。
              </p>
              <p>
                <strong>因果滞后对齐</strong>：IORB/IOER 为 T+0；SOFR/RPONTSYD/RRPONTSYD/BAA10Y 为 T+1；H.4.1（WRESBAL/WALCL/WDTGAL）周三观测、周五可用；
                ANFCI/NFCILEVERAGE 周五截止、次周三发布（+5d）且每周重估全历史。全部历史分位严格采用扩展窗口（expanding-window），无全样本前瞻。
              </p>
              <p>
                <strong>显式不做项</strong>：严禁构造 <code>WALCL − TGA − RRP</code> 净流动性综合指数或拟合股价回归。
              </p>
            </div>
          </MethodNote>
        </div>
      </div>

      {/* 6 KPI Context Cards */}
      <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-6">
        {/* 1. SOFR - IORB */}
        <article aria-label="SOFR − IORB 利差" className="rounded-md border border-border bg-inset p-2.5 text-xs tabular-nums">
          <div className="flex items-center justify-between gap-1 text-[11px] text-muted-foreground">
            <span>SOFR − IORB (5日中位)</span>
            <span className="font-mono">{summary.admin_rate_source ?? 'IORB/IOER'}</span>
          </div>
          <div className="mt-1 flex items-baseline gap-1.5">
            <span className="font-mono text-base font-semibold text-foreground">
              {fmtOpt(summary.sofr_iorb_5d_median_bp, 1, ' bp', true)}
            </span>
            <span className="font-mono text-[11px] text-muted-foreground">
              单日 {fmtOpt(summary.sofr_iorb_bp, 1, ' bp', true)}
            </span>
          </div>
          <div className="mt-1 text-[10px] text-muted-foreground">{fmtPctMeta(spreadSeries)}</div>
          <div className="mt-0.5 text-[10px] text-slate-400">观测日 {spreadSeries?.obs_date ?? '—'}（T+1）</div>
        </article>

        {/* 2. SRF */}
        <article aria-label="SRF 动用" className="rounded-md border border-border bg-inset p-2.5 text-xs tabular-nums">
          <div className="flex items-center justify-between gap-1 text-[11px] text-muted-foreground">
            <span>SRF 动用</span>
            <span className="font-mono">RPONTSYD</span>
          </div>
          <div className="mt-1 flex items-baseline gap-1.5">
            <span className="font-mono text-base font-semibold text-foreground">
              {summary.srf_takeup_bn == null ? '—' : `$${summary.srf_takeup_bn.toFixed(3)}B`}
            </span>
          </div>
          <div className="mt-1 text-[10px] text-muted-foreground">
            近 252 日动用 {data.srf_takeup_days_252 ?? '—'} 天 · 非期末 &gt;$0.5B 承压
          </div>
          <div className="mt-0.5 text-[10px] text-slate-400">观测日 {srfSeries?.obs_date ?? '—'}（T+1）</div>
        </article>

        {/* 3. ON RRP */}
        <article aria-label="ON RRP 缓冲" className="rounded-md border border-border bg-inset p-2.5 text-xs tabular-nums">
          <div className="flex items-center justify-between gap-1 text-[11px] text-muted-foreground">
            <span>ON RRP 缓冲</span>
            <span className="font-mono">RRPONTSYD</span>
          </div>
          <div className="mt-1 flex items-baseline gap-1.5">
            <span className="font-mono text-base font-semibold text-foreground">
              {summary.rrp_buffer_bn == null ? '—' : `$${summary.rrp_buffer_bn.toFixed(2)}B`}
            </span>
            <span className="font-mono text-[11px] text-muted-foreground">
              1M {fmtOpt(rrpSeries?.change_1m, 1, 'B', true)}
            </span>
          </div>
          <div className="mt-1 text-[10px] text-muted-foreground">{fmtPctMeta(rrpSeries)}</div>
          <div className="mt-0.5 text-[10px] text-slate-400">观测日 {rrpSeries?.obs_date ?? '—'}（T+1）</div>
        </article>

        {/* 4. Reserves */}
        <article aria-label="银行准备金" className="rounded-md border border-border bg-inset p-2.5 text-xs tabular-nums">
          <div className="flex items-center justify-between gap-1 text-[11px] text-muted-foreground">
            <span>银行准备金 (周均)</span>
            <span className="font-mono">WRESBAL</span>
          </div>
          <div className="mt-1 flex items-baseline gap-1.5">
            <span className="font-mono text-base font-semibold text-foreground">
              {summary.reserves_tn == null ? '—' : `$${summary.reserves_tn.toFixed(3)}T`}
            </span>
          </div>
          <div className="mt-1 text-[10px] text-muted-foreground">
            13周 {fmtOpt(data.reserves_13w_change_tn, 3, 'T', true)} · 4周 {fmtOpt(data.reserves_4w_change_tn, 3, 'T', true)}
          </div>
          <div className="mt-0.5 text-[10px] text-slate-400">
            观测日 {resSeries?.obs_date ?? '—'}（H.4.1 周五可用）
          </div>
        </article>

        {/* 5. BAA10Y */}
        <article aria-label="BAA10Y 投资级利差" className="rounded-md border border-border bg-inset p-2.5 text-xs tabular-nums">
          <div className="flex items-center justify-between gap-1 text-[11px] text-muted-foreground">
            <span>BAA10Y 信用利差</span>
            <span className="rounded border border-sky-500/28 bg-sky-500/14 px-1 text-[10px] text-sky-300">可回测</span>
          </div>
          <div className="mt-1 flex items-baseline gap-1.5">
            <span className="font-mono text-base font-semibold text-foreground">{fmtOpt(summary.baa10y_pct, 2, '%')}</span>
            <span className="font-mono text-[11px] text-muted-foreground">
              1M {fmtOpt(baaSeries?.change_1m, 2, 'pp', true)}
            </span>
          </div>
          <div className="mt-1 text-[10px] text-muted-foreground">{fmtPctMeta(baaSeries)}</div>
          <div className="mt-0.5 text-[10px] text-slate-400">观测日 {baaSeries?.obs_date ?? '—'}（T+1）</div>
        </article>

        {/* 6. ANFCI & NFCILEVERAGE */}
        <article aria-label="ANFCI 与 NFCILEVERAGE" className="rounded-md border border-border bg-inset p-2.5 text-xs tabular-nums">
          <div className="flex items-center justify-between gap-1 text-[11px] text-muted-foreground">
            <span>ANFCI / 杠杆</span>
            <span>周度重估</span>
          </div>
          <div className="mt-1 flex items-baseline gap-2 font-mono">
            <span className="text-sm font-semibold text-foreground" title="ANFCI">
              {fmtOpt(summary.anfci, 2, '', true)}
            </span>
            <span className="text-muted-foreground">/</span>
            <span
              className={cn(
                'text-sm font-semibold',
                legend.sign_state === 'tight_stress'
                  ? 'text-neg'
                  : legend.sign_state === 'loose_expansion'
                    ? 'text-pos'
                    : 'text-foreground',
              )}
              title="NFCILEVERAGE"
            >
              {fmtOpt(summary.nfci_leverage, 2, '', true)}
            </span>
          </div>
          <div className="mt-1 text-[10px] text-muted-foreground">
            杠杆 {fmtPctMeta(levSeries)} · 金融条件 {anfciSeries?.expanding_percentile != null ? `${anfciSeries.expanding_percentile.toFixed(0)}%` : '—'}
          </div>
          <div className="mt-0.5 text-[10px] text-slate-400">观测日 {levSeries?.obs_date ?? '—'}（+5d 周三发）</div>
        </article>
      </div>

      {/* Explicit NFCILEVERAGE Sign Legend & Weekly Revision Disclosure */}
      <section
        aria-label="NFCILEVERAGE 符号图例"
        className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-dashed border-border bg-inset px-3 py-1.5 text-[11px] text-muted-foreground"
      >
        <div className="flex flex-wrap items-center gap-3">
          <span className="font-medium text-foreground">NFCILEVERAGE 符号契约：</span>
          <span className="text-neg">{legend.positive_meaning}</span>
          <span className="text-pos">{legend.negative_meaning}</span>
        </div>
        <span className="text-[10px] text-slate-400">{legend.methodology_caveat}</span>
      </section>

      {/* 4 Synced Plumbing Charts */}
      <SyncedPaneGroup panes={panes} range={range} layout="grid" />

      {/* Balance Sheet & Missing/Stale Footnote */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border pt-2 text-[11px] text-muted-foreground">
        <span>{data.balance_sheet_note}</span>
        {(missingInputs.length > 0 || staleInputs.length > 0) && (
          <span className="tabular-nums">
            {missingInputs.length > 0 && `缺失：${missingInputs.join('、')}`}
            {missingInputs.length > 0 && staleInputs.length > 0 && ' · '}
            {staleInputs.length > 0 && `滞后：${staleInputs.join('、')}`}
          </span>
        )}
      </div>
    </section>
  )
}
