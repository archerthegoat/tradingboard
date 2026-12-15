import { useQuery } from '@tanstack/react-query'
import { useMemo } from 'react'
import {
  type BreadthScreen,
  breadthQuery,
  type IndexSnapshot,
  type StructureRatio,
} from '@/api/queries'
import { type SyncedGroupPane, SyncedPaneGroup } from '@/components/charts/SyncedPaneGroup'
import { CHART_COLORS } from '@/components/charts/chartTheme'
import { MethodNote, PageSkeleton, Segmented } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { Sparkline } from '@/components/Sparkline'
import { CHART_RANGE_OPTIONS, CHART_RANGE_STORAGE_KEY, type ChartRange } from '@/lib/chartRange'
import { changeColor, percent, price } from '@/lib/format'
import { useLocalStorageState } from '@/lib/urlState'
import { cn } from '@/lib/utils'

function pctValue(value: number | null | undefined): string {
  return value == null ? '—' : `${value.toFixed(1)}%`
}

function signedInt(value: number | null | undefined): string {
  if (value == null) return '—'
  return `${value > 0 ? '+' : ''}${value}`
}

function ratioReading(value: number | null | undefined): string {
  if (value == null) return '—'
  return value.toFixed(Math.abs(value) < 10 ? 4 : 2)
}

const RANGE_TITLE_LABEL: Record<ChartRange, string> = {
  '3M': '近 3M',
  '6M': '近 6M',
  '1Y': '近 1Y',
  '3Y': '近 3Y',
  '5Y': '近 5Y',
  '10Y': '近 10Y',
  MAX: '全部区间',
}

