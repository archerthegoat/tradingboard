import { useQuery } from '@tanstack/react-query'
import { Fragment, useMemo, useState } from 'react'
import { type CreditLiquidityCard, type IvPoint, type StatusResponse, type VolatilityScreen, statusQuery, volatilityQuery } from '@/api/queries'
import { CHART_COLORS } from '@/components/charts/chartTheme'
import { type SyncedGroupPane, SyncedPaneGroup } from '@/components/charts/SyncedPaneGroup'
import { ChartCard, DataTable, type DataTableColumn, Disclosure, MethodologyPopover, PageSkeleton, Segmented, StaleMark, StatusBadge, type StatusBadgeTone } from '@/components/Primitives'
import { CHART_RANGE_OPTIONS, CHART_RANGE_STORAGE_KEY, type ChartRange } from '@/lib/chartRange'
import { delta, reading } from '@/lib/format'
import { formatShortDate, resolveStaleStatus } from '@/lib/stale'
import { useLocalStorageState } from '@/lib/urlState'
import { cn } from '@/lib/utils'
import { fmtFixed, isNum } from '@/pages/market/marketFormat'
import { TermCurveSvg } from '@/pages/market/marketUi'

const REGIME_STYLE: Record<VolatilityScreen['iv_curve']['regime'], { label: string; tone: StatusBadgeTone; stroke: string }> = {
  contango: { label: '正向（Contango）', tone: 'pos', stroke: CHART_COLORS.pos },
  flat: { label: '趋平（Flat）', tone: 'warn', stroke: CHART_COLORS.warn },
  backwardation: { label: '倒挂（Backwardation）', tone: 'neg', stroke: CHART_COLORS.neg },
  unknown: { label: '数据不足', tone: 'neutral', stroke: CHART_COLORS.benchB },
}
const TERM_NODES = ['VIX9D', 'VIX', 'VIX3M', 'VIX6M'] as const
const pct0 = (v: number | null | undefined) => (isNum(v) ? `${v.toFixed(0)}%` : '—')

const IV_NODE_COLS: readonly DataTableColumn<IvPoint>[] = [
  { id: 'key', header: '节点', render: (p) => <><span className="font-mono font-medium text-primary">{p.key}</span><span className="ml-2 text-xs text-secondary">{p.label}</span></> },
  { id: 'val', header: '最新', numeric: true, render: (p) => <span className="font-semibold text-primary">{fmtFixed(p.value, 2)}</span> },
  { id: 'd1', header: '1日', numeric: true, render: (p) => <span className="text-secondary">{fmtFixed(p.change_1d, 2, true)}</span> },
  { id: 'w1', header: '1周', numeric: true, render: (p) => <span className="text-secondary">{fmtFixed(p.change_1w, 2, true)}</span> },
  { id: 'm1', header: '1月', numeric: true, render: (p) => <span className="text-secondary">{fmtFixed(p.change_1m, 2, true)}</span> },
  { id: 'p1y', header: '1Y 分位', numeric: true, render: (p) => <span className="text-secondary">{pct0(p.pct_1y)}</span> },
  { id: 'p5y', header: '5Y 分位', numeric: true, render: (p) => <span className="text-secondary">{pct0(p.pct_5y)}</span> },
  { id: 'obs', header: '历史样本', numeric: true, render: (p) => <span className="text-muted">{p.obs_count.toLocaleString('en-US')}</span> },
  { id: 'asof', header: '截至', numeric: true, render: (p) => <span className="text-muted">{p.as_of ?? '—'}</span> },
]

