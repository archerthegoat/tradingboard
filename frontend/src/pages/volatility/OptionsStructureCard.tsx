import type {
  OpexContextModel,
  OptionsStructurePanelModel,
  OptionsVolumePcrRowModel,
} from '@/api/queries'
import { ModuleCard } from '@/components/ModuleCard'
import { StatusBadge, type StatusBadgeTone } from '@/components/Primitives'
import { cn } from '@/lib/utils'
import { isNum } from '@/pages/market/marketFormat'

const OPEX_WINDOW_META: Record<OpexContextModel['opex_window'], { label: string; tone: StatusBadgeTone }> = {
  opex_day: { label: 'OPEX 当日', tone: 'warn' },
  opex_week: { label: 'OPEX 当周', tone: 'info' },
  post_opex: { label: 'OPEX 后过渡期', tone: 'neutral' },
  mid_cycle: { label: '周期中段', tone: 'neutral' },
}

function fmtInt(v: number | null | undefined): string {
  if (!isNum(v)) return '—'
  return Math.round(v).toLocaleString('en-US')
}

function fmtNum(v: number | null | undefined, digits = 2): string {
  return isNum(v) ? v.toFixed(digits) : '—'
}

function VolumePcrCard({ row }: { row: OptionsVolumePcrRowModel }) {
  const hasPcr = isNum(row.volume_pcr)
  const callVol = isNum(row.call_volume) && row.call_volume >= 0 ? row.call_volume : null
  const putVol = isNum(row.put_volume) && row.put_volume >= 0 ? row.put_volume : null
  const totalVol = callVol != null && putVol != null ? callVol + putVol : null
  const callShare = totalVol != null && totalVol > 0 && callVol != null ? (callVol / totalVol) * 100 : null
  const putShare = callShare != null ? 100 - callShare : null

  return (
    <article
      data-testid={`options-pcr-${row.symbol}`}
      className="tb-porcelain flex flex-col gap-2.5 px-3.5 py-3 tabular-nums"
    >
      <header className="flex flex-wrap items-baseline justify-between gap-2">
        <div className="flex items-baseline gap-2">
          <span className="font-mono text-table font-semibold text-primary">{row.symbol}</span>
          <span className="text-xs text-secondary">{row.label}</span>
        </div>
        <div className="flex items-baseline gap-2">
          <span className={cn('font-mono text-table font-semibold', hasPcr ? 'text-primary' : 'text-muted')}>
            {fmtNum(row.volume_pcr, 2)}
          </span>
          {isNum(row.volume_pcr_1y_pct) && (
            <span className="rounded-full border border-border bg-elevated px-1.5 py-0.5 font-mono text-xs text-secondary">
              1Y P{Math.round(row.volume_pcr_1y_pct)}
            </span>
          )}
        </div>
      </header>

      <div className="flex flex-col gap-1.5">
        <div
          role="img"
          aria-label={
            callShare != null && putShare != null
              ? `${row.symbol} 看涨占比 ${callShare.toFixed(1)}%，看跌占比 ${putShare.toFixed(1)}%`
              : `${row.symbol} 成交量分布暂缺`
          }
          className="flex h-2.5 w-full overflow-hidden rounded-full border border-border bg-elevated"
        >
          {callShare != null && putShare != null && (
            <>
              <span className="h-full bg-emerald-600/35 transition-[width] duration-300" style={{ width: `${callShare.toFixed(1)}%` }} />
              <span className="h-full w-px shrink-0 bg-white/90" />
              <span className="h-full bg-rose-600/35 transition-[width] duration-300" style={{ width: `${putShare.toFixed(1)}%` }} />
            </>
          )}
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
          <span className="font-mono text-pos">
            Call {fmtInt(row.call_volume)}
            {callShare != null && <span className="ml-1 text-muted">({callShare.toFixed(0)}%)</span>}
          </span>
          <span className="font-mono text-neg">
            Put {fmtInt(row.put_volume)}
            {putShare != null && <span className="ml-1 text-muted">({putShare.toFixed(0)}%)</span>}
          </span>
        </div>
      </div>

      <footer className="flex items-center justify-between gap-2 border-t border-border pt-1.5 text-xs text-muted">
        <span>Volume PCR (Put ÷ Call)</span>
        <span className="font-mono">{row.as_of ?? '—'}</span>
      </footer>
    </article>
  )
}

/**
 * Volume PCR & OPEX Structure Card (v17 /max):
 * Strictly removes all static EOD GEX / Gamma Flip / Call Wall / Put Wall / Max Pain displays.
 */
