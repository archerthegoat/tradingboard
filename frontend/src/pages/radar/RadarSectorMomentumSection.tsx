import { TrendingDown, TrendingUp } from 'lucide-react'
import { useMemo, useState } from 'react'
import { Link } from 'react-router'
import type { components } from '@/api/schema'
import { Segmented } from '@/components/Primitives'
import { cn } from '@/lib/utils'
import { fmtSignedPp, isNum } from '@/pages/market/marketFormat'

type SectorsScreenModel = components['schemas']['SectorsScreen']
type SectorRankHorizon = '1d' | '1w' | '1m'
type SectorRankScope = 'all' | 'themes' | 'xl'

type RankedSectorItem = {
  symbol: string
  label: string
  score: number
  rel1d: number | null
  groupKey: 'xl' | 'themes'
  isBasket: boolean
  scopeTag: '自建' | '主题' | '标准'
}

const SECTOR_SCOPE_OPTIONS = [
  { value: 'all', label: '全部' },
  { value: 'themes', label: '细分主题' },
  { value: 'xl', label: '标准 11' },
] as const

const SECTOR_HORIZON_OPTIONS = [
  { value: '1d', label: '1D' },
  { value: '1w', label: '1W' },
  { value: '1m', label: '1M' },
] as const

function rankSectors(
  sectors: SectorsScreenModel | null | undefined,
  horizon: SectorRankHorizon,
  scope: SectorRankScope,
): {
  leaders: RankedSectorItem[]
  laggards: RankedSectorItem[]
} {
  if (!sectors) return { leaders: [], laggards: [] }
  const seen = new Set<string>()
  const scored: RankedSectorItem[] = []
  for (const grp of sectors.groups ?? []) {
    const grpKey = grp.key
    const matchesScope =
      scope === 'all'
        ? grpKey === 'xl' || grpKey === 'themes'
        : grpKey === scope
    if (!matchesScope || (grpKey !== 'xl' && grpKey !== 'themes')) continue
    for (const row of grp.rows ?? []) {
      const sym = row.symbol?.trim().toUpperCase()
      if (!sym || sym === 'SPY' || seen.has(sym)) continue
      const isBasket = row.asset_class === 'basket'
      if (scope === 'xl' && isBasket) continue
      // Strictly rank on the selected horizon with ZERO silent cross-horizon fallback.
      const score = horizon === '1d' ? row.rel_1d : horizon === '1w' ? row.rel_1w : row.rel_1m
      if (!isNum(score)) continue
      seen.add(sym)
      scored.push({
        symbol: sym,
        label: row.short_label || row.label || sym,
        score,
        rel1d: isNum(row.rel_1d) ? row.rel_1d : null,
        groupKey: grpKey,
        isBasket,
        scopeTag: isBasket ? '自建' : grpKey === 'themes' ? '主题' : '标准',
      })
    }
  }
  scored.sort((a, b) => b.score - a.score || a.symbol.localeCompare(b.symbol))
  const leaders = scored.slice(0, 3)
  const leaderSet = new Set(leaders.map((item) => item.symbol))
  const remaining = scored.filter((item) => !leaderSet.has(item.symbol))
  const laggards = [...remaining].reverse().slice(0, 3)
  return { leaders, laggards }
}

function SectorRankRow({
  sec,
  horizon,
  maxAbs,
  onSelectEtf,
}: {
  sec: RankedSectorItem
  horizon: SectorRankHorizon
  maxAbs: number
  onSelectEtf: (symbol: string) => void
}) {
  const isPositive = sec.score >= 0
  const rawPct = maxAbs > 0 ? (Math.abs(sec.score) / maxAbs) * 50 : 0
  const widthPct = Math.abs(sec.score) > 0 ? Math.max(2, Math.min(50, rawPct)) : 0
  const barTitle = `${sec.symbol} 相对 SPY ${fmtSignedPp(sec.score, 2)}（0% 中轴 · ±${maxAbs.toFixed(1)}pp）`

  const identityContent = (
    <>
      <span className="font-mono font-semibold text-primary">{sec.symbol}</span>
      <span className="truncate text-secondary">{sec.label}</span>
      <span className="shrink-0 text-xs text-muted">{sec.scopeTag}</span>
    </>
  )

  return (
    <li className="flex flex-col gap-1.5 py-2.5 tabular-nums transition-colors hover:bg-white/[0.02]">
      <div className="flex items-center justify-between gap-2">
        {sec.isBasket ? (
          <Link
            to={`/market?tab=sectors&group=themes&symbol=${encodeURIComponent(sec.symbol)}`}
            className="inline-flex min-w-0 items-center gap-2 text-left transition-colors hover:text-info"
          >
            {identityContent}
          </Link>
        ) : (
          <button
            type="button"
            onClick={() => onSelectEtf(sec.symbol)}
            className="inline-flex min-w-0 items-center gap-2 text-left transition-colors hover:text-info"
          >
            {identityContent}
          </button>
        )}
        <div className="flex shrink-0 items-baseline gap-2 font-mono">
          {horizon !== '1d' && sec.rel1d != null && (
            <span className="text-xs text-muted">1D {fmtSignedPp(sec.rel1d, 1)}</span>
          )}
          <span className={cn('font-medium', isPositive ? 'text-pos' : 'text-neg')}>
            {fmtSignedPp(sec.score, 1)}
          </span>
        </div>
      </div>

      {/* Bidirectional Zero-Axis Divergence Bar aligned across every row */}
      <div
        title={barTitle}
        aria-hidden="true"
        className="relative h-1.5 w-full overflow-hidden rounded-full bg-white/[0.05]"
      >
        <span
          data-role="zero-axis"
          className="absolute inset-y-0 left-1/2 z-10 w-px -translate-x-1/2 bg-warn/45"
        />
        {widthPct > 0 && (
          <span
            data-role="divergence-bar"
            data-direction={isPositive ? 'pos' : 'neg'}
            style={
              isPositive
                ? { left: '50%', width: `${widthPct.toFixed(2)}%` }
                : { right: '50%', width: `${widthPct.toFixed(2)}%` }
            }
            className={cn(
              'absolute inset-y-0 transition-[width] duration-300',
              isPositive ? 'rounded-r-full bg-pos/85' : 'rounded-l-full bg-neg/85',
            )}
          />
        )}
      </div>
    </li>
  )
}

