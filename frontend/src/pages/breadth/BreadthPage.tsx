import { useQuery } from '@tanstack/react-query'
import { useMemo } from 'react'
import { type BreadthScreen, breadthQuery, type StructureRatio } from '@/api/queries'
import { AmbientSparklineSvg } from '@/components/charts/AmbientSparklineSvg'
import { CHART_COLORS } from '@/components/charts/chartTheme'
import { type SyncedGroupPane, SyncedPaneGroup } from '@/components/charts/SyncedPaneGroup'
import {
  DataTable,
  type DataTableColumn,
  MethodologyPopover,
  PageSkeleton,
  Section,
  Segmented,
  StatusBadge,
} from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { CHART_RANGE_OPTIONS, CHART_RANGE_STORAGE_KEY, type ChartRange } from '@/lib/chartRange'
import { changeColor, percent, price } from '@/lib/format'
import { useLocalStorageState } from '@/lib/urlState'
import { cn } from '@/lib/utils'
import { fmtPct } from '@/pages/market/marketFormat'

type UnifiedRatioRow = StructureRatio & { categoryLabel: string }

const RATIO_COLS: readonly DataTableColumn<UnifiedRatioRow>[] = [
  {
    id: 'label',
    header: '结构比值',
    render: (r) => (
      <div className="flex items-center gap-2">
        <StatusBadge tone="neutral">{r.categoryLabel}</StatusBadge>
        <span className="text-primary">{r.label}</span>
      </div>
    ),
  },
  {
    id: 'spark',
    header: '近期走势',
    align: 'right',
    render: (r) =>
      r.sparkline && r.sparkline.length >= 2 ? (
        <div className="inline-flex justify-end" data-testid={`ratio-sparkline-${r.key}`}>
          <AmbientSparklineSvg
            values={r.sparkline}
            color={r.above_ma50 === false ? CHART_COLORS.neg : r.above_ma50 === true ? CHART_COLORS.pos : CHART_COLORS.info}
            width={96}
            height={26}
            showEndDot
            interactive={false}
            ariaLabel={`${r.label} 近期走势`}
          />
        </div>
      ) : (
        <span className="text-muted">—</span>
      ),
  },
  {
    id: 'value',
    header: '读数',
    numeric: true,
    render: (r) => (
      <span className="font-medium text-primary">
        {r.value == null ? '—' : r.value.toFixed(Math.abs(r.value) < 10 ? 4 : 2)}
      </span>
    ),
  },
  { id: 'w1', header: '1周', numeric: true, render: (r) => <span className={changeColor(r.change_1w)}>{percent(r.change_1w)}</span> },
  {
    id: 'ma50',
    header: '50日线',
    align: 'right',
    render: (r) =>
      r.above_ma50 != null ? (
        <StatusBadge tone={r.above_ma50 ? 'pos' : 'neg'}>{r.above_ma50 ? '在 50 日线上' : '在 50 日线下'}</StatusBadge>
      ) : (
        <span className="text-muted">—</span>
      ),
  },
  {
    id: 'pct1y',
    header: '1Y 分位',
    numeric: true,
    render: (r) => <span className="text-secondary">{r.pct_1y == null ? '—' : `${r.pct_1y.toFixed(0)}%`}</span>,
  },
]