export function BreadthPage({ embedded = false }: { embedded?: boolean } = {}) {
  const query = useQuery(breadthQuery)
  const [rawRange, setRange] = useLocalStorageState<ChartRange>(CHART_RANGE_STORAGE_KEY, '6M')
  const range: ChartRange = rawRange === '3M' || rawRange === '6M' || rawRange === '1Y' ? rawRange : '1Y'

  const data = query.data
  const panes = useMemo<SyncedGroupPane[]>(() => {
    if (!data) return []
    const gated = data.history.filter((p) => p.gate_passed)
    const rangeLabel = RANGE_TITLE_LABEL[range] ?? '近 1Y'
    // Emit shared-calendar LWC whitespace points `{ time }` for nulls so both panes align date-for-date.
    const ema20 = gated.some((p) => p.above_ema20_pct != null)
      ? gated.map((p) =>
          p.above_ema20_pct != null ? { time: p.date, value: p.above_ema20_pct } : { time: p.date },
        )
      : []
    const ma50 = gated.some((p) => p.above_ma50_pct != null)
      ? gated.map((p) =>
          p.above_ma50_pct != null ? { time: p.date, value: p.above_ma50_pct } : { time: p.date },
        )
      : []
    const ma200 = gated.some((p) => p.above_ma200_pct != null)
      ? gated.map((p) =>
          p.above_ma200_pct != null ? { time: p.date, value: p.above_ma200_pct } : { time: p.date },
        )
      : []
    const net52 = gated.some((p) => p.net_new_high_52w != null)
      ? gated.map((p) => {
          if (p.net_new_high_52w == null) return { time: p.date }
          const val = p.net_new_high_52w
          return {
            time: p.date,
            value: val,
            color: val >= 0 ? 'rgba(52, 211, 153, 0.78)' : 'rgba(251, 113, 133, 0.78)',
          }
        })
      : []

    return [
      {
        id: 'breadth-ma',
        title: `SP500 均线站上占比（${rangeLabel}）`,
        subtitle: '仅绘制覆盖率 ≥95% 门禁通过的交易日（%）· 20% / 80% 极端参考线 · 同步十字光标与缩放',
        height: 224,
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
            color: CHART_COLORS.info,
            topColor: 'rgba(56, 189, 248, 0.16)',
            bottomColor: 'rgba(56, 189, 248, 0.01)',
            lineWidth: 2,
            data: ema20,
            formatValue: (v) => `${v.toFixed(1)}%`,
          },
          {
            id: 'ma50',
            label: '50MA',
            kind: 'line',
            color: CHART_COLORS.pos,
            lineWidth: 2,
            data: ma50,
            formatValue: (v) => `${v.toFixed(1)}%`,
          },
          {
            id: 'ma200',
            label: '200MA',
            kind: 'line',
            color: CHART_COLORS.warn,
            lineWidth: 2,
            data: ma200,
            formatValue: (v) => `${v.toFixed(1)}%`,
          },
        ],
      },
      {
        id: 'breadth-net52',
        title: `SP500 52 周净新高（${rangeLabel}）`,
        subtitle: '翡翠绿为净新高，玫瑰红为净新低（点时截断，零前瞻）',
        height: 154,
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

  if (query.isPending) return <PageSkeleton />
  if (query.isError) {
    return (
      <section
        aria-label="广度读取异常"
        className="rounded-lg border border-dashed border-border bg-surface p-4 text-xs text-rose-300"
      >
        {query.error.message}
      </section>
    )
  }
  if (!data) return null

  const cov = data.internal.coverage

  const content = (
    <div className={cn('flex flex-col gap-3', !embedded && 'mx-auto max-w-[1440px] p-3')}>
      <Header data={data} range={range} onRange={setRange} embedded={embedded} />

      {!cov.gate_passed && (
        <section
          aria-label="覆盖率门禁阻断"
          className="rounded-lg border border-rose-500/28 bg-rose-500/12 px-3 py-2 text-xs text-rose-300"
        >
          <span className="font-medium">SP500 内部广度已阻断出数：</span>
          <span>{cov.gate_reason ?? `成分覆盖率低于 ${cov.gate_pct.toFixed(0)}% 门禁`}</span>
        </section>
      )}

      <div className="grid items-start gap-3 lg:grid-cols-12">
        <section aria-label="内部广度走势" className="rounded-lg border border-border bg-surface p-2.5 lg:col-span-7">
          <SyncedPaneGroup panes={panes} range={range} />
        </section>

        <div className="flex flex-col gap-2.5 lg:col-span-5">
          <InternalCompactPanel data={data} />
          <IndicesCompactTable indices={data.indices} />
          <RatiosCompactTable
            ariaLabel="大小盘与等权背离"
            title="大小盘与等权背离"
            items={data.divergence_ratios}
          />
          <RatiosCompactTable
            ariaLabel="进攻与防守比"
            title="进攻与防守比"
            items={data.offense_defense}
          />
        </div>
      </div>
    </div>
  )

  if (embedded) return content

  return <main className="min-h-0 flex-1 overflow-y-auto bg-canvas">{content}</main>
}

function Header({
  data,
  range,
  onRange,
  embedded = false,
}: {
  data: BreadthScreen
  range: ChartRange
  onRange: (r: ChartRange) => void
  embedded?: boolean
}) {
  const cov = data.internal.coverage
  const Heading = embedded ? 'h2' : 'h1'
  return (
    <section
      aria-label="广度顶部"
      className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-border bg-surface px-3 py-2"
    >
      <div className="flex flex-wrap items-center gap-2 text-xs">
        <Heading className="text-base font-semibold tracking-tight text-foreground">市场广度与结构</Heading>
        <MethodNote title="市场广度与覆盖率口径">
          <p>
            规则 {data.breadth_version} · 截至 {data.as_of ?? '—'} · SP500 成分覆盖率强制 ≥{cov.gate_pct.toFixed(0)}%
            门禁，覆盖不足时阻断内部广度出数。
          </p>
          <p className="mt-1.5">{data.survivor_bias_warning}</p>
        </MethodNote>
        <span
          className={cn(
            'rounded border px-2 py-0.5 font-medium tabular-nums',
            cov.gate_passed
              ? 'border-emerald-500/25 bg-emerald-500/12 text-emerald-300'
              : 'border-rose-500/28 bg-rose-500/14 text-rose-300',
          )}
        >
          {cov.gate_passed ? '门禁通过' : '门禁阻断'} · {cov.aligned}/{cov.total}（{cov.coverage_pct.toFixed(1)}%）
          {cov.gate_passed && data.internal.as_of && data.internal.as_of !== data.as_of
            ? ` · 内部截至 ${data.internal.as_of}`
            : ''}
        </span>
        <span
          role="region"
          aria-label="幸存者偏差提示"
          title={data.survivor_bias_warning}
          className="text-[11px] text-muted-foreground"
        >
          静态成分·存在幸存者偏差
        </span>
      </div>
      <div className="flex items-center gap-1.5 text-xs">
        <span className="text-muted-foreground">区间</span>
        <Segmented ariaLabel="广度图表区间" value={range} options={CHART_RANGE_OPTIONS} onChange={onRange} size="xs" />
      </div>
    </section>
  )
}

function InternalCompactPanel({ data }: { data: BreadthScreen }) {
  const it = data.internal
  const gated = it.coverage.gate_passed
  const pctRows = [
    { key: 'ema20', label: '站上 20 日均线（EMA20）', short: 'EMA20 占比', value: gated ? it.above_ema20_pct : null, eligible: it.eligible_ema20 },
    { key: 'ma50', label: '站上 50 日均线（MA50）', short: 'MA50 占比', value: gated ? it.above_ma50_pct : null, eligible: it.eligible_ma50 },
    { key: 'ma200', label: '站上 200 日均线（MA200）', short: 'MA200 占比', value: gated ? it.above_ma200_pct : null, eligible: it.eligible_ma200 },
  ]
  const net = gated ? it.net_new_high_52w : null
  const nh = gated ? it.new_high_52w : null
  const nl = gated ? it.new_low_52w : null

  return (
    <section aria-label="SP500 内部广度" className="rounded-lg border border-border bg-surface">
      <div className="flex items-center justify-between gap-2 border-b border-border bg-inset px-3 py-1 text-[11px] font-medium text-muted-foreground">
        <span>内部广度（SP500 成分）</span>
        {it.as_of && it.as_of !== data.as_of && (
          <span className="tabular-nums text-amber-300">截至 {it.as_of}（等待最新成分日线）</span>
        )}
      </div>
      <div className="divide-y divide-border">
        {pctRows.map((row) => (
          <article
            key={row.key}
            aria-label={row.label}
            className="grid grid-cols-[minmax(0,1fr)_88px_56px_74px] items-center gap-2 px-3 py-1.5 text-xs tabular-nums"
          >
            <span className="truncate font-medium text-foreground">{row.short}</span>
            <div className="h-1.5 w-full overflow-hidden rounded-full bg-elevated">
              <div
                className={cn(
                  'h-full rounded-full',
                  row.value == null ? 'bg-slate-600' : row.value >= 50 ? 'bg-emerald-400' : 'bg-amber-400',
                )}
                style={{ width: `${row.value == null ? 0 : Math.min(100, Math.max(0, row.value))}%` }}
              />
            </div>
            <span className="text-right font-mono font-semibold text-foreground">{pctValue(row.value)}</span>
            <span className="text-right font-mono text-[11px] text-muted-foreground">
              {row.eligible}/{it.coverage.total}
            </span>
          </article>
        ))}
        <article
          aria-label="52 周净新高"
          className="flex items-center justify-between gap-2 px-3 py-1.5 text-xs tabular-nums"
        >
          <span className="font-medium text-foreground">52 周新高 − 新低</span>
          <div className="flex items-center gap-3">
            <span className="text-[11px] text-muted-foreground">
              新高 <span className="font-mono font-medium text-pos">{nh ?? '—'}</span> · 新低{' '}
              <span className="font-mono font-medium text-neg">{nl ?? '—'}</span>
            </span>
            <span className={cn('min-w-[40px] text-right font-mono font-semibold', changeColor(net))}>
              {signedInt(net)}
            </span>
          </div>
        </article>
      </div>
    </section>
  )
}

function IndicesCompactTable({ indices }: { indices: IndexSnapshot[] }) {
  const { openQuickFact } = useQuickFact()
  return (
    <section aria-label="核心指数快照" className="overflow-x-auto rounded-lg border border-border bg-surface">
      <div className="border-b border-border bg-inset px-3 py-1 text-[11px] font-medium text-muted-foreground">
        核心基准指数（SPY / QQQ / IWM / RSP）
      </div>
      <table className="w-full border-collapse text-xs tabular-nums">
        <thead className="bg-inset text-[11px] text-muted-foreground">
          <tr className="border-b border-border">
            <th className="px-3 py-1 text-left font-normal">代码</th>
            <th className="px-2 py-1 text-right font-normal">收盘</th>
            <th className="px-2 py-1 text-right font-normal">1日</th>
            <th className="px-2 py-1 text-right font-normal">1周</th>
            <th className="px-2 py-1 text-right font-normal">1月</th>
            <th className="px-2 py-1 text-right font-normal">相对50日</th>
            <th className="px-3 py-1 text-right font-normal">相对200日</th>
          </tr>
        </thead>
        <tbody>
          {indices.map((idx) => (
            <tr key={idx.symbol} aria-label={idx.symbol} className="border-b border-border last:border-0 hover:bg-hover/60">
              <td className="px-3 py-1 whitespace-nowrap">
                <button
                  type="button"
                  onClick={() => openQuickFact(idx.symbol)}
                  title={`打开 ${idx.symbol} 标的速览`}
                  className="font-mono font-semibold text-foreground underline-offset-2 transition-colors hover:text-info hover:underline"
                >
                  {idx.symbol}
                </button>
                <span className="ml-1.5 text-[11px] text-muted-foreground">{idx.label}</span>
              </td>
              <td className="px-2 py-1 text-right font-mono font-medium text-foreground">{price(idx.close)}</td>
              <td className={cn('px-2 py-1 text-right font-mono', changeColor(idx.change_1d))}>{percent(idx.change_1d)}</td>
              <td className={cn('px-2 py-1 text-right font-mono', changeColor(idx.change_1w))}>{percent(idx.change_1w)}</td>
              <td className={cn('px-2 py-1 text-right font-mono', changeColor(idx.change_1m))}>{percent(idx.change_1m)}</td>
              <td className={cn('px-2 py-1 text-right font-mono', changeColor(idx.vs_ma50))}>{percent(idx.vs_ma50)}</td>
              <td className={cn('px-3 py-1 text-right font-mono', changeColor(idx.vs_ma200))}>{percent(idx.vs_ma200)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  )
}

function RatiosCompactTable({
  ariaLabel,
  title,
  items,
}: {
  ariaLabel: string
  title: string
  items: StructureRatio[]
}) {
  return (
    <section aria-label={ariaLabel} className="overflow-x-auto rounded-lg border border-border bg-surface">
      <div className="border-b border-border bg-inset px-3 py-1 text-[11px] font-medium text-muted-foreground">{title}</div>
      <table className="w-full border-collapse text-xs tabular-nums">
        <thead className="bg-inset text-[11px] text-muted-foreground">
          <tr className="border-b border-border">
            <th className="px-3 py-1 text-left font-normal">比值</th>
            <th className="px-2 py-1 text-right font-normal">读数</th>
            <th className="px-2 py-1 text-right font-normal">1周</th>
            <th className="px-2 py-1 text-right font-normal">1月</th>
            <th className="px-2 py-1 text-center font-normal">50日线</th>
            <th className="px-2 py-1 text-right font-normal">1Y分位</th>
            <th className="px-3 py-1 text-right font-normal">走势</th>
          </tr>
        </thead>
        <tbody>
          {items.map((item) => (
            <tr key={item.key} aria-label={item.label} className="border-b border-border last:border-0 hover:bg-hover/60">
              <td className="max-w-[175px] truncate px-3 py-1 text-foreground" title={item.label}>
                {item.label}
              </td>
              <td className="px-2 py-1 text-right font-mono font-medium text-foreground">{ratioReading(item.value)}</td>
              <td className={cn('px-2 py-1 text-right font-mono', changeColor(item.change_1w))}>{percent(item.change_1w)}</td>
              <td className={cn('px-2 py-1 text-right font-mono', changeColor(item.change_1m))}>{percent(item.change_1m)}</td>
              <td className="px-2 py-1 text-center whitespace-nowrap">
                {item.above_ma50 != null ? (
                  <span
                    className={cn(
                      'rounded border px-1 py-0 text-[10px]',
                      item.above_ma50
                        ? 'border-emerald-500/25 bg-emerald-500/12 text-emerald-300'
                        : 'border-rose-500/28 bg-rose-500/14 text-rose-300',
                    )}
                  >
                    {item.above_ma50 ? '在 50 日线上' : '在 50 日线下'}
                  </span>
                ) : (
                  <span className="text-muted-foreground">—</span>
                )}
              </td>
              <td className="px-2 py-1 text-right font-mono text-[11px] text-muted-foreground">
                {item.pct_1y == null ? '—' : `${item.pct_1y.toFixed(0)}%`}
              </td>
              <td className="px-3 py-1 text-right">
                <Sparkline values={item.sparkline} className="inline-block h-4 w-12 text-slate-400" />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  )
}