export function VolatilityPage({ embedded = false }: { embedded?: boolean } = {}) {
  const query = useQuery(volatilityQuery)
  const status = useQuery(statusQuery)
  const [range, setRange] = useLocalStorageState<ChartRange>(CHART_RANGE_STORAGE_KEY, '6M')
  const data = query.data

  const historyPanes = useMemo<SyncedGroupPane[]>(() => {
    if (!data) return []
    const byKey = Object.fromEntries(data.iv_curve.history.map((s) => [s.key, s]))
    return [
      {
        id: 'vol-vix',
        title: 'VIX / VIX3M / VXN 历史走势',
        height: 204,
        emptyMessage: '暂无 CBOE 历史序列',
        series: ['VIX', 'VIX3M', 'VXN'].map((k, idx) => ({
          id: k.toLowerCase(),
          label: k,
          kind: 'line' as const,
          glow: idx === 0,
          data: (byKey[k]?.points ?? []).map((p) => ({ time: p.date, value: p.value })),
          formatValue: (v) => v.toFixed(2),
        })),
      },
      {
        id: 'vol-skew',
        title: 'CBOE SKEW 历史走势',
        height: 164,
        emptyMessage: '暂无 SKEW 历史序列',
        series: [
          {
            id: 'skew',
            label: 'SKEW',
            kind: 'line' as const,
            glow: true,
            data: (byKey.SKEW?.points ?? []).map((p) => ({ time: p.date, value: p.value })),
            formatValue: (v) => v.toFixed(1),
          },
        ],
      },
    ]
  }, [data])

  if (query.isPending) return <PageSkeleton />
  if (query.isError) return <p className="p-6 text-body text-neg">{query.error.message}</p>
  if (!data) return null

  const style = REGIME_STYLE[data.iv_curve.regime]
  const Heading = embedded ? 'h2' : 'h1'
  const byKey = Object.fromEntries(data.iv_curve.points.map((p) => [p.key, p]))
  const todayVals = TERM_NODES.map((k) => byKey[k]?.value ?? null)
  const w1Vals = TERM_NODES.map((k) => (byKey[k]?.value != null && byKey[k]?.change_1w != null ? byKey[k]!.value! - byKey[k]!.change_1w! : null))
  const m1Vals = TERM_NODES.map((k) => (byKey[k]?.value != null && byKey[k]?.change_1m != null ? byKey[k]!.value! - byKey[k]!.change_1m! : null))
  const hasW1 = w1Vals.filter(isNum).length >= 2
  const hasM1 = m1Vals.filter(isNum).length >= 2

  const content = (
    <div className={cn('flex flex-col gap-4', !embedded && 'mx-auto max-w-[1440px] p-4')}>
      <section aria-label="波动顶部" className="tb-glass flex flex-wrap items-center justify-between gap-2 rounded-xl px-4 py-2.5 text-xs">
        <div className="flex flex-wrap items-center gap-2.5">
          <Heading className="text-heading font-semibold tracking-tight text-primary">波动、信用与期权 IV 曲线</Heading>
          <StatusBadge tone={style.tone}>{style.label}</StatusBadge>
          <span className="text-secondary">{data.iv_curve.regime_note}</span>
          <MethodologyPopover
            label="口径"
            title="波动与信用口径"
            align="start"
            items={[
              {
                label: 'CBOE 期限结构',
                detail: `规则 ${data.volatility_version} · 截至 ${data.as_of ?? '—'}。期限曲线 1 周前 / 1 月前对比由 CBOE 节点差值口径反推。`,
              },
              {
                label: '新鲜度与周度频次',
                detail: '过期或隔离数据统一中性去饱和展示，周度序列不按日度滞后误判。',
              },
            ]}
          />
        </div>
        <div className="flex items-center gap-2">
          <span className="text-secondary">区间</span>
          <Segmented ariaLabel="波动图表区间" value={range} options={CHART_RANGE_OPTIONS} onChange={setRange} size="xs" />
        </div>
      </section>

      <div className="grid items-start gap-4 lg:grid-cols-12">
        <section id="iv" aria-label="期权 IV 期限曲线" className="flex flex-col gap-3 lg:col-span-6">
          <ChartCard
            glass
            title="CBOE VIX 期限结构（VIX9D → VIX6M）"
            legend={[
              { id: 'today', label: '今日', color: style.stroke },
              ...(hasW1 ? [{ id: '1w', label: '1周前', color: '#94A3B8' }] : []),
              ...(hasM1 ? [{ id: '1m', label: '1月前', color: '#4B586E' }] : []),
            ]}
          >
            {todayVals.filter(isNum).length >= 2 ? (
              <TermCurveSvg
                xLabels={TERM_NODES}
                height={236}
                ariaLabel="CBOE IV 期限结构图"
                curves={[
                  ...(hasM1 ? [{ id: '1m', label: '1月前', values: m1Vals, color: '#4B586E', dashed: '2 3' }] : []),
                  ...(hasW1 ? [{ id: '1w', label: '1周前', values: w1Vals, color: '#94A3B8', dashed: '5 3' }] : []),
                  { id: 'today', label: '今日', values: todayVals, color: style.stroke, primary: true },
                ]}
              />
            ) : (
              <p className="flex h-56 items-center justify-center text-xs text-muted">CBOE 期限节点数据不足</p>
            )}
          </ChartCard>

          <div aria-label="期限比值判定" role="region" className="flex flex-wrap items-center gap-2 text-xs tabular-nums">
            {data.iv_curve.ratios.map((r) => (
              <article
                key={r.key}
                aria-label={r.label}
                title={`利差 ${fmtFixed(r.spread, 2, true)} · 1Y分位 ${pct0(r.pct_1y)} · 5Y分位 ${pct0(r.pct_5y)} · 截至 ${r.as_of ?? '—'}`}
                className="tb-glass inline-flex items-center gap-2 rounded-lg px-3 py-1.5"
              >
                <span className="text-secondary">{r.label}</span>
                <span className="font-mono text-table font-semibold text-primary">{fmtFixed(r.ratio, 4)}</span>
                <StatusBadge tone={r.inverted == null ? 'neutral' : r.inverted ? 'neg' : 'pos'}>
                  {r.inverted == null ? '数据不足' : r.inverted ? '倒挂 (>1)' : '正向 (≤1)'}
                </StatusBadge>
              </article>
            ))}
          </div>

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            {([['VXN · 纳指100', byKey.VXN], ['SKEW · 尾部左偏', byKey.SKEW]] as const).map(([title, pt]) => (
              <article key={title} aria-label={pt?.key ?? title} className="tb-glass flex items-center justify-between gap-3 rounded-xl px-3.5 py-2.5 text-xs tabular-nums">
                <div>
                  <div className="text-secondary">{title}</div>
                  <div className="mt-0.5 flex items-baseline gap-2">
                    <span className="font-mono text-heading font-semibold text-primary">{fmtFixed(pt?.value, 2)}</span>
                    <span className="font-mono text-muted">1日 {fmtFixed(pt?.change_1d, 2, true)}</span>
                  </div>
                </div>
                <div className="text-right font-mono text-secondary">
                  <div>1Y {pct0(pt?.pct_1y)}</div>
                  <div className="text-muted">5Y {pct0(pt?.pct_5y)}</div>
                </div>
              </article>
            ))}
          </div>

          <section aria-label="SPX GEX 扩展槽" className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-dashed border-border bg-surface/80 px-3.5 py-2 text-xs text-secondary">
            <div className="flex items-center gap-2">
              <span className="font-medium text-primary">SPX GEX</span>
              <StatusBadge tone="neutral">{data.gex.available ? '已接入' : '暂未接入 · 预留扩展槽'}</StatusBadge>
            </div>
            <span className="text-muted" title={data.gex.note}>{data.gex.note}</span>
          </section>
        </section>

        <section aria-label="IV 历史走势" className="tb-glass rounded-xl p-3 lg:col-span-6">
          <SyncedPaneGroup panes={historyPanes} range={range} layout="stacked" />
        </section>
      </div>

      <Disclosure ariaLabel="CBOE IV 节点明细" label="CBOE IV 节点明细" summary={data.iv_curve.points.map((p) => `${p.key} ${p.value == null ? '—' : p.value.toFixed(1)}`).join(' · ') || '无节点数据'} badge={<StatusBadge tone="neutral">{data.iv_curve.points.length} 节点</StatusBadge>}>
        <DataTable columns={IV_NODE_COLS} rows={data.iv_curve.points} getRowKey={(p) => p.key} stickyHeader={false} />
      </Disclosure>

      {data.credit_liquidity.length > 0 && (
        <div id="credit">
          <Disclosure ariaLabel="信用与跨资产流动性折叠栏" label="信用、利率与跨资产流动性明细" summary={`共 ${data.credit_liquidity.length} 项 · 逐行核对新鲜度账本与周度口径`} badge={<StatusBadge tone="neutral">{data.credit_liquidity.length} 项</StatusBadge>}>
            <CreditLiquidityTable items={data.credit_liquidity} statusData={status.data} screenAsOf={data.as_of} />
          </Disclosure>
        </div>
      )}
    </div>
  )

  return embedded ? content : <main className="tb-warroom-bg min-h-0 flex-1 overflow-y-auto bg-canvas">{content}</main>
}

