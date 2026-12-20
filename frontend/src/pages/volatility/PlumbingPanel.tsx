import type { IRange, Time } from 'lightweight-charts'
import { useCallback, useMemo, useRef, useState } from 'react'
import type { PlumbingPanel as PlumbingPanelData, PlumbingSeries } from '@/api/queries'
import {
  type ChartReadyHandle,
  type ChartSeriesConfig,
  LightweightChartWrapper,
} from '@/components/charts/LightweightChartWrapper'
import { MethodologyPopover, StatusBadge } from '@/components/Primitives'
import { type ChartRange, filterPointsByRange } from '@/lib/chartRange'
import { cn } from '@/lib/utils'
import { FUNDING_STATE_STYLE, isNum } from '@/pages/market/marketFormat'

const PERIOD_END_LABELS: Record<string, string> = {
  year_end: '年末窗口',
  quarter_end: '季末窗口',
  month_end: '月末窗口',
  tax_date: '美税日窗口',
}

function fmtOpt(v: number | null | undefined, digits: number, suffix = '', signed = false): string {
  return isNum(v) ? `${signed && v > 0 ? '+' : ''}${v.toFixed(digits)}${suffix}` : '—'
}

function fmtPctMeta(s: PlumbingSeries | undefined): string {
  if (!s) return '扩展分位 —'
  if (s.percentile_status === 'not_applicable') return '常态多为 0 · 不计分位'
  if (s.expanding_percentile == null) return `扩展分位不足（${s.n_obs}期）`
  return `扩展分位 ${s.expanding_percentile.toFixed(0)}%${s.history_start_observed ? `（自 ${s.history_start_observed.slice(0, 4)}）` : ''}`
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
  const st = FUNDING_STATE_STYLE[summary.funding_state]
  const byKey = useMemo(() => new Map<string, PlumbingSeries>(data.series.map((s) => [s.key, s])), [data.series])

  const [hoveredTime, setHoveredTime] = useState<string | null>(null)
  const handlesRef = useRef<Map<string, ChartReadyHandle>>(new Map())
  const rangeUnsubsRef = useRef<Map<string, () => void>>(new Map())
  const syncingCrosshairRef = useRef(false)
  const syncingRangeRef = useRef(false)

  const handleChartReady = useCallback((paneId: string, handle: ChartReadyHandle | null) => {
    const prevUnsub = rangeUnsubsRef.current.get(paneId)
    if (prevUnsub) {
      prevUnsub()
      rangeUnsubsRef.current.delete(paneId)
    }
    if (!handle) {
      handlesRef.current.delete(paneId)
      return
    }
    handlesRef.current.set(paneId, handle)
    const ts = handle.chart.timeScale?.()
    if (ts && typeof ts.applyOptions === 'function') {
      try {
        ts.applyOptions({ rightOffset: 4 })
      } catch {
        // Safe under partial test mocks.
      }
    }
    if (ts && typeof ts.subscribeVisibleTimeRangeChange === 'function') {
      const onTimeRange = (nextRange: IRange<Time> | null) => {
        if (!nextRange || syncingRangeRef.current || handle.isUpdatingData?.()) return
        if (String(nextRange.from) > String(nextRange.to)) return
        syncingRangeRef.current = true
        try {
          for (const [otherId, other] of handlesRef.current.entries()) {
            if (otherId === paneId) continue
            const otherTs = other.chart.timeScale?.()
            if (!otherTs || typeof otherTs.setVisibleRange !== 'function') continue
            try {
              otherTs.setVisibleRange(nextRange)
            } catch {
              // Ignore non-overlapping ranges safely.
            }
          }
        } finally {
          syncingRangeRef.current = false
        }
      }
      ts.subscribeVisibleTimeRangeChange(onTimeRange)
      rangeUnsubsRef.current.set(paneId, () => {
        ts.unsubscribeVisibleTimeRangeChange?.(onTimeRange)
      })
    }
  }, [])

  const handleCrosshairFromPane = useCallback((sourcePaneId: string, time: string | null) => {
    if (syncingCrosshairRef.current) return
    syncingCrosshairRef.current = true
    try {
      setHoveredTime(time)
      for (const [otherId, other] of handlesRef.current.entries()) {
        if (otherId === sourcePaneId) continue
        if (!time || !other.leadSeries) {
          other.chart.clearCrosshairPosition?.()
          continue
        }
        const val = other.byTime.get(time)
        if (val != null) {
          other.chart.setCrosshairPosition?.(val, time as Time, other.leadSeries)
        } else {
          other.chart.clearCrosshairPosition?.()
        }
      }
    } finally {
      syncingCrosshairRef.current = false
    }
  }, [])

  // Only render the 2 plumbing-unique charts (BAA10Y & Fed H.4.1 live in MacroChartsTab without duplication).
  const panes = useMemo<
    readonly {
      id: string
      title: string
      emptyMessage: string
      series: ChartSeriesConfig[]
    }[]
  >(() => {
    const pts = (k: string) =>
      filterPointsByRange(
        (byKey.get(k)?.history ?? []).map((p) => ({ time: p.date, value: p.value })),
        range,
      )
    return [
      {
        id: 'plumbing-sofr-iorb',
        title: 'SOFR − IORB 利差与 5 日中位 (bp)',
        emptyMessage: '暂无 SOFR / IORB / IOER 历史序列',
        series: [
          { id: 'sofr-iorb', label: 'SOFR−IORB (bp)', kind: 'line', data: pts('SOFR_IORB_BP'), formatValue: (v) => `${v.toFixed(1)} bp` },
          {
            id: 'sofr-iorb-5d',
            label: '5日中位 (bp)',
            kind: 'line',
            data: filterPointsByRange(
              (data.sofr_iorb_5d_median_history ?? []).map((p) => ({ time: p.date, value: p.value })),
              range,
            ),
            formatValue: (v) => `${v.toFixed(1)} bp`,
          },
        ],
      },
      {
        id: 'plumbing-nfci-leverage',
        title: 'ANFCI & NFCILEVERAGE (Z 分数 · >0 紧绷 / <0 宽松)',
        emptyMessage: '暂无 ANFCI / NFCILEVERAGE 历史序列',
        series: [
          { id: 'anfci', label: 'ANFCI', kind: 'line', data: pts('ANFCI'), formatValue: (v) => v.toFixed(2) },
          { id: 'nfcileverage', label: 'NFCILEVERAGE', kind: 'line', data: pts('NFCILEVERAGE'), formatValue: (v) => v.toFixed(2) },
        ],
      },
    ]
  }, [byKey, data.sofr_iorb_5d_median_history, range])

  const spread = byKey.get('SOFR_IORB_BP')
  const srf = byKey.get('RPONTSYD')
  const rrp = byKey.get('RRPONTSYD')
  const res = byKey.get('WRESBAL')
  const baa = byKey.get('BAA10Y')
  const lev = byKey.get('NFCILEVERAGE')
  const periodEnd = summary.is_period_end_window
    ? (PERIOD_END_LABELS[summary.period_end_reason ?? ''] ?? '期末/税日窗口')
    : null
  const missing = summary.missing_inputs ?? []
  const stale = summary.stale_inputs ?? []
  const isStressed = summary.funding_state === 'stressed'

  const kpis = [
    {
      aria: 'SOFR − IORB 利差',
      label: 'SOFR − IORB (5d)',
      tag: summary.admin_rate_source ?? 'IORB',
      val: fmtOpt(summary.sofr_iorb_5d_median_bp, 1, ' bp', true),
      sub: `单日 ${fmtOpt(summary.sofr_iorb_bp, 1, ' bp', true)} · ${fmtPctMeta(spread)}`,
      date: `观测 ${spread?.obs_date ?? '—'} (T+1)`,
      stressed: isNum(summary.sofr_iorb_5d_median_bp) && summary.sofr_iorb_5d_median_bp > 5,
    },
    {
      aria: 'SRF 动用',
      label: 'SRF 动用',
      tag: 'RPONTSYD',
      val: summary.srf_takeup_bn == null ? '—' : `$${summary.srf_takeup_bn.toFixed(3)}B`,
      sub: `近 252 日动用 ${data.srf_takeup_days_252 ?? '—'} 天`,
      date: `观测 ${srf?.obs_date ?? '—'} (T+1)`,
      stressed: !summary.is_period_end_window && isNum(summary.srf_takeup_bn) && summary.srf_takeup_bn > 0.5,
    },
    {
      aria: 'ON RRP 缓冲',
      label: 'ON RRP 缓冲',
      tag: 'RRPONTSYD',
      val: summary.rrp_buffer_bn == null ? '—' : `$${summary.rrp_buffer_bn.toFixed(2)}B`,
      sub: `1M ${fmtOpt(rrp?.change_1m, 1, 'B', true)} · ${fmtPctMeta(rrp)}`,
      date: `观测 ${rrp?.obs_date ?? '—'} (T+1)`,
      stressed: false,
    },
    {
      aria: '银行准备金',
      label: '银行准备金 (周均)',
      tag: 'WRESBAL',
      val: summary.reserves_tn == null ? '—' : `$${summary.reserves_tn.toFixed(3)}T`,
      sub: `13周 ${fmtOpt(data.reserves_13w_change_tn, 3, 'T', true)} · 4周 ${fmtOpt(data.reserves_4w_change_tn, 3, 'T', true)}`,
      date: `观测 ${res?.obs_date ?? '—'} (H.4.1)`,
      stressed: false,
    },
    {
      aria: 'BAA10Y 投资级利差',
      label: 'BAA10Y 信用利差',
      tag: '可回测',
      val: fmtOpt(summary.baa10y_pct, 2, '%'),
      sub: `1M ${fmtOpt(baa?.change_1m, 2, 'pp', true)} · ${fmtPctMeta(baa)}`,
      date: `观测 ${baa?.obs_date ?? '—'} (T+1)`,
      stressed: false,
    },
  ]

  return (
    <section
      id={embeddedInDisclosure ? undefined : 'plumbing'}
      aria-label="流动性与融资环境"
      className={cn(
        'flex flex-col gap-3',
        !embeddedInDisclosure && 'tb-plate p-4',
        !embeddedInDisclosure && isStressed && 'tb-glow-stress',
      )}
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border pb-2.5 text-xs">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="text-table font-semibold text-primary">流动性与融资环境</h3>
          <StatusBadge tone={st.tone}>
            <span className={cn('h-1.5 w-1.5 rounded-full', st.dot)} aria-hidden="true" />
            <span>{st.label}</span>
          </StatusBadge>
          {periodEnd && <StatusBadge tone="warn">{periodEnd}（排除单日 SRF 毛刺）</StatusBadge>}
          <span className="text-secondary">仅作宏观流动性环境观测，非择时或交易信号</span>
        </div>
        <div className="flex items-center gap-2 text-muted tabular-nums">
          <span className="font-mono">截至 {data.as_of ?? '—'}</span>
          <MethodologyPopover
            label="口径"
            title="流动性管道分档与因果滞后口径"
            items={[
              {
                label: '机械分档标准',
                detail:
                  '资金充裕（5日中位 ≤ 0bp 且非期末 SRF = 0）；边际收紧（0 < 5日中位 ≤ 5bp 或 ON RRP < $50B 且准备金 13 周下行）；融资承压（5日中位 > 5bp 或非期末 SRF > $0.5B）；缺数或滞后显示数据不足。',
              },
              {
                label: '非预测性边界',
                detail: `${data.predictive_validity ? `${data.predictive_validity} · ` : ''}管道水位仅作客观描述性观测（规则 ${data.methodology_version}），严禁加减构造合成净流动性指数。`,
              },
            ]}
          />
        </div>
      </div>

      <div className="grid gap-2.5 sm:grid-cols-2 lg:grid-cols-3">
        {kpis.map((item) => (
          <article
            key={item.aria}
            aria-label={item.aria}
            className={cn(
              'tb-plate-hairline flex flex-col gap-1 p-3 text-xs tabular-nums',
              item.stressed && 'tb-glow-stress',
            )}
          >
            <div className="flex items-center justify-between gap-2 text-secondary">
              <span>{item.label}</span>
              <span className="font-mono text-muted">{item.tag}</span>
            </div>
            <div className="font-mono text-lg font-semibold text-primary">{item.val}</div>
            <div className="text-secondary">{item.sub}</div>
            <div className="text-muted">{item.date}</div>
          </article>
        ))}
        <article aria-label="ANFCI 与 NFCILEVERAGE" className="tb-plate-hairline flex flex-col gap-1 p-3 text-xs tabular-nums">
          <div className="flex items-center justify-between gap-2 text-secondary">
            <span>ANFCI / 杠杆</span>
            <span className="text-muted">周度重估</span>
          </div>
          <div className="flex items-baseline gap-2 font-mono text-lg font-semibold">
            <span className="text-primary" title="ANFCI">{fmtOpt(summary.anfci, 2, '', true)}</span>
            <span className="text-muted">/</span>
            <span
              className={
                legend.sign_state === 'tight_stress'
                  ? 'text-neg'
                  : legend.sign_state === 'loose_expansion'
                    ? 'text-pos'
                    : 'text-primary'
              }
              title="NFCILEVERAGE"
            >
              {fmtOpt(summary.nfci_leverage, 2, '', true)}
            </span>
          </div>
          <div className="text-secondary">杠杆 {fmtPctMeta(lev)}</div>
          <div className="text-muted">观测 {lev?.obs_date ?? '—'} (+5d 周三发)</div>
        </article>
      </div>

      <section aria-label="NFCILEVERAGE 符号图例" className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-dashed border-border bg-canvas px-3 py-2 text-xs text-secondary">
        <div className="flex flex-wrap items-center gap-3">
          <span className="font-medium text-primary">NFCILEVERAGE 符号说明：</span>
          <span className="text-neg">{legend.positive_meaning}</span>
          <span className="text-pos">{legend.negative_meaning}</span>
        </div>
        <span className="text-muted">{legend.methodology_caveat}</span>
      </section>

      <div className="grid gap-3 lg:grid-cols-2">
        {panes.map((pane) => (
          <figure key={pane.id} className="flex min-w-0 flex-col gap-1 px-0.5">
            <LightweightChartWrapper
              series={pane.series}
              height={224}
              scaleMargins={{ top: 0.16, bottom: 0.14 }}
              rightPriceScaleMinWidth={64}
              showTimeAxis
              paneTitle={pane.title}
              externalCrosshairTime={hoveredTime}
              onCrosshairTimeChange={(t) => handleCrosshairFromPane(pane.id, t)}
              onChartReady={(h) => handleChartReady(pane.id, h)}
              emptyMessage={pane.emptyMessage}
              testId={`synced-pane-${pane.id}`}
            />
          </figure>
        ))}
      </div>

      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border pt-2 text-xs text-muted">
        <span>{data.balance_sheet_note}</span>
        {(missing.length > 0 || stale.length > 0) && (
          <span className="tabular-nums">
            {missing.length > 0 && `缺失：${missing.join('、')}`}
            {missing.length > 0 && stale.length > 0 && ' · '}
            {stale.length > 0 && `滞后：${stale.join('、')}`}
          </span>
        )}
      </div>
    </section>
  )
}