export function BreadthPage({ embedded = false }: { embedded?: boolean } = {}) {
  const query = useQuery(breadthQuery)
  const { openQuickFact } = useQuickFact()
  const [rawRange, setRange] = useLocalStorageState<ChartRange>(CHART_RANGE_STORAGE_KEY, '6M')
  const range: ChartRange = rawRange === '3M' || rawRange === '6M' || rawRange === '1Y' ? rawRange : '1Y'
  const data = query.data

  const panes = useMemo<SyncedGroupPane[]>(() => {
    if (!data) return []
    const gated = data.history.filter((p) => p.gate_passed)
    const mapSeries = (get: (p: (typeof gated)[number]) => number | null | undefined) =>
      gated.some((p) => get(p) != null)
        ? gated.map((p) => (get(p) != null ? { time: p.date, value: get(p)! } : { time: p.date }))
        : []
    const net52 = gated.some((p) => p.net_new_high_52w != null)
      ? gated.map((p) =>
          p.net_new_high_52w != null
            ? {
                time: p.date,
                value: p.net_new_high_52w,
                color: p.net_new_high_52w >= 0 ? 'rgba(52, 211, 153, 0.78)' : 'rgba(251, 113, 133, 0.78)',
              }
            : { time: p.date },
        )
      : []

    return [
      {
        id: 'breadth-ma',
        title: `SP500 均线站上占比（近 ${range}）`,
        subtitle: '仅绘制覆盖率 ≥95% 门禁通过的交易日（%）· 20% / 80% 参考线',
        height: 260,
        emptyMessage: '门禁通过历史点不足，暂不绘图',
        testId: 'breadth-ma-chart',
        priceLines: [
          { price: 80, color: CHART_COLORS.neg, title: '80%', lineStyle: 'dashed' },
          { price: 20, color: CHART_COLORS.pos, title: '20%', lineStyle: 'dashed' },
        ],
        series: [
          {
            id: 'ema20',
            label: '20EMA',
            kind: 'area',
            glow: true,
            color: CHART_COLORS.info,
            topColor: 'rgba(56, 189, 248, 0.18)',
            bottomColor: 'rgba(56, 189, 248, 0.01)',
            lineWidth: 2,
            data: mapSeries((p) => p.above_ema20_pct),
            formatValue: (v) => `${v.toFixed(1)}%`,
          },
          {
            id: 'ma50',
            label: '50MA',
            kind: 'line',
            color: CHART_COLORS.pos,
            lineWidth: 2,
            data: mapSeries((p) => p.above_ma50_pct),
            formatValue: (v) => `${v.toFixed(1)}%`,
          },
          {
            id: 'ma200',
            label: '200MA',
            kind: 'line',
            color: CHART_COLORS.warn,
            lineWidth: 2,
            data: mapSeries((p) => p.above_ma200_pct),
            formatValue: (v) => `${v.toFixed(1)}%`,
          },
        ],
      },
      {
        id: 'breadth-net52',
        title: `SP500 52 周净新高（近 ${range}）`,
        subtitle: '翡翠绿为净新高，玫瑰红为净新低（点时截断，零前瞻）',
        height: 160,
        emptyMessage: '门禁通过历史点不足，暂不绘图',
        testId: 'breadth-net52-chart',
        priceLines: [{ price: 0, color: CHART_COLORS.axisText, title: '0', lineStyle: 'dashed' }],
        series: [
          {
            id: 'net52',
            label: '新高 − 新低',
            kind: 'histogram',
            color: CHART_COLORS.pos,
            data: net52,
            formatValue: (v) => `${v > 0 ? '+' : ''}${Math.round(v)}`,
          },
        ],
      },
    ]
  }, [data, range])

  const unifiedRatios = useMemo<UnifiedRatioRow[]>(
    () =>
      data
        ? [
            ...data.divergence_ratios.map((r) => ({ ...r, categoryLabel: '背离' })),
            ...data.offense_defense.map((r) => ({ ...r, categoryLabel: '攻防' })),
          ]
        : [],
    [data],
  )

  if (query.isPending) return <PageSkeleton />
  if (query.isError) {
    return (
      <section aria-label="广度读取异常" className="rounded-lg border border-dashed border-border bg-surface p-4 text-table text-neg">
        {query.error.message}
      </section>
    )
  }
  if (!data) return null

  const cov = data.internal.coverage
  const Heading = embedded ? 'h2' : 'h1'

  const content = (
    <div className={cn('flex flex-col gap-4', !embedded && 'mx-auto max-w-[1440px] p-4')}>
      <section aria-label="广度顶部" className="tb-glass flex flex-wrap items-center justify-between gap-2 rounded-xl px-4 py-2.5 text-xs">
        <div className="flex flex-wrap items-center gap-2.5">
          <Heading className="text-heading font-semibold tracking-tight text-primary">市场广度与结构</Heading>
          <StatusBadge tone={cov.gate_passed ? 'pos' : 'neg'}>
            {cov.gate_passed ? '门禁通过' : '门禁阻断'} · {cov.aligned}/{cov.total}（{cov.coverage_pct.toFixed(1)}%）
            {cov.gate_passed && data.internal.as_of && data.internal.as_of !== data.as_of ? ` · 内部截至 ${data.internal.as_of}` : ''}
          </StatusBadge>
          <span role="region" aria-label="幸存者偏差提示" title={data.survivor_bias_warning} className="text-secondary">
            静态成分·存在幸存者偏差
          </span>
          <MethodologyPopover
            label="口径"
            title="市场广度与覆盖率口径"
            align="start"
            items={[
              {
                label: '覆盖率硬门禁',
                detail: `规则 ${data.breadth_version} · 截至 ${data.as_of ?? '—'} · SP500 成分覆盖率强制 ≥${cov.gate_pct.toFixed(0)}% 门禁，覆盖不足时阻断内部广度出数。`,
              },
              {
                label: '幸存者偏差披露',
                detail: data.survivor_bias_warning,
              },
            ]}
          />
        </div>
        <div className="flex items-center gap-2">
          <span className="text-secondary">区间</span>
          <Segmented ariaLabel="广度图表区间" value={range} options={CHART_RANGE_OPTIONS} onChange={setRange} size="xs" />
        </div>
      </section>

      {!cov.gate_passed && (
        <section aria-label="覆盖率门禁阻断" className="rounded-lg border border-rose-500/30 bg-rose-500/12 px-4 py-2.5 text-table text-neg">
          <span className="font-semibold">SP500 内部广度已阻断出数：</span>
          <span>{cov.gate_reason ?? `成分覆盖率低于 ${cov.gate_pct.toFixed(0)}% 门禁`}</span>
        </section>
      )}

      <div className="grid items-start gap-4 lg:grid-cols-12">
        <section aria-label="内部广度走势" className="tb-glass rounded-xl p-3.5 lg:col-span-7">
          <SyncedPaneGroup panes={panes} range={range} />
        </section>

        <div className="flex flex-col gap-4 lg:col-span-5">
          <InternalBreadthPanel data={data} />
          {data.indices.length > 0 && (
            <Section ariaLabel="核心指数快照" title="核心基准指数" subtitle="点击代码速览" glass>
              <div className="grid grid-cols-2 gap-2.5">
                {data.indices.map((idx) => (
                  <article key={idx.symbol} aria-label={idx.symbol} className="flex flex-col gap-1 rounded-md border border-border bg-canvas/85 p-3 text-xs tabular-nums">
                    <div className="flex items-center justify-between gap-2">
                      <button
                        type="button"
                        onClick={() => openQuickFact(idx.symbol)}
                        title={`打开 ${idx.symbol} 标的速览`}
                        className="font-mono text-table font-semibold text-primary hover:text-info hover:underline"
                      >
                        {idx.symbol}
                      </button>
                      <span className={cn('font-mono font-medium', changeColor(idx.change_1d))}>{percent(idx.change_1d)}</span>
                    </div>
                    <div className="flex items-baseline justify-between text-secondary">
                      <span className="font-mono font-medium text-primary">{price(idx.close)}</span>
                      <span className="font-mono">200D {percent(idx.vs_ma200)}</span>
                    </div>
                  </article>
                ))}
              </div>
            </Section>
          )}
        </div>
      </div>

      <Section ariaLabel="市场结构比值" title="结构背离与攻防比值" subtitle="含近期走势曲线、比值读数与 50 日均线相对位置" glass>
        <DataTable columns={RATIO_COLS} rows={unifiedRatios} getRowKey={(r) => r.key} ariaLabel="市场结构比值表" />
      </Section>
    </div>
  )

  return embedded ? content : <main className="tb-warroom-bg min-h-0 flex-1 overflow-y-auto bg-canvas">{content}</main>
}