function CreditLiquidityTable({ items, statusData, screenAsOf }: { items: CreditLiquidityCard[]; statusData: StatusResponse | undefined; screenAsOf: string | null }) {
  const [expandedKey, setExpandedKey] = useState<string | null>(null)
  return (
    <section aria-label="信用与跨资产流动性" className="overflow-x-auto">
      <table className="w-full border-collapse text-table tabular-nums">
        <thead className="bg-surface text-xs text-secondary">
          <tr className="border-b border-border">
            <th className="h-9 px-3 text-left font-medium">名称</th>
            <th className="h-9 px-2.5 text-right font-medium">读数</th>
            <th className="h-9 px-2.5 text-right font-medium">1日</th>
            <th className="h-9 px-2.5 text-right font-medium">1周</th>
            <th className="h-9 px-2.5 text-right font-medium">1月</th>
            <th className="h-9 px-2.5 text-right font-medium">1Y 分位</th>
            <th className="h-9 px-3 text-right font-medium">截至</th>
          </tr>
        </thead>
        <tbody>
          {items.map((item) => {
            const sInfo = resolveStaleStatus(item.key, item.as_of, item.cadence, statusData, screenAsOf)
            const isStale = sInfo.stale
            const isWeekly = item.cadence === 'weekly'
            const cellCls = cn('px-2.5 py-2 text-right font-mono whitespace-nowrap', isStale ? 'text-muted' : 'text-secondary')
            return (
              <Fragment key={item.key}>
                <tr
                  aria-label={item.label}
                  data-key={item.key}
                  data-stale={isStale ? 'true' : 'false'}
                  onClick={() => setExpandedKey((p) => (p === item.key ? null : item.key))}
                  className={cn('h-10 cursor-pointer border-b border-border last:border-b-0 transition-colors hover:bg-hover/60', isStale && 'bg-canvas text-muted')}
                >
                  <td className="px-3 py-2 whitespace-nowrap">
                    <span className={cn('font-medium', isStale ? 'text-muted' : 'text-primary')}>{item.label}</span>
                    {isWeekly && <StatusBadge tone="neutral" className="ml-2">周度</StatusBadge>}
                  </td>
                  <td className={cn('px-2.5 py-2 text-right font-mono font-semibold whitespace-nowrap', isStale ? 'text-muted' : 'text-primary')}>{reading(item.value, item.unit)}</td>
                  <td className={cellCls}>{isWeekly ? '—' : delta(item.change_1d, item.change_mode, item.unit)}</td>
                  <td className={cellCls}>{delta(item.change_1w, item.change_mode, item.unit)}</td>
                  <td className={cellCls}>{delta(item.change_1m, item.change_mode, item.unit)}</td>
                  <td className={cellCls}>{pct0(item.pct_1y)}</td>
                  <td className="px-3 py-2 text-right whitespace-nowrap">
                    {isStale ? <StaleMark shortDate={sInfo.shortDate} state={sInfo.state === 'ok' ? 'stale' : sInfo.state} reason={sInfo.reason} /> : <span className="font-mono text-xs text-muted">{formatShortDate(item.as_of) ?? '—'}</span>}
                  </td>
                </tr>
                {expandedKey === item.key && (
                  <tr className="border-b border-border bg-canvas text-xs text-secondary">
                    <td colSpan={7} className="px-4 py-2">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span>来源：<span className="text-primary">{item.source}</span> · 频次：{isWeekly ? '周度（不参与日度过期判定）' : '日度'} · 截至：{item.as_of ?? '—'}</span>
                        {sInfo.reason && <span className="text-muted">{sInfo.reason}</span>}
                      </div>
                    </td>
                  </tr>
                )}
              </Fragment>
            )
          })}
        </tbody>
      </table>
    </section>
  )
}
