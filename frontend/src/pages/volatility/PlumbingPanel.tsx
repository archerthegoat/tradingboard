import type { IRange, Time } from 'lightweight-charts'
import { useCallback, useMemo, useRef, useState } from 'react'
import type { PlumbingPanel as PlumbingPanelData, PlumbingSeries } from '@/api/queries'
import {
  type ChartReadyHandle,
  type ChartSeriesConfig,
  LightweightChartWrapper,
} from '@/components/charts/LightweightChartWrapper'
import { ModuleCard } from '@/components/ModuleCard'
import { MethodologyPopover, Segmented, StatusBadge } from '@/components/Primitives'
import { CHART_RANGE_OPTIONS, type ChartRange, filterPointsByRange } from '@/lib/chartRange'
import { cn } from '@/lib/utils'
import { FUNDING_STATE_STYLE, isNum } from '@/pages/market/marketFormat'

const PERIOD_END_LABELS: Record<string, string> = {
  year_end: '年末窗口',
  quarter_end: '季末窗口',
  month_end: '月末窗口',
  tax_date: '美税日窗口',
}

const FRED_LABEL_ZH: Record<string, string> = {
  SOFR_IORB_BP: '隔夜融资利差 (SOFR − 准备金利率)',
  SOFR: '有担保隔夜融资利率 (SOFR)',
  IORB: '准备金余额利率 (IORB)',
  IOER: '超额准备金利率 (IOER)',
  ANFCI: '调整后金融状况指数',
  NFCI: '芝加哥联储金融状况指数',
  NFCILEVERAGE: '芝加哥联储杠杆分项',
  WALCL: '联储总资产',
  WDTGAL: '财政部一般账户 (TGA)',
  WRESBAL: '银行准备金余额',
  WTREGEN: '财政部一般账户周均',
  RRPONTSYD: '隔夜逆回购余额 (ON RRP)',
  RPONTSYD: '常备回购便利动用 (SRF)',
  SRF: '常备回购便利借用 (SRF)',
  DGS10: '10年期美债收益率',
  DFF: '有效联邦基金利率',
  EFFR: '有效联邦基金利率',
  BAA10Y: '穆迪 BAA 投资级信用利差',
}

const RAW_FRED_ID_RE = /\b(NFCILEVERAGE|WALCL|WDTGAL|WRESBAL|RPONTSYD|RRPONTSYD|ANFCI|WTREGEN)\b/g

function translateSeriesName(raw: string): string {
  const key = raw.trim().toUpperCase()
  return FRED_LABEL_ZH[key] ?? raw
}

function scrubRawFredIds(text: string): string {
  return text
    .replace(/（(?:WALCL|WDTGAL|WRESBAL|WTREGEN|RPONTSYD|RRPONTSYD|ANFCI|NFCILEVERAGE)[，,\s]+([^）]+)）/g, '（$1）')
    .replace(/\((?:WALCL|WDTGAL|WRESBAL|WTREGEN|RPONTSYD|RRPONTSYD|ANFCI|NFCILEVERAGE)[，,\s]+([^)]+)\)/g, '($1)')
    .replace(/[（(](?:WALCL|WDTGAL|WRESBAL|WTREGEN|RPONTSYD|RRPONTSYD|ANFCI|NFCILEVERAGE)[）)]/g, '')
    .replace(RAW_FRED_ID_RE, (id) => FRED_LABEL_ZH[id] ?? id)
    .replace(/无\s*vintage\s*历史回测/gi, '未留存历史修正快照的回测')
    .replace(/\bvintage\b/gi, '历史修正版本')
    .replace(/（\s+/g, '（')
    .replace(/\s+）/g, '）')
}

