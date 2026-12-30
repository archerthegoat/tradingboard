import { useMemo } from 'react'
import { Link } from 'react-router'
import type { MarketScreen, VolatilityScreenV17 } from '@/api/queries'
import type { components } from '@/api/schema'
import { DraggableContextBlock } from '@/components/ModuleCard'
import { cn } from '@/lib/utils'
import { isNum } from '@/pages/market/marketFormat'
import { SpxPathConeCard } from '@/pages/volatility/SpxPathConeCard'

type OptionsVolumePcrRowModel = components['schemas']['OptionsVolumePcrRowModel']

const PCR_SYMBOLS = ['SPY', 'QQQ', 'IWM'] as const

/**
 * `/radar` SPX Path Cone Preview + Independent Volume PCR Strip (v17 /max):
 * Strictly removes all static EOD GEX/DIX labels and redundant `期权专舱 →` jump links.
 */
export function RadarExpectedRangesSection({
  volatility = null,
  onSelectSymbol,
}: {
  volatility?: VolatilityScreenV17 | null
  market?: MarketScreen | null
  onSelectSymbol: (symbol: string) => void
}) {
  const pcrRows = useMemo<OptionsVolumePcrRowModel[]>(() => {
    const bySym = new Map<string, OptionsVolumePcrRowModel>()
    for (const item of volatility?.options_structure?.volume_pcr ?? []) {
      bySym.set(item.symbol.trim().toUpperCase(), item)
    }
    return PCR_SYMBOLS.map((sym) => bySym.get(sym)).filter((it): it is OptionsVolumePcrRowModel => Boolean(it))
  }, [volatility?.options_structure?.volume_pcr])

  const maxPcr = useMemo(() => {
    const vals = pcrRows.map((r) => (isNum(r.volume_pcr) ? r.volume_pcr : 0))
    return Math.max(1.5, ...vals)
  }, [pcrRows])

  return (
    <div data-testid="war-room-spx-path-pcr" className="flex h-full flex-col gap-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-xs font-medium tracking-[0.06em] text-muted">
          SPX 5D 概率路径推演 & Volume PCR
        </h3>
        <Link
          to="/market?tab=volatility"
          data-testid="spx-cone-detail-link"
          className="inline-flex items-center gap-1 whitespace-nowrap text-xs font-medium text-info transition-colors hover:text-primary"
        >
          <span>波动与路径 →</span>
        </Link>
      </div>

      <DraggableContextBlock
        moduleId="radar:spx-path-cone"
        kind="spx_path_cone"
        title="SPX 5D 概率路径推演与成交 PCR"
        route="/radar"
        symbols={['SPX', ...pcrRows.map((r) => r.symbol.trim().toUpperCase())]}
        compact
        getContext={() => {
          const rec: Record<string, string | number | null> = {}
          for (const row of pcrRows) {
            rec[`pcr_${row.symbol.trim().toUpperCase()}`] = isNum(row.volume_pcr)
              ? Number(row.volume_pcr.toFixed(2))
              : null
          }
          return rec
        }}
      >
        <div className="flex flex-col gap-3">
          <SpxPathConeCard compact compactSummary={volatility?.spx_path ?? null} disableDragWrapper />

          <div
            data-testid="radar-options-pcr-table"
            className="tb-porcelain flex flex-col gap-1.5 px-3.5 py-2.5 text-xs tabular-nums"
          >
            <div className="flex items-center justify-between gap-2">
              <span className="font-medium text-muted">成交 Put/Call 比（成交 PCR）</span>
              <span className="font-mono text-muted">1.0 中性线</span>
            </div>
            {pcrRows.length > 0 ? (
              <div className="divide-y divide-border border-t border-border">
                {pcrRows.map((row) => {
                  const sym = row.symbol.trim().toUpperCase()
                  const pcr = isNum(row.volume_pcr) ? row.volume_pcr : null
                  const pct1y = isNum(row.volume_pcr_1y_pct) ? row.volume_pcr_1y_pct : null
                  const scale = pcr != null ? Math.max(0.03, Math.min(1, pcr / maxPcr)) : 0
                  const markerLeftPct = (1.0 / maxPcr) * 100
                  const barToneCls =
                    pcr == null ? 'bg-border' : pcr >= 1.15 ? 'bg-neg/80' : pcr <= 0.78 ? 'bg-pos/80' : 'bg-info/75'
                  return (
                    <div
                      key={sym}
                      data-testid={`pcr-row-${sym}`}
                      className="grid grid-cols-[44px_1fr_52px_62px] items-center gap-2.5 py-1.5"
                    >
                      <button
                        type="button"
                        onClick={() => onSelectSymbol(sym)}
                        className="text-left font-mono font-semibold text-primary hover:text-info"
                      >
                        {sym}
                      </button>
                      <div className="relative h-2 w-full overflow-hidden rounded-full bg-elevated ring-1 ring-border">
                        <span
                          aria-hidden="true"
                          style={{ left: `${markerLeftPct.toFixed(1)}%` }}
                          className="absolute inset-y-0 z-10 w-px bg-slate-400/70"
                        />
                        {pcr != null && (
                          <span
                            style={{
                              transform: `scaleX(${scale.toFixed(4)})`,
                              transformOrigin: 'left center',
                            }}
                            className={cn(
                              'block h-full w-full rounded-r-full transition-transform duration-300 ease-out will-change-transform',
                              barToneCls,
                            )}
                          />
                        )}
                      </div>
                      <span className="text-right font-mono font-semibold text-primary">
                        {pcr != null ? pcr.toFixed(2) : '—'}
                      </span>
                      <span className="text-right font-mono text-muted">
                        {pct1y != null ? `P${Math.round(pct1y)}` : '—'}
                      </span>
                    </div>
                  )
                })}
              </div>
            ) : (
              <div className="border-t border-border py-2 text-xs text-muted">期权成交 PCR 暂缺</div>
            )}
          </div>
        </div>
      </DraggableContextBlock>
    </div>
  )
}