export function OptionsStructureCard({
  optionsStructure,
  compact = false,
}: {
  optionsStructure?: OptionsStructurePanelModel | null
  compact?: boolean
}) {
  const symbol = optionsStructure?.symbol || 'SPY'
  const subtitle = optionsStructure?.as_of
    ? `${symbol} · 截至 ${optionsStructure.as_of}`
    : optionsStructure
      ? `${symbol} · 暂未同步`
      : '暂未同步'

  const opex = optionsStructure?.opex ?? null
  const opexMeta = opex ? OPEX_WINDOW_META[opex.opex_window] : null
  const volumePcr = optionsStructure?.volume_pcr ?? []
  const expiriesAsOf = optionsStructure?.expiries_as_of?.trim() || null
  const expiries = optionsStructure?.expiries ?? []
  const activeExpiries = expiriesAsOf
    ? expiries.filter((exp) => exp >= expiriesAsOf)
    : expiries
  const visibleExpiries = activeExpiries.slice(0, 6)
  const extraExpiries = Math.max(0, activeExpiries.length - visibleExpiries.length)

  return (
    <ModuleCard
      moduleId="volatility:pcr-opex"
      kind="options_pcr_opex"
      title="Volume PCR & OPEX"
      subtitle={subtitle}
      asOf={optionsStructure?.as_of ?? null}
      route="/market?tab=volatility"
      symbols={volumePcr.map((r) => r.symbol)}
      testId="options-structure-card"
      getContext={() => {
        const ctx: Record<string, string | number | null> = {
          opex_window: opexMeta?.label ?? null,
          days_to_opex: opex?.days_to_opex ?? null,
        }
        for (const r of volumePcr) {
          ctx[`pcr_${r.symbol}`] = isNum(r.volume_pcr) ? Number(r.volume_pcr.toFixed(2)) : null
        }
        return ctx
      }}
    >
      <div className="flex flex-col gap-3.5">
        <div
          data-testid="options-opex-context"
          className="tb-porcelain flex flex-col gap-2 px-3.5 py-3 text-xs tabular-nums"
        >
          {opex && opexMeta ? (
            <>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                  <StatusBadge tone={opexMeta.tone}>{opexMeta.label}</StatusBadge>
                  <span className="font-mono font-semibold text-warn">D-{opex.days_to_opex}</span>
                </div>
                <span className="font-mono text-muted">截至 {opex.as_of}</span>
              </div>
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-secondary">
                <span>
                  下次月度 OPEX：
                  <span className="ml-1 font-mono font-semibold text-primary">{opex.next_monthly_opex}</span>
                </span>
                <span className="text-muted">
                  前次结算：
                  <span className="ml-1 font-mono text-secondary">{opex.prev_monthly_opex}</span>
                  <span className="ml-1 font-mono">（{opex.days_since_prev_opex} 天前结算）</span>
                </span>
              </div>
            </>
          ) : (
            <p className="text-muted">暂无 OPEX 月度到期日历上下文。</p>
          )}
        </div>

        <div className="flex flex-col gap-2">
          <span className="text-xs font-medium tracking-[0.04em] text-muted">独立 ETF 期权成交量 PCR</span>
          {volumePcr.length > 0 ? (
            <div className={cn('grid grid-cols-1 gap-2.5', !compact && 'md:grid-cols-3')}>
              {volumePcr.map((row) => (
                <VolumePcrCard key={row.symbol} row={row} />
              ))}
            </div>
          ) : (
            <div className="tb-porcelain px-4 py-4 text-xs text-muted">
              暂无独立 SPY / QQQ / IWM 期权成交量 PCR 数据。
            </div>
          )}
        </div>

        {visibleExpiries.length > 0 && (
          <div className="tb-porcelain flex flex-col gap-2 px-3.5 py-2.5 text-xs tabular-nums">
            <div className="flex items-center justify-between gap-2">
              <span className="text-muted">近期到期日</span>
              {optionsStructure?.expiries_as_of && (
                <span className="font-mono text-xs text-muted">截至 {optionsStructure.expiries_as_of}</span>
              )}
            </div>
            <div className="flex flex-wrap items-center gap-1.5">
              {visibleExpiries.map((exp) => (
                <span
                  key={exp}
                  className="rounded-md border border-border bg-elevated px-2 py-0.5 font-mono text-xs text-secondary"
                >
                  {exp}
                </span>
              ))}
              {extraExpiries > 0 && (
                <span className="rounded-md border border-border-strong bg-surface px-2 py-0.5 font-mono text-xs font-medium text-muted">
                  +{extraExpiries}
                </span>
              )}
            </div>
          </div>
        )}
      </div>
    </ModuleCard>
  )
}
