import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router'
import { momentumQuery, type Period, type SectorDetail, sectorQuery } from '@/api/queries'
import { LineChart } from '@/components/LineChart'
import { Inspector, Segmented } from '@/components/Primitives'
import { SectorChart } from '@/components/SectorChart'
import { money, percent, ratio } from '@/lib/format'
import { cn } from '@/lib/utils'
import { strength, TREND_STYLE } from './sectorStyles'

const PERIOD_OPTIONS = [
  { value: 'day', label: '日线' },
  { value: 'week', label: '周线' },
] as const

export function SectorDrawer({
  symbol,
  isXl = false,
  period,
  onPeriodChange,
  variant = 'docked',
  onClose,
}: {
  symbol: string
  isXl?: boolean
  period: Period
  onPeriodChange: (next: Period) => void
  variant?: 'docked' | 'overlay'
  onClose: () => void
}) {
  const query = useQuery(sectorQuery(symbol, period))

  return (
    <Inspector
      ariaLabel={`${symbol} 详情`}
      title={symbol}
      subtitle={query.data?.label}
      variant={variant}
      onClose={onClose}
      actions={
        <>
          {isXl && (
            <Link
              to={`/momentum?sector=${encodeURIComponent(symbol)}`}
              className="rounded px-1.5 py-0.5 text-[11px] text-sky-700 hover:bg-neutral-100 hover:underline"
            >
              该行业动量股 →
            </Link>
          )}
          <Segmented ariaLabel="K线周期" value={period} options={PERIOD_OPTIONS} onChange={onPeriodChange} size="xs" />
        </>
      }
      className={variant === 'docked' ? 'max-h-[calc(100vh-112px)]' : undefined}
    >
      {query.isPending && <p className="py-4 text-xs text-muted-foreground">正在读取…</p>}
      {query.isError && <p className="py-4 text-xs text-red-600">{query.error.message}</p>}
      {query.data && (
        <div className="flex flex-col gap-3">
          <div>
            <div className="h-60">
              <SectorChart data={query.data} />
            </div>
            <p className="mt-1 text-[11px] text-muted-foreground tabular-nums">
              <span className="text-amber-600">● {query.data.ma_labels[0]}</span>
              <span className="ml-2.5 text-blue-600">● {query.data.ma_labels[1]}</span>
              <span className="ml-2.5">灰柱为成交量，灰线为 20 期均量 · 截至 {query.data.as_of ?? '—'}</span>
            </p>
          </div>
          <div>
            <h3 className="mb-1 text-[11px] font-medium text-muted-foreground">相对 SPY 的比值</h3>
            <div className="h-20">
              <LineChart lines={[{ name: `${symbol} ÷ SPY`, scale: 'right', points: query.data.ratio }]} />
            </div>
          </div>
          <Holdings data={query.data} />
        </div>
      )}
    </Inspector>
  )
}

function Holdings({ data }: { data: SectorDetail }) {
  // Reactive subscription to cached momentum universe without firing redundant fetches.
  const { data: momentumData } = useQuery({ ...momentumQuery, enabled: false })
  const momentumSymbols = new Set((momentumData?.candidates ?? []).map((c) => c.symbol.toUpperCase()))

  return (
    <section aria-label="前15大持仓">
      <h3 className="text-[11px] font-medium text-muted-foreground">
        前 {data.holdings.length} 大持仓{data.holdings_as_of ? ` · 快照 ${data.holdings_as_of}` : ''}
        {data.holdings.length > 0 && data.holdings_note ? ` · ${data.holdings_note}` : ''}
      </h3>
      {data.holdings.length === 0 ? (
        <p className="mt-2 text-xs text-muted-foreground">{data.holdings_note ?? '暂无持仓数据（每周更新一次）'}</p>
      ) : (
        <div className="mt-1 overflow-x-auto">
          <table className="w-full text-xs tabular-nums">
            <thead className="text-[11px] text-muted-foreground">
              <tr className="border-b">
                <th className="py-1 text-left font-normal">代码</th>
                <th className="px-1.5 py-1 text-right font-normal">权重</th>
                <th className="px-1.5 py-1 text-right font-normal">1月相对</th>
                <th className="py-1 pl-2 text-left font-normal">趋势</th>
                <th className="px-1.5 py-1 text-right font-normal">量比</th>
                <th className="px-1.5 py-1 text-right font-normal">大单净额</th>
              </tr>
            </thead>
            <tbody>
              {data.holdings.map((h) => {
                const upper = h.symbol.toUpperCase()
                const inMomentum = momentumSymbols.has(upper)
                return (
                  <tr key={h.symbol} className="group border-b last:border-0 hover:bg-neutral-50">
                    <td className="py-1 pr-1">
                      <div className="flex items-center gap-1.5">
                        <span className="font-medium">{h.symbol}</span>
                        <span className="max-w-[110px] truncate text-[11px] text-muted-foreground">{h.name}</span>
                        {h.us_listed && (
                          <span className="ml-auto inline-flex items-center gap-1 opacity-0 transition-opacity group-hover:opacity-100 group-focus-within:opacity-100">
                            {inMomentum && (
                              <Link
                                to={`/momentum?symbol=${encodeURIComponent(h.symbol)}`}
                                className="rounded bg-neutral-100 px-1 py-0 text-[10px] text-sky-700 hover:underline"
                              >
                                动量 →
                              </Link>
                            )}
                            <Link
                              to={`/valuation?symbols=${encodeURIComponent(h.symbol)}&symbol=${encodeURIComponent(h.symbol)}`}
                              className="rounded bg-neutral-100 px-1 py-0 text-[10px] text-sky-700 hover:underline"
                            >
                              估值 →
                            </Link>
                          </span>
                        )}
                      </div>
                    </td>
                    <td className="px-1.5 py-1 text-right">{h.weight.toFixed(1)}%</td>
                    {h.us_listed ? (
                      <>
                        <td className="px-1.5 py-1 text-right" style={strength(h.rel_1m)}>
                          {percent(h.rel_1m)}
                        </td>
                        <td className={cn('whitespace-nowrap py-1 pl-2', h.trend ? TREND_STYLE[h.trend] : undefined)}>
                          {h.trend ?? '—'}
                        </td>
                        <td className="px-1.5 py-1 text-right">{ratio(h.rvol_1d)}</td>
                        <td className="px-1.5 py-1 text-right">{money(h.large_net)}</td>
                      </>
                    ) : (
                      <td colSpan={4} className="py-1 pl-2 text-[11px] text-muted-foreground">
                        非美股，不计算
                      </td>
                    )}
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}