/**
 * Sector & custom-theme relative-momentum Top 3 leaders/laggards with
 * proportional bidirectional zero-axis divergence bars centered on a champagne 0% line.
 */
export function RadarSectorMomentumSection({
  sectors = null,
  onSelectEtf,
}: {
  sectors?: SectorsScreenModel | null
  onSelectEtf: (symbol: string) => void
}) {
  const [sectorScope, setSectorScope] = useState<SectorRankScope>('all')
  const [sectorHorizon, setSectorHorizon] = useState<SectorRankHorizon>('1w')

  const { leaders, laggards } = useMemo(
    () => rankSectors(sectors, sectorHorizon, sectorScope),
    [sectors, sectorHorizon, sectorScope],
  )
  const horizonLabel = sectorHorizon === '1d' ? '1D' : sectorHorizon === '1w' ? '1W' : '1M'

  const maxAbs = useMemo(() => {
    const visible = [...leaders, ...laggards]
    if (visible.length === 0) return 0
    return Math.max(...visible.map((item) => Math.abs(item.score)))
  }, [leaders, laggards])

  return (
    <div
      className="flex flex-col gap-3"
      data-testid="war-room-sector-rotation"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="text-xs font-medium uppercase tracking-[0.08em] text-muted">
          板块与细分主题动量
        </span>
        <div className="flex flex-wrap items-center gap-2">
          <div data-testid="sector-top3-scope-toggle">
            <Segmented<SectorRankScope>
              ariaLabel="板块动量范围切换"
              value={sectorScope}
              options={SECTOR_SCOPE_OPTIONS}
              onChange={setSectorScope}
              size="xs"
            />
          </div>
          <div data-testid="sector-top3-horizon-toggle">
            <Segmented<SectorRankHorizon>
              ariaLabel="板块动量周期切换"
              value={sectorHorizon}
              options={SECTOR_HORIZON_OPTIONS}
              onChange={setSectorHorizon}
              size="xs"
              className="font-mono"
            />
          </div>
        </div>
      </div>

      <div className="flex flex-col gap-4">
        <div className="flex flex-col gap-1.5" data-testid="sector-leaders-list">
          <h3 className="inline-flex items-center gap-1.5 text-xs font-medium tracking-[0.04em] text-pos">
            <TrendingUp className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span>领涨板块 Top 3（{horizonLabel} vs SPY · pp）</span>
          </h3>
          {leaders.length > 0 ? (
            <ul className="divide-y divide-white/[0.06] border-t border-white/[0.06]">
              {leaders.map((sec) => (
                <SectorRankRow
                  key={`lead-${sec.symbol}`}
                  sec={sec}
                  horizon={sectorHorizon}
                  maxAbs={maxAbs}
                  onSelectEtf={onSelectEtf}
                />
              ))}
            </ul>
          ) : (
            <div className="border-t border-white/[0.06] py-2.5 text-xs text-muted">板块动量暂缺</div>
          )}
        </div>

        <hr className="tb-hairline" />

        <div className="flex flex-col gap-1.5" data-testid="sector-laggards-list">
          <h3 className="inline-flex items-center gap-1.5 text-xs font-medium tracking-[0.04em] text-neg">
            <TrendingDown className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span>走弱板块 Top 3（{horizonLabel} vs SPY · pp）</span>
          </h3>
          {laggards.length > 0 ? (
            <ul className="divide-y divide-white/[0.06] border-t border-white/[0.06]">
              {laggards.map((sec) => (
                <SectorRankRow
                  key={`lag-${sec.symbol}`}
                  sec={sec}
                  horizon={sectorHorizon}
                  maxAbs={maxAbs}
                  onSelectEtf={onSelectEtf}
                />
              ))}
            </ul>
          ) : (
            <div className="border-t border-white/[0.06] py-2.5 text-xs text-muted">板块动量暂缺</div>
          )}
        </div>
      </div>
    </div>
  )
}