export function PlumbingPanel({
  data,
  range,
  onRangeChange,
  embeddedInDisclosure = false,
}: {
  data: PlumbingPanelData
  range: ChartRange
  onRangeChange?: (next: ChartRange) => void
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
        title: '隔夜融资利差（SOFR − 准备金利率，bp）',
        emptyMessage: '暂无隔夜融资利差历史序列',
        series: [
          { id: 'sofr-iorb', label: '当日利差 (bp)', kind: 'line', data: pts('SOFR_IORB_BP'), formatValue: (v) => `${v.toFixed(1)} bp` },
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
        title: '金融状况与杠杆分项（Z 分数 · >0 紧绷 / <0 宽松）',
        emptyMessage: '暂无金融状况与杠杆分项历史序列',
        series: [
          { id: 'anfci', label: '调整后金融状况指数', kind: 'line', data: pts('ANFCI'), formatValue: (v) => v.toFixed(2) },
          { id: 'nfcileverage', label: '芝加哥联储杠杆分项', kind: 'line', data: pts('NFCILEVERAGE'), formatValue: (v) => v.toFixed(2) },
        ],
      },
    ]
  }, [byKey, data.sofr_iorb_5d_median_history, range])

  const periodEnd = summary.is_period_end_window
    ? (PERIOD_END_LABELS[summary.period_end_reason ?? ''] ?? '期末/税日窗口')
    : null
  const missing = (summary.missing_inputs ?? []).map(translateSeriesName)
  const stale = (summary.stale_inputs ?? []).map(translateSeriesName)
  const tgaLatest = useMemo(() => {
    const hist = byKey.get('WDTGAL')?.history ?? []
    const last = hist.length > 0 ? hist[hist.length - 1]?.value : null
    return isNum(last) ? last : null
  }, [byKey])

  const kpis: readonly { label: string; value: string; note?: string }[] = [
    {
      label: 'SOFR − 准备金利率 (5日)',
      value: isNum(summary.sofr_iorb_5d_median_bp)
        ? `${summary.sofr_iorb_5d_median_bp > 0 ? '+' : ''}${summary.sofr_iorb_5d_median_bp.toFixed(1)} bp`
        : '—',
    },
    {
      label: '常备回购便利 (SRF)',
      value: isNum(summary.srf_takeup_bn) ? `$${summary.srf_takeup_bn.toFixed(1)}B` : '—',
      note: periodEnd ? '期末排除毛刺' : undefined,
    },
    {
      label: '隔夜逆回购 (ON RRP)',
      value: isNum(summary.rrp_buffer_bn) ? `$${summary.rrp_buffer_bn.toFixed(1)}B` : '—',
    },
    {
      label: '银行准备金余额',
      value: isNum(summary.reserves_tn) ? `$${summary.reserves_tn.toFixed(2)}T` : '—',
    },
    {
      label: '财政部一般账户 (TGA)',
      value: tgaLatest != null ? `$${tgaLatest.toFixed(2)}T` : '—',
    },
    {
      label: '金融状况 / 杠杆分项',
      value: `${isNum(summary.anfci) ? summary.anfci.toFixed(2) : '—'} / ${isNum(summary.nfci_leverage) ? summary.nfci_leverage.toFixed(2) : '—'}`,
    },
  ]

  const content = (
    <div className="flex flex-col gap-3.5">
      <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-3 lg:grid-cols-6 text-xs tabular-nums">
        {kpis.map((item) => (
          <div key={item.label} className="tb-porcelain flex flex-col gap-1 px-3 py-2.5">
            <span className="truncate text-muted" title={item.label}>{item.label}</span>
            <span className="font-mono text-sm font-semibold text-primary">{item.value}</span>
            {item.note && <span className="text-warn">{item.note}</span>}
          </div>
        ))}
      </div>

      <section aria-label="金融状况杠杆符号图例" className="flex flex-wrap items-center justify-between gap-2 border-b border-border pb-2 text-xs text-secondary">
        <div className="flex flex-wrap items-center gap-3">
          <span className="font-medium text-primary">杠杆分项符号说明：</span>
          <span className="text-neg">{scrubRawFredIds(legend.positive_meaning)}</span>
          <span className="text-pos">{scrubRawFredIds(legend.negative_meaning)}</span>
        </div>
        <span className="text-muted">{scrubRawFredIds(legend.methodology_caveat)}</span>
      </section>

      <div className="grid gap-3 lg:grid-cols-2">
        {panes.map((pane) => (
          <figure key={pane.id} className="tb-porcelain flex min-w-0 flex-col gap-1 p-2.5">
            <LightweightChartWrapper
              frameless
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
        <span>{scrubRawFredIds(data.balance_sheet_note)}</span>
        {(missing.length > 0 || stale.length > 0) && (
          <span className="tabular-nums">
            {missing.length > 0 && `缺失：${missing.join('、')}`}
            {missing.length > 0 && stale.length > 0 && ' · '}
            {stale.length > 0 && `滞后：${stale.join('、')}`}
          </span>
        )}
      </div>
    </div>
  )

  if (embeddedInDisclosure) {
    return (
      <section aria-label="流动性与融资环境" className="flex flex-col gap-3">
        {content}
      </section>
    )
  }

  return (
    <div id="plumbing" className="scroll-mt-16">
      <ModuleCard
        moduleId="market:liquidity-plumbing"
        kind="liquidity_plumbing"
        title="流动性与融资环境"
        subtitle={`截至 ${data.as_of ?? '—'} · 仅作宏观流动性环境观测，非择时信号`}
        asOf={data.as_of ?? null}
        route="/market?tab=liquidity"
        testId="liquidity-plumbing-card"
        getContext={() => ({
          funding_state: st.label,
          sofr_iorb_5d_bp: isNum(summary.sofr_iorb_5d_median_bp) ? Number(summary.sofr_iorb_5d_median_bp.toFixed(1)) : null,
          srf_bn: isNum(summary.srf_takeup_bn) ? Number(summary.srf_takeup_bn.toFixed(1)) : null,
          rrp_bn: isNum(summary.rrp_buffer_bn) ? Number(summary.rrp_buffer_bn.toFixed(1)) : null,
          reserves_tn: isNum(summary.reserves_tn) ? Number(summary.reserves_tn.toFixed(2)) : null,
          anfci: isNum(summary.anfci) ? Number(summary.anfci.toFixed(2)) : null,
          nfci_leverage: isNum(summary.nfci_leverage) ? Number(summary.nfci_leverage.toFixed(2)) : null,
        })}
        actions={
          <div className="flex max-w-full flex-wrap items-center gap-2">
            {onRangeChange && (
              <Segmented
                ariaLabel="流动性图表区间"
                value={range}
                options={CHART_RANGE_OPTIONS}
                onChange={onRangeChange}
                size="xs"
                className="shrink-0"
              />
            )}
            <StatusBadge tone={st.tone}>
              <span className={cn('h-1.5 w-1.5 rounded-full', st.dot)} aria-hidden="true" />
              <span>{st.label}</span>
            </StatusBadge>
            {periodEnd && <StatusBadge tone="warn">{periodEnd}</StatusBadge>}
            <MethodologyPopover
              label="口径"
              title="流动性管道分档与因果滞后口径"
              items={[
                {
                  label: '机械分档标准',
                  detail: '资金充裕（5日中位 ≤ 0bp 且非期末常备回购 = 0）；边际收紧（0 < 5日中位 ≤ 5bp 或逆回购 < $50B 且准备金 13 周下行）；融资承压（5日中位 > 5bp 或非期末常备回购 > $0.5B）。',
                },
                {
                  label: '非预测性边界',
                  detail: `管道水位仅作客观描述性观测（规则 ${data.methodology_version}），严禁加减构造合成净流动性指数。`,
                },
              ]}
            />
          </div>
        }
      >
        {content}
      </ModuleCard>
    </div>
  )
}
