import { ArrowRight, TrendingDown, TrendingUp } from 'lucide-react'
import { useMemo, useState } from 'react'
import { Link } from 'react-router'
import type { components } from '@/api/schema'
import { DraggableContextBlock } from '@/components/ModuleCard'
import { Segmented } from '@/components/Primitives'
import { cn } from '@/lib/utils'
import { fmtSignedPp, isNum } from '@/pages/market/marketFormat'

type SectorsScreenModel = components['schemas']['SectorsScreen']
type SectorRankHorizon = '1d' | '1w' | '1m'
type SectorRankScope = 'all' | 'themes' | 'xl'
type SectorViewMode = 'treemap' | 'bars'

type RankedSectorItem = {
  symbol: string
  label: string
  score: number
  rel1d: number | null
  rel1w: number | null
  rel1m: number | null
  groupKey: 'xl' | 'themes'
  isBasket: boolean
  scopeTag: '自建' | '主题' | '标准'
}

const SECTOR_SCOPE_OPTIONS = [
  { value: 'all', label: '全部' },
  { value: 'themes', label: '细分主题' },
  { value: 'xl', label: '标准 11' },
] as const

const TREEMAP_SHORT_LABELS: Readonly<Record<string, string>> = {
  XLK: '科技',
  XLC: '通信',
  XLY: '可选',
  XLP: '必选',
  XLE: '能源',
  XLF: '金融',
  XLV: '医疗',
  XLI: '工业',
  XLB: '材料',
  XLU: '公用',
  XLRE: '地产',
  SMH: '半导体',
  SOXX: '半导体',
  IGV: '软件',
  SKYY: '云计算',
  CIBR: '网络',
  XRT: '零售',
  XME: '金属',
  DTCR: '数据',
  GRID: '电网',
  ITA: '军工',
  XBI: '生科',
  KRE: '区域银行',
  MEM: '存储',
  OPTX: '光通信',
  SERV: '服务器',
  AIPOWER: 'AI电力',
  AIDC: 'AI云',
  QUANTUM: '量子',
  ORBITAL: '航天',
  ROBOTICS: '机器人',
  FINTECH: '金融科技',
  DEFENSE_TECH: '国防',
  CYBERSEC: '网安',
  RETAIL: '零售',
}

function getTreemapShortLabel(symbol: string, fallback: string): string {
  const mapped = TREEMAP_SHORT_LABELS[symbol.toUpperCase()]
  if (mapped) return mapped
  const trimmed = fallback.trim()
  if (trimmed.length <= 4) return trimmed
  return trimmed.slice(0, 4)
}

function tileFlexWeight(score: number): number {
  return Math.min(4.2, Math.max(1.0, 0.9 + Math.abs(score) * 0.85))
}

const SECTOR_HORIZON_OPTIONS = [
  { value: '1d', label: '1D' },
  { value: '1w', label: '1W' },
  { value: '1m', label: '1M' },
] as const

function collectRankedSectors(
  sectors: SectorsScreenModel | null | undefined,
  horizon: SectorRankHorizon,
  scope: SectorRankScope,
): {
  allSorted: RankedSectorItem[]
  leaders: RankedSectorItem[]
  laggards: RankedSectorItem[]
} {
  if (!sectors) return { allSorted: [], leaders: [], laggards: [] }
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
        rel1w: isNum(row.rel_1w) ? row.rel_1w : null,
        rel1m: isNum(row.rel_1m) ? row.rel_1m : null,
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
  return { allSorted: scored, leaders, laggards }
}