function InternalBreadthPanel({ data }: { data: BreadthScreen }) {
  const it = data.internal
  const gated = it.coverage.gate_passed
  const pctRows = [
    { key: 'ema20', label: '站上 20 日均线（EMA20）', short: 'EMA20 占比', value: gated ? it.above_ema20_pct : null, eligible: it.eligible_ema20 },
    { key: 'ma50', label: '站上 50 日均线（MA50）', short: 'MA50 占比', value: gated ? it.above_ma50_pct : null, eligible: it.eligible_ma50 },
    { key: 'ma200', label: '站上 200 日均线（MA200）', short: 'MA200 占比', value: gated ? it.above_ma200_pct : null, eligible: it.eligible_ma200 },
  ]
  const net = gated ? it.net_new_high_52w : null

  return (
    <Section
      ariaLabel="SP500 内部广度"
      title="SP500 内部广度"
      subtitle={it.as_of && it.as_of !== data.as_of ? `截至 ${it.as_of}（等待最新成分日线）` : undefined}
      glass
    >
      <div className="divide-y divide-border">
        {pctRows.map((row) => (
          <article key={row.key} aria-label={row.label} className="grid grid-cols-[minmax(0,1fr)_96px_60px_76px] items-center gap-2.5 py-2.5 first:pt-0 text-table tabular-nums">
            <span className="font-medium text-primary">{row.short}</span>
            <div className="h-2 w-full overflow-hidden rounded-full bg-canvas">
              <div
                className={cn('h-full rounded-full', row.value == null ? 'bg-slate-600' : row.value >= 50 ? 'bg-emerald-400' : 'bg-amber-400')}
                style={{ width: `${row.value == null ? 0 : Math.min(100, Math.max(0, row.value))}%` }}
              />
            </div>
            <span className="text-right font-mono font-semibold text-primary">{fmtPct(row.value)}</span>
            <span className="text-right font-mono text-xs text-muted">
              {row.eligible}/{it.coverage.total}
            </span>
          </article>
        ))}
        <article aria-label="52 周净新高" className="flex items-center justify-between gap-2 pt-2.5 text-table tabular-nums">
          <span className="font-medium text-primary">52 周新高 − 新低</span>
          <div className="flex items-center gap-3">
            <span className="text-xs text-secondary">
              新高 <span className="font-mono font-medium text-pos">{gated ? (it.new_high_52w ?? '—') : '—'}</span> · 新低{' '}
              <span className="font-mono font-medium text-neg">{gated ? (it.new_low_52w ?? '—') : '—'}</span>
            </span>
            <span className={cn('min-w-[44px] text-right font-mono font-semibold', changeColor(net))}>
              {net == null ? '—' : `${net > 0 ? '+' : ''}${net}`}
            </span>
          </div>
        </article>
      </div>
    </Section>
  )
}