/** Deterministic porcelain emerald / coral tile tint calibrated for WCAG daylight contrast. */
function tileTintStyle(score: number, maxAbs: number): { backgroundColor: string; borderColor: string } {
  const norm = maxAbs > 0 ? Math.min(1, Math.abs(score) / maxAbs) : 0
  if (Math.abs(score) < 0.05) {
    return { backgroundColor: 'rgba(248, 250, 252, 0.96)', borderColor: 'rgba(15, 23, 42, 0.08)' }
  }
  if (score > 0) {
    const bgAlpha = 0.06 + norm * 0.16
    const borderAlpha = 0.16 + norm * 0.24
    return {
      backgroundColor: `rgba(4, 120, 87, ${bgAlpha.toFixed(3)})`,
      borderColor: `rgba(4, 120, 87, ${borderAlpha.toFixed(3)})`,
    }
  }
  const bgAlpha = 0.06 + norm * 0.16
  const borderAlpha = 0.16 + norm * 0.24
  return {
    backgroundColor: `rgba(190, 18, 60, ${bgAlpha.toFixed(3)})`,
    borderColor: `rgba(190, 18, 60, ${borderAlpha.toFixed(3)})`,
  }
}

/** Packs sectors into balanced rows proportional to relative magnitude (capped to prevent tiny unreadable tiles). */
function buildTreemapRows(items: readonly RankedSectorItem[]): RankedSectorItem[][] {
  if (items.length <= 4) return items.length > 0 ? [[...items]] : []
  const perRow = items.length <= 6 ? 3 : items.length <= 12 ? 4 : 5
  const rows: RankedSectorItem[][] = []
  for (let i = 0; i < items.length; i += perRow) {
    rows.push(items.slice(i, i + perRow))
  }
  return rows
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
  const scaleRatio = maxAbs > 0 ? Math.max(0.04, Math.min(1, Math.abs(sec.score) / maxAbs)) : 0
  const barTitle = `${sec.symbol} 相对 SPY ${fmtSignedPp(sec.score, 2)}（0% 中轴 · ±${maxAbs.toFixed(1)}pp）`

  const identityContent = (
    <>
      <span className="font-mono font-semibold text-primary">{sec.symbol}</span>
      <span className="truncate text-secondary">{sec.label}</span>
      <span className="shrink-0 text-xs text-muted">{sec.scopeTag}</span>
    </>
  )

  return (
    <li className="flex flex-col gap-1.5 py-2.5 tabular-nums transition-colors hover:bg-hover/60">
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
          <span className={cn('font-semibold', isPositive ? 'text-pos' : 'text-neg')}>
            {fmtSignedPp(sec.score, 1)}
          </span>
        </div>
      </div>

      {/* GPU scaleX() center-zero bidirectional bar (compositor-only, zero layout thrash) */}
      <div
        title={barTitle}
        aria-hidden="true"
        className="relative h-1.5 w-full overflow-hidden rounded-full bg-elevated ring-1 ring-border"
      >
        <span
          data-role="zero-axis"
          className="absolute inset-y-0 left-1/2 z-10 w-px -translate-x-1/2 bg-warn/55"
        />
        {Math.abs(sec.score) > 0 && (
          <span
            data-role="divergence-bar"
            data-direction={isPositive ? 'pos' : 'neg'}
            style={{
              left: isPositive ? '50%' : undefined,
              right: isPositive ? undefined : '50%',
              width: '50%',
              transform: `scaleX(${scaleRatio.toFixed(4)})`,
              transformOrigin: isPositive ? 'left center' : 'right center',
            }}
            className={cn(
              'absolute inset-y-0 transition-transform duration-300 ease-out will-change-transform',
              isPositive ? 'rounded-r-full bg-pos/85' : 'rounded-l-full bg-neg/85',
            )}
          />
        )}
      </div>
    </li>
  )
}

/**
 * Sector & custom-theme relative-momentum module (default `1D` horizon):
 * - Segmented toggles: View (`热力树图 | 1D 动量柱`), Scope (`全部 | 细分主题 | 标准 11`), Horizon (`1D | 1W | 1M`)
 * - `热力树图` mode (default): proportional porcelain emerald/coral tinted tiles (strictly max 2 leader badges),
 *   hover & click update docked bottom telemetry footer in-place preserving focus
 * - `1D 动量柱` mode: GPU `scaleX()` center-zero bidirectional bars
 */
export function RadarSectorMomentumSection({
  sectors = null,
  onSelectEtf,
}: {
  sectors?: SectorsScreenModel | null
  onSelectEtf: (symbol: string) => void
}) {
  const [viewMode, setViewMode] = useState<SectorViewMode>('treemap')
  const [sectorScope, setSectorScope] = useState<SectorRankScope>('all')
  const [sectorHorizon, setSectorHorizon] = useState<SectorRankHorizon>('1d')
  const [focusedSymbol, setFocusedSymbol] = useState<string | null>(null)

  const { allSorted, leaders, laggards } = useMemo(
    () => collectRankedSectors(sectors, sectorHorizon, sectorScope),
    [sectors, sectorHorizon, sectorScope],
  )
  const horizonLabel = sectorHorizon === '1d' ? '1D' : sectorHorizon === '1w' ? '1W' : '1M'

  const viewOptions = useMemo(
    () => [
      { value: 'treemap' as const, label: '热力树图' },
      { value: 'bars' as const, label: `${horizonLabel} 动量柱` },
    ],
    [horizonLabel],
  )

  const treemapItems = useMemo(() => allSorted.slice(0, 15), [allSorted])
  const treemapRows = useMemo(() => buildTreemapRows(treemapItems), [treemapItems])

  const maxAbsBars = useMemo(() => {
    const visible = [...leaders, ...laggards]
    if (visible.length === 0) return 0
    return Math.max(...visible.map((item) => Math.abs(item.score)))
  }, [leaders, laggards])

  const maxAbsMap = useMemo(() => {
    if (treemapItems.length === 0) return 0
    return Math.max(...treemapItems.map((item) => Math.abs(item.score)))
  }, [treemapItems])

  const topLeaderSymbol = treemapItems.find((item) => item.score > 0)?.symbol ?? null
  const topLaggardSymbol = useMemo(() => {
    const rev = [...treemapItems].reverse()
    return rev.find((item) => item.score < 0)?.symbol ?? null
  }, [treemapItems])

  const activeFooterItem = useMemo(() => {
    if (treemapItems.length === 0) return null
    if (focusedSymbol) {
      const match = treemapItems.find((item) => item.symbol === focusedSymbol)
      if (match) return match
    }
    return treemapItems[0] ?? null
  }, [focusedSymbol, treemapItems])

  return (
    <DraggableContextBlock
      moduleId={`radar:sector-momentum:${sectorScope}:${sectorHorizon}`}
      kind="sector_momentum"
      title={`板块动量 (${horizonLabel})`}
      route="/radar"
      symbols={[...leaders.map((l) => l.symbol), ...laggards.map((l) => l.symbol)]}
      compact
      className="h-full"
      getContext={() => ({
        scope: sectorScope,
        horizon: sectorHorizon,
        leaders: leaders.map((l) => `${l.symbol}:${fmtSignedPp(l.score, 1)}`).join(', '),
        laggards: laggards.map((l) => `${l.symbol}:${fmtSignedPp(l.score, 1)}`).join(', '),
      })}
    >
    <div className="flex h-full flex-col gap-3" data-testid="war-room-sector-rotation">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="text-xs font-medium uppercase tracking-[0.08em] text-muted">
          板块与细分主题动量
        </span>
        <div className="flex flex-wrap items-center gap-1.5">
          <div data-testid="sector-view-mode-toggle">
            <Segmented<SectorViewMode>
              ariaLabel="板块动量视图切换"
              value={viewMode}
              options={viewOptions}
              onChange={setViewMode}
              size="xs"
            />
          </div>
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

      {viewMode === 'treemap' ? (
        <div className="tb-porcelain flex flex-1 flex-col justify-between gap-2.5 p-3">
          {treemapItems.length > 0 ? (
            <>
              <div
                role="group"
                aria-label={`${horizonLabel} 相对 SPY 板块热力树图`}
                data-testid="sector-treemap-grid"
                className="flex min-h-[300px] flex-1 flex-col gap-1.5"
              >
                {treemapRows.map((row, rowIdx) => {
                  const rowWeightSum = row.reduce((acc, item) => acc + tileFlexWeight(item.score), 0)
                  return (
                  <div key={rowIdx} className="flex flex-1 gap-1.5">
                    {row.map((sec) => {
                      const flexWeight = tileFlexWeight(sec.score)
                      const areaShare = flexWeight / Math.max(1, rowWeightSum)
                      const shortLabel = getTreemapShortLabel(sec.symbol, sec.label)
                      const symSizeCls = areaShare >= 0.34 ? 'text-sm' : 'text-xs'
                      const labelSizeCls = 'text-xs'
                      const tint = tileTintStyle(sec.score, maxAbsMap)
                      const isSelected = activeFooterItem?.symbol === sec.symbol
                      const badgeLabel =
                        sec.symbol === topLeaderSymbol
                          ? '领涨'
                          : sec.symbol === topLaggardSymbol && sec.symbol !== topLeaderSymbol
                            ? '领跌'
                            : null
                      return (
                        <button
                          key={sec.symbol}
                          type="button"
                          data-testid={`treemap-tile-${sec.symbol}`}
                          data-badge={badgeLabel ?? undefined}
                          title={`${sec.symbol} · ${sec.label}（${horizonLabel} vs SPY ${fmtSignedPp(sec.score, 2)}）`}
                          aria-pressed={isSelected}
                          onMouseEnter={() => setFocusedSymbol(sec.symbol)}
                          onFocus={() => setFocusedSymbol(sec.symbol)}
                          onClick={() => setFocusedSymbol(sec.symbol)}
                          style={{
                            flexGrow: flexWeight,
                            flexBasis: 0,
                            backgroundColor: tint.backgroundColor,
                            borderColor: isSelected ? 'var(--tb-info)' : tint.borderColor,
                          }}
                          className={cn(
                            'flex min-h-[72px] min-w-0 flex-col justify-between rounded-lg border px-2.5 py-2 text-left transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring',
                            isSelected && 'ring-1 ring-info/40',
                          )}
                        >
                          <div className="flex flex-wrap items-center justify-between gap-1">
                            <span className={cn('font-mono font-semibold leading-tight text-primary whitespace-nowrap', symSizeCls)}>
                              {sec.symbol}
                            </span>
                            {badgeLabel && (
                              <span
                                data-role="leader-badge"
                                className={cn(
                                  'shrink-0 rounded px-1.5 py-0.5 text-xs font-medium leading-none',
                                  badgeLabel === '领涨'
                                    ? 'bg-pos/[0.14] text-pos'
                                    : 'bg-neg/[0.14] text-neg',
                                )}
                              >
                                {badgeLabel}
                              </span>
                            )}
                          </div>
                          <div className="flex flex-wrap items-baseline justify-between gap-x-1 gap-y-0.5 tabular-nums">
                            <span className={cn('leading-tight text-secondary whitespace-nowrap', labelSizeCls)}>
                              {shortLabel}
                            </span>
                            <span
                              className={cn(
                                'shrink-0 font-mono font-semibold leading-tight whitespace-nowrap',
                                labelSizeCls,
                                sec.score >= 0 ? 'text-pos' : 'text-neg',
                              )}
                            >
                              {fmtSignedPp(sec.score, 1)}
                            </span>
                          </div>
                        </button>
                      )
                    })}
                  </div>
                  )
                })}
              </div>

              {/* Docked bottom telemetry footer updated in-place on hover/click preserving focus */}
              {activeFooterItem && (
                <div
                  data-testid="sector-treemap-footer"
                  className="flex flex-wrap items-center justify-between gap-2 border-t border-border pt-2.5 text-xs tabular-nums"
                >
                  <div className="flex min-w-0 flex-wrap items-center gap-x-2.5 gap-y-1">
                    <span className="font-mono font-semibold text-primary">{activeFooterItem.symbol}</span>
                    <span className="truncate text-secondary">{activeFooterItem.label}</span>
                    <span className="rounded border border-border bg-elevated px-1.5 py-0.5 text-xs text-muted">
                      {activeFooterItem.scopeTag}
                    </span>
                    <span className="font-mono text-muted">
                      1D{' '}
                      <strong className={cn(activeFooterItem.rel1d == null ? 'text-muted' : activeFooterItem.rel1d >= 0 ? 'text-pos' : 'text-neg')}>
                        {activeFooterItem.rel1d != null ? fmtSignedPp(activeFooterItem.rel1d, 1) : '—'}
                      </strong>
                    </span>
                    <span className="font-mono text-muted">
                      1W{' '}
                      <strong className={cn(activeFooterItem.rel1w == null ? 'text-muted' : activeFooterItem.rel1w >= 0 ? 'text-pos' : 'text-neg')}>
                        {activeFooterItem.rel1w != null ? fmtSignedPp(activeFooterItem.rel1w, 1) : '—'}
                      </strong>
                    </span>
                    <span className="font-mono text-muted">
                      1M{' '}
                      <strong className={cn(activeFooterItem.rel1m == null ? 'text-muted' : activeFooterItem.rel1m >= 0 ? 'text-pos' : 'text-neg')}>
                        {activeFooterItem.rel1m != null ? fmtSignedPp(activeFooterItem.rel1m, 1) : '—'}
                      </strong>
                    </span>
                  </div>
                  {activeFooterItem.isBasket ? (
                    <Link
                      to={`/market?tab=sectors&group=themes&symbol=${encodeURIComponent(activeFooterItem.symbol)}`}
                      className="inline-flex shrink-0 items-center gap-1 font-medium text-info hover:text-primary"
                    >
                      <span>查看主题</span>
                      <ArrowRight className="h-3 w-3" aria-hidden="true" />
                    </Link>
                  ) : (
                    <button
                      type="button"
                      onClick={() => onSelectEtf(activeFooterItem.symbol)}
                      className="inline-flex shrink-0 items-center gap-1 font-medium text-info hover:text-primary"
                    >
                      <span>标的速览</span>
                      <ArrowRight className="h-3 w-3" aria-hidden="true" />
                    </button>
                  )}
                </div>
              )}
            </>
          ) : (
            <div className="py-8 text-center text-xs text-muted">板块动量暂缺</div>
          )}
        </div>
      ) : (
        <div className="tb-porcelain flex flex-1 flex-col gap-3 p-3.5">
          <div className="flex flex-col gap-1.5" data-testid="sector-leaders-list">
            <h3 className="inline-flex items-center gap-1.5 text-xs font-medium tracking-[0.04em] text-pos">
              <TrendingUp className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <span>领涨板块 Top 3（{horizonLabel} vs SPY · pp）</span>
            </h3>
            {leaders.length > 0 ? (
              <ul className="divide-y divide-border border-t border-border">
                {leaders.map((sec) => (
                  <SectorRankRow
                    key={`lead-${sec.symbol}`}
                    sec={sec}
                    horizon={sectorHorizon}
                    maxAbs={maxAbsBars}
                    onSelectEtf={onSelectEtf}
                  />
                ))}
              </ul>
            ) : (
              <div className="border-t border-border py-2.5 text-xs text-muted">板块动量暂缺</div>
            )}
          </div>

          <hr className="tb-hairline" />

          <div className="flex flex-col gap-1.5" data-testid="sector-laggards-list">
            <h3 className="inline-flex items-center gap-1.5 text-xs font-medium tracking-[0.04em] text-neg">
              <TrendingDown className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <span>走弱板块 Top 3（{horizonLabel} vs SPY · pp）</span>
            </h3>
            {laggards.length > 0 ? (
              <ul className="divide-y divide-border border-t border-border">
                {laggards.map((sec) => (
                  <SectorRankRow
                    key={`lag-${sec.symbol}`}
                    sec={sec}
                    horizon={sectorHorizon}
                    maxAbs={maxAbsBars}
                    onSelectEtf={onSelectEtf}
                  />
                ))}
              </ul>
            ) : (
              <div className="border-t border-border py-2.5 text-xs text-muted">板块动量暂缺</div>
            )}
          </div>
        </div>
      )}
    </div>
    </DraggableContextBlock>
  )
}
