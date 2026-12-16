import { useQuery } from '@tanstack/react-query'
import { Activity, Layers } from 'lucide-react'
import { useId, useMemo, useState } from 'react'
import {
  type CrossAssetLedoitWolfSummary,
  type CrossAssetPcaSummary,
  type CrossAssetVolSeriesItem,
  crossAssetProfileQuery,
  type VolRegimeLabel,
} from '@/api/queries'
import { CHART_COLORS, darkCorrCellStyle } from '@/components/charts/chartTheme'
import { ResponsiveSvgChart, type SvgTooltipState } from '@/components/charts/ResponsiveSvgChart'
import { WarRoomSvgDefs } from '@/components/charts/warRoomSvg'
import { KpiMetric, MethodologyPopover, Section, Segmented, StatusBadge, type StatusBadgeTone } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { cn } from '@/lib/utils'
import { fmtFixed, fmtPct, isNum } from '@/pages/market/marketFormat'
import { ToggleChip } from '@/pages/market/marketUi'

type WindowChoice = '126' | '252' | '504'
const WINDOW_OPTIONS = [
  { value: '126', label: '126日' },
  { value: '252', label: '252日' },
  { value: '504', label: '504日' },
] as const
const CORE_12 = new Set(['SPY', 'QQQ', 'IWM', 'TLT', 'IEF', 'HYG', 'LQD', 'GLD', 'USO', 'UUP', 'EFA', 'EEM'])
const CLASS_LABELS: Record<string, string> = {
  us_equities: '美股宽基',
  sectors: '美股板块',
  treasuries: '美债利率',
  credit: '信用利差',
  gold_metals: '黄金贵金属',
  commodities_fx: '大宗与外汇',
  intl_equities: '国际权益',
}
const REGIME_BADGE: Record<VolRegimeLabel, { shortLabel: string; tone: StatusBadgeTone }> = {
  low_vol: { shortLabel: '低波', tone: 'info' },
  normal_vol: { shortLabel: '常态', tone: 'pos' },
  high_vol: { shortLabel: '高波', tone: 'warn' },
  crisis: { shortLabel: '危机', tone: 'neg' },
  unknown: { shortLabel: '数据不足', tone: 'neutral' },
}
const RETURN_BASIS_ZH: Record<string, string> = {
  total_return: '含息总回报口径',
  price_return_only: '价格收益口径（不含分红）',
  log_return: '对数收益口径',
}
const labelClass = (k: string | undefined) => (k ? (CLASS_LABELS[k] ?? k) : '—')
const fmtProb = (v: number | null | undefined) => (isNum(v) ? `${(Math.max(0, Math.min(1, v)) * 100).toFixed(1)}%` : '—')

export function CrossAssetPcaPanel() {
  const [windowChoice, setWindowChoice] = useState<WindowChoice>('252')
  const windowNum = Number(windowChoice)
  const query = useQuery(crossAssetProfileQuery(windowNum))
  const data = query.data
  const hasAny = Boolean(data && (data.pca != null || data.ledoit_wolf != null || (data.vol_series?.length ?? 0) > 0))

  if (query.isPending) {
    return (
      <div role="status" aria-busy="true" aria-label="跨资产 PCA 加载中" className="tb-glass rounded-xl p-4 text-table text-secondary">
        正在加载跨资产 PCA、Ledoit-Wolf 相关性与因果波动率…
      </div>
    )
  }
  if (query.isError || !hasAny || !data) {
    return (
      <section aria-label="跨资产 PCA 与因果波动率" className="tb-glass flex flex-col gap-2.5 rounded-xl p-4 text-table">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span className="inline-flex items-center gap-2 font-semibold text-primary">
            <Layers className="h-4 w-4 text-muted" aria-hidden="true" />
            <span>跨资产 PCA、Ledoit-Wolf 相关性与因果波动率</span>
          </span>
          <Segmented ariaLabel="跨资产回看窗口" value={windowChoice} options={WINDOW_OPTIONS} onChange={setWindowChoice} size="xs" />
        </div>
        <p className="text-secondary">
          暂无跨资产量化画像数据（运行 CLI <code className="font-mono text-primary">tb math cross-asset --window {windowNum}</code> 后即可查看）。
        </p>
      </section>
    )
  }

  const { pca, ledoit_wolf: lw } = data
  const absFill = isNum(pca?.absorption_ratio) ? Math.max(0, Math.min(100, pca.absorption_ratio * 100)) : 0
  const returnBasisLabel = data.return_basis ? (RETURN_BASIS_ZH[data.return_basis] ?? '标准收益口径') : '标准收益口径'

  return (
    <Section
      ariaLabel="跨资产 PCA 与因果波动率"
      title="跨资产 PCA、Ledoit-Wolf 相关性与因果波动率"
      subtitle={`窗口 ${data.window}日 · 共 ${data.symbols.length} 只跨资产 ETF · 截至 ${data.as_of ?? '—'}`}
      actions={
        <div className="flex flex-wrap items-center gap-2">
          <MethodologyPopover
            label="口径"
            title="跨资产协方差收缩、PCA 谱分解与因果波动率口径"
            items={[
              {
                label: '收益计算口径',
                detail: returnBasisLabel,
              },
              {
                label: 'PCA 与 Kritzman 吸收率',
                detail: '有效独立赌注 (N_eff) 基于特征值 Shannon 熵与参与率倒数；Kritzman 吸收率衡量前 ceil(N/5) 主成分方差集中度。',
              },
              {
                label: 'Ledoit-Wolf 与因果波动',
                detail: 'Ledoit-Wolf 收缩压低样本协方差条件数 κ；EWMA / GARCH(1,1) 严格因果递推（≤ t-1）。',
              },
            ]}
          />
          <Segmented ariaLabel="跨资产回看窗口" value={windowChoice} options={WINDOW_OPTIONS} onChange={setWindowChoice} size="xs" />
        </div>
      }
      glass
    >
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <article aria-label="有效独立赌注" className="rounded-lg border border-border bg-canvas/85 p-3.5">
          <div className="flex items-center justify-between gap-2">
            <span className="text-xs text-secondary">有效独立赌注 (N_eff)</span>
            {isNum(pca?.n_signal_components) && <StatusBadge tone="info">MP 信号 {pca.n_signal_components}</StatusBadge>}
          </div>
          <KpiMetric
            label=""
            value={fmtFixed(pca?.n_eff_shannon, 2)}
            delta={<span className="text-xs text-muted">/ {isNum(pca?.n_assets) ? `${pca.n_assets} 资产` : '—'}</span>}
            meta={`参与率 PR = ${fmtFixed(pca?.n_eff_pr, 2)}`}
          />
        </article>
        <article aria-label="PC1 方差占比" className="rounded-lg border border-border bg-canvas/85 p-3.5">
          <div className="flex items-center justify-between gap-2">
            <span className="text-xs text-secondary">PC1 方差占比</span>
            {isNum(pca?.pc1_explained_pct) && pca.pc1_explained_pct >= 65 && <StatusBadge tone="warn">主因子聚焦</StatusBadge>}
          </div>
          <KpiMetric label="" value={fmtPct(pca?.pc1_explained_pct)} meta={`前 3 主成分累计 ${fmtPct(pca?.top3_explained_pct)}`} />
        </article>
        <article aria-label="Kritzman 吸收率" className="rounded-lg border border-border bg-canvas/85 p-3.5">
          <KpiMetric label="Kritzman 吸收率 (AR)" value={fmtProb(pca?.absorption_ratio)} />
          <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-elevated">
            <div className={cn('h-full rounded-full', absFill >= 80 ? 'bg-amber-400' : 'bg-sky-400')} style={{ width: `${absFill}%` }} />
          </div>
        </article>
        <article aria-label="Ledoit-Wolf 收缩与条件数" className="rounded-lg border border-border bg-canvas/85 p-3.5">
          <KpiMetric
            label="Ledoit-Wolf 收缩 δ 与条件数 κ"
            value={`δ = ${fmtFixed(lw?.shrinkage_delta, 3)}`}
            meta={`条件数 κ：${fmtFixed(lw?.cond_sample, 1)} → ${fmtFixed(lw?.cond_shrunk, 1)}`}
          />
        </article>
      </div>

      <PcaSpectrumBand pca={pca} assetClasses={data.asset_classes} />
      <LedoitWolfHeatmapCard ledoitWolf={lw} assetClasses={data.asset_classes} />

      <div className="space-y-3 border-t border-border pt-3">
        <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
          <h4 className="inline-flex items-center gap-1.5 text-table font-semibold text-primary">
            <Activity className="h-4 w-4 text-info" aria-hidden="true" />
            <span>跨资产因果 EWMA / GARCH(1,1) 波动率与波动损耗 (0.5σ²)</span>
          </h4>
          <span className="text-muted">实线 EWMA · 虚线 21日实现波动（悬停查看日期与数值）</span>
        </div>
        {data.vol_series.length === 0 ? (
          <p className="rounded-md border border-dashed border-border bg-canvas px-4 py-4 text-center text-xs text-muted">
            暂无跨资产基准波动率序列。
          </p>
        ) : (
          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
            {data.vol_series.map((item) => (
              <VolBenchmarkCard key={item.symbol} item={item} assetClass={data.asset_classes[item.symbol]} />
            ))}
          </div>
        )}
      </div>
    </Section>
  )
}

function PcaSpectrumBand({ pca, assetClasses }: { pca: CrossAssetPcaSummary | null; assetClasses: Record<string, string> }) {
  const { openQuickFact } = useQuickFact()
  const [hoveredIdx, setHoveredIdx] = useState<number | null>(null)

  const bars = useMemo(() => {
    const finite = (pca?.explained_variance_ratios ?? []).filter((v) => isNum(v) && v >= 0).slice(0, 12)
    return finite.reduce<Array<{ index: number; component: number; pct: number; cumPct: number }>>((acc, v, idx) => {
      const pct = v * 100
      const prev = idx > 0 ? acc[idx - 1]!.cumPct : 0
      acc.push({ index: idx, component: idx + 1, pct, cumPct: Math.min(100, prev + pct) })
      return acc
    }, [])
  }, [pca?.explained_variance_ratios])

  const loadingsByComp = useMemo(() => {
    const map = new Map<number, Array<{ symbol: string; value: number }>>()
    for (const item of pca?.top_loadings ?? []) {
      const comp = item.component ?? item.component_index
      if (!isNum(comp)) continue
      map.set(
        comp,
        Object.entries(item.loadings ?? {})
          .filter(([, val]) => isNum(val))
          .map(([symbol, value]) => ({ symbol, value }))
          .sort((a, b) => Math.abs(b.value) - Math.abs(a.value)),
      )
    }
    return map
  }, [pca?.top_loadings])

  const topThree = [1, 2, 3]
    .map((component) => {
      const entries = loadingsByComp.get(component) ?? []
      const bar = bars.find((b) => b.component === component)
      const meta = (pca?.top_loadings ?? []).find((it) => (it.component ?? it.component_index) === component)
      const pct = bar?.pct ?? (isNum(meta?.explained_variance_pct) ? meta.explained_variance_pct : null)
      return entries.length > 0 || bar != null ? { component, pct, entries } : null
    })
    .filter((x): x is NonNullable<typeof x> => x != null)

  const activeIdx = hoveredIdx != null && hoveredIdx < bars.length ? hoveredIdx : bars.length > 0 ? 0 : null
  const activeBar = activeIdx != null ? bars[activeIdx] : null
  const activeLoadings = activeBar ? (loadingsByComp.get(activeBar.component) ?? []) : []
  const signalCount = isNum(pca?.n_signal_components) ? pca.n_signal_components : null
  const barYMax = Math.min(100, Math.ceil(Math.max(25, ...bars.map((b) => b.pct)) / 10) * 10 + 5)

  return (
    <div className="grid items-stretch gap-3 lg:grid-cols-12">
      <div className="flex flex-col justify-between gap-2.5 rounded-lg border border-border bg-canvas/85 p-3.5 lg:col-span-7">
        <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
          <h4 className="text-table font-semibold text-primary">PCA 碎石图与累计解释方差</h4>
          <div className="flex items-center gap-3 text-secondary">
            <span className="inline-flex items-center gap-1.5"><span className="h-2.5 w-2.5 rounded-xs bg-sky-400" />{signalCount != null ? 'MP 信号因子' : '主成分方差'}</span>
            <span className="inline-flex items-center gap-1.5"><span className="h-0.5 w-3.5 bg-slate-200" />累计占比</span>
          </div>
        </div>
        <div role="status" aria-live="polite" data-testid="pca-scree-tooltip" className="flex flex-wrap items-center justify-between gap-2 rounded border border-border bg-surface px-3 py-1.5 text-xs tabular-nums">
          {activeBar ? (
            <>
              <span className="font-mono font-medium text-primary">PC{activeBar.component}：单项 {activeBar.pct.toFixed(1)}% · 累计 {activeBar.cumPct.toFixed(1)}%</span>
              {activeLoadings.length > 0 && <span className="font-mono text-secondary">主载荷：{activeLoadings.slice(0, 4).map((l) => `${l.symbol} ${l.value >= 0 ? '+' : ''}${l.value.toFixed(2)}`).join(' · ')}</span>}
            </>
          ) : <span className="text-muted">暂无有效 PCA 特征值分解结果</span>}
        </div>
        {bars.length > 0 ? (
          <ResponsiveSvgChart height={232} defaultWidth={620} minWidth={280} ariaLabel="PCA 碎石图与累计解释方差">
            {({ width, height }) => {
              const [padL, padR, padT, padB] = [44, 44, 18, 30]
              const plotW = Math.max(80, width - padL - padR)
              const plotH = Math.max(60, height - padT - padB)
              const colW = plotW / bars.length
              const barW = Math.min(38, Math.max(12, colW * 0.56))
              const toBarY = (p: number) => padT + ((barYMax - p) / (barYMax || 1)) * plotH
              const toCumY = (c: number) => padT + ((100 - c) / 100) * plotH
              const cumPoly = bars.map((b, i) => `${(padL + i * colW + colW / 2).toFixed(1)},${toCumY(b.cumPct).toFixed(1)}`).join(' ')
              return (
                <>
                  {[0, 0.5, 1].map((t) => {
                    const y = padT + t * plotH
                    return (
                      <g key={t}>
                        <line x1={padL} x2={width - padR} y1={y} y2={y} stroke={CHART_COLORS.gridHorz} strokeWidth="1" />
                        <text x={padL - 8} y={y + 4} textAnchor="end" fontSize="12" fill={CHART_COLORS.axisText}>{(barYMax * (1 - t)).toFixed(0)}%</text>
                        <text x={width - padR + 8} y={y + 4} textAnchor="start" fontSize="12" fill={CHART_COLORS.axisText}>{(100 * (1 - t)).toFixed(0)}%</text>
                      </g>
                    )
                  })}
                  {bars.map((bar, idx) => {
                    const cx = padL + idx * colW + colW / 2
                    const yTop = toBarY(bar.pct)
                    const isSignal = signalCount != null ? idx < signalCount : idx === 0
                    const active = activeIdx === idx
                    return (
                      <g key={bar.component} tabIndex={0} role="button" aria-label={`PC${bar.component} 解释方差 ${bar.pct.toFixed(1)}% 累计 ${bar.cumPct.toFixed(1)}%`} data-pc={bar.component} onMouseEnter={() => setHoveredIdx(idx)} onFocus={() => setHoveredIdx(idx)} onClick={() => setHoveredIdx(idx)} className="cursor-pointer outline-none">
                        <rect x={padL + idx * colW} y={padT} width={colW} height={plotH} fill={active ? 'rgba(56, 189, 248, 0.08)' : 'transparent'} />
                        <rect x={cx - barW / 2} y={yTop} width={barW} height={Math.max(2, padT + plotH - yTop)} rx={3} fill={isSignal ? '#38BDF8' : '#4B586E'} fillOpacity={active ? 1 : 0.85} stroke={active ? '#E6EDF3' : 'none'} strokeWidth={active ? 1.2 : 0} />
                        <text x={cx} y={height - 8} textAnchor="middle" fontSize="12" fill={active ? CHART_COLORS.primaryText : CHART_COLORS.axisText}>PC{bar.component}</text>
                      </g>
                    )
                  })}
                  {bars.length >= 2 && <polyline data-series="cumulative" points={cumPoly} fill="none" stroke={CHART_COLORS.primaryText} strokeWidth="2" strokeLinejoin="round" />}
                  {bars.map((bar, idx) => (
                    <circle key={`d-${bar.component}`} cx={padL + idx * colW + colW / 2} cy={toCumY(bar.cumPct)} r={activeIdx === idx ? 4.5 : 3} fill={CHART_COLORS.primaryText} stroke={CHART_COLORS.canvas} strokeWidth="1.2" pointerEvents="none" />
                  ))}
                </>
              )
            }}
          </ResponsiveSvgChart>
        ) : <div className="flex h-52 items-center justify-center text-xs text-muted">有效资产不足，暂无法绘制 PCA 碎石图</div>}
      </div>

      <div role="region" aria-label="主成分载荷拆解" className="flex flex-col gap-2.5 rounded-lg border border-border bg-canvas/85 p-3.5 lg:col-span-5">
        <div className="flex items-center justify-between gap-2 text-xs">
          <h4 className="text-table font-semibold text-primary">PC1 / PC2 / PC3 主载荷拆解</h4>
          <span className="text-muted">蓝正载荷 · 琥珀负载荷</span>
        </div>
        {topThree.length > 0 ? (
          <div className="flex flex-1 flex-col justify-between gap-2.5">
            {topThree.map((comp) => {
              const compIdx = bars.findIndex((b) => b.component === comp.component)
              const topEntries = comp.entries.slice(0, 4)
              const maxAbs = Math.max(0.25, ...topEntries.map((e) => Math.abs(e.value)))
              return (
                <div
                  key={comp.component}
                  onMouseEnter={() => { if (compIdx >= 0) setHoveredIdx(compIdx) }}
                  onClick={() => { if (compIdx >= 0) setHoveredIdx(compIdx) }}
                  className={cn('rounded-md border bg-surface px-3 py-2 text-xs tabular-nums transition-colors', compIdx >= 0 && 'cursor-pointer', activeBar?.component === comp.component ? 'border-sky-400/60 ring-1 ring-sky-400/30' : 'border-border')}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-mono text-table font-semibold text-primary">PC{comp.component}</span>
                    <span className="font-mono text-secondary">解释方差 {fmtPct(comp.pct)}</span>
                  </div>
                  {topEntries.length > 0 ? (
                    <div className="mt-2 grid grid-cols-2 gap-x-4 gap-y-1.5">
                      {topEntries.map((e) => {
                        const pos = e.value >= 0
                        return (
                          <div key={e.symbol} title={`${e.symbol} (${labelClass(assetClasses[e.symbol])}): ${pos ? '+' : ''}${e.value.toFixed(3)}`}>
                            <div className="flex items-baseline justify-between font-mono text-xs">
                              <button type="button" onClick={(ev) => { ev.stopPropagation(); openQuickFact(e.symbol) }} className="font-medium text-primary hover:text-info hover:underline">{e.symbol}</button>
                              <span className={pos ? 'text-info' : 'text-warn'}>{pos ? '+' : ''}{e.value.toFixed(2)}</span>
                            </div>
                            <div className="mt-0.5 h-1.5 w-full overflow-hidden rounded-full bg-elevated">
                              <div className={cn('h-full rounded-full', pos ? 'bg-sky-400/85' : 'bg-amber-400/85')} style={{ width: `${Math.max(10, Math.min(100, Math.round((Math.abs(e.value) / maxAbs) * 100)))}%` }} />
                            </div>
                          </div>
                        )
                      })}
                    </div>
                  ) : <div className="mt-1 text-muted">暂无主成分载荷明细</div>}
                </div>
              )
            })}
          </div>
        ) : <div className="flex flex-1 items-center justify-center text-xs text-muted">暂无主成分资产载荷拆解数据</div>}
      </div>
    </div>
  )
}

function LedoitWolfHeatmapCard({ ledoitWolf, assetClasses }: { ledoitWolf: CrossAssetLedoitWolfSummary | null; assetClasses: Record<string, string> }) {
  const { openQuickFact } = useQuickFact()
  const [hovered, setHovered] = useState<{ row: number; col: number } | null>(null)
  const [showFull, setShowFull] = useState(false)

  const rawCount = ledoitWolf?.symbols?.length ?? 0
  const canCompact = rawCount > 12
  const { symbols, matrix } = useMemo(() => {
    const syms = ledoitWolf?.symbols ?? []
    const mat = ledoitWolf?.corr_matrix ?? []
    if (syms.length <= 12 || showFull) return { symbols: syms, matrix: mat }
    const idx = syms.map((s, i) => (CORE_12.has(s) ? i : -1)).filter((i) => i >= 0)
    const chosen = idx.length >= 4 ? idx : syms.slice(0, 12).map((_, i) => i)
    return { symbols: chosen.map((i) => syms[i]!), matrix: chosen.map((r) => chosen.map((c) => mat[r]?.[c] ?? null)) }
  }, [ledoitWolf?.corr_matrix, ledoitWolf?.symbols, showFull])

  const hasMatrix = symbols.length >= 2 && matrix.length === symbols.length
  const validHover = hasMatrix && hovered && hovered.row < symbols.length && hovered.col < symbols.length ? hovered : null
  const activePair = hasMatrix ? { a: symbols[validHover?.row ?? 0]!, b: symbols[validHover?.col ?? 1]!, rho: matrix[validHover?.row ?? 0]?.[validHover?.col ?? 1] } : null

  return (
    <div role="region" aria-label="Ledoit-Wolf 收缩相关系数矩阵" className="flex flex-col gap-2.5 rounded-lg border border-border bg-canvas/85 p-3.5">
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <div className="flex flex-wrap items-center gap-2">
          <h4 className="text-table font-semibold text-primary">Ledoit-Wolf 收缩相关性热力矩阵</h4>
          {canCompact && <ToggleChip active={showFull} onClick={() => { setShowFull((v) => !v); setHovered(null) }}>{showFull ? '切换核心 12 资产' : `展开全部 ${rawCount} 资产`}</ToggleChip>}
        </div>
        <div className="flex items-center gap-2 text-muted tabular-nums">
          <span>-1.0</span>
          <span aria-hidden="true" className="inline-block h-2.5 w-20 rounded-xs border border-border" style={{ background: 'linear-gradient(90deg, #0284C7 0%, #161B22 50%, #E11D48 100%)' }} />
          <span>+1.0</span>
        </div>
      </div>

      <div role="status" aria-live="polite" data-testid="lw-corr-tooltip" className="flex flex-wrap items-center justify-between gap-2 rounded border border-border bg-surface px-3 py-1.5 text-xs tabular-nums">
        {activePair ? (
          <>
            <span className="font-mono font-medium text-primary">{activePair.a} × {activePair.b}：ρ = {fmtFixed(activePair.rho, 3, true)}</span>
            <span className="text-secondary">{labelClass(assetClasses[activePair.a])} vs {labelClass(assetClasses[activePair.b])}</span>
          </>
        ) : <span className="text-muted">暂无 Ledoit-Wolf 收缩相关性矩阵</span>}
      </div>

      {hasMatrix ? (
        <div className="overflow-x-auto">
          <table style={{ minWidth: `${48 + symbols.length * 38}px` }} className="w-full table-fixed border-separate border-spacing-[2px] text-center font-mono text-xs tabular-nums">
            <thead>
              <tr>
                <th className="sticky left-0 z-10 w-12 bg-canvas py-1" />
                {symbols.map((sym) => (
                  <th key={sym} className="px-0.5 py-1 font-medium text-secondary whitespace-nowrap">
                    <button type="button" onClick={() => openQuickFact(sym)} title={`打开 ${sym} 标的速览`} className="hover:text-info">{sym}</button>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {symbols.map((rowSym, rIdx) => (
                <tr key={rowSym}>
                  <th scope="row" className="sticky left-0 z-10 w-12 bg-canvas pr-1.5 text-left font-medium text-primary whitespace-nowrap">
                    <button type="button" onClick={() => openQuickFact(rowSym)} title={`打开 ${rowSym} 标的速览`} className="hover:text-info">{rowSym}</button>
                  </th>
                  {symbols.map((colSym, cIdx) => {
                    const rho = matrix[rIdx]?.[cIdx]
                    const diag = rIdx === cIdx
                    return (
                      <td key={`${rowSym}-${colSym}`} className="p-0">
                        <button
                          type="button"
                          onMouseEnter={() => setHovered({ row: rIdx, col: cIdx })}
                          onFocus={() => setHovered({ row: rIdx, col: cIdx })}
                          onClick={() => setHovered({ row: rIdx, col: cIdx })}
                          aria-label={`${rowSym} 与 ${colSym} 相关系数 ${fmtFixed(rho, 3, true)}`}
                          title={`${rowSym} × ${colSym}: ρ = ${fmtFixed(rho, 3, true)}`}
                          style={darkCorrCellStyle(rho, diag)}
                          className={cn('flex h-7 w-full min-w-[36px] items-center justify-center rounded-xs border border-transparent text-xs leading-none', validHover?.row === rIdx && validHover?.col === cIdx && 'ring-1 ring-sky-400')}
                        >
                          {diag ? '1.00' : fmtFixed(rho, 2)}
                        </button>
                      </td>
                    )
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : <div className="flex h-40 items-center justify-center text-xs text-muted">有效资产不足，暂无法构建 Ledoit-Wolf 相关系数矩阵</div>}
    </div>
  )
}

function VolBenchmarkCard({ item, assetClass }: { item: CrossAssetVolSeriesItem; assetClass?: string }) {
  const uid = useId().replace(/:/g, '')
  const { openQuickFact } = useQuickFact()
  const [tooltip, setTooltip] = useState<SvgTooltipState | null>(null)
  const [hoverIdx, setHoverIdx] = useState<number | null>(null)

  const regime = REGIME_BADGE[item.regime_label] ?? REGIME_BADGE.unknown
  const valid = item.recent_points.filter((p) => isNum(p.ewma_vol_pct) || isNum(p.realized_21d_pct))
  const allVals = valid.flatMap((p) => [p.ewma_vol_pct, p.realized_21d_pct]).filter(isNum)
  const minVal = allVals.length ? Math.min(...allVals) : 0
  const maxVal = allVals.length ? Math.max(...allVals) : 10
  const span = Math.max(1, maxVal - minVal)
  const firstDate = valid[0]?.date?.slice(5, 10) ?? ''
  const lastDate = valid[valid.length - 1]?.date?.slice(5, 10) ?? ''

  return (
    <article aria-label={`${item.symbol} 因果波动率`} className="tb-glass flex flex-col justify-between gap-2.5 rounded-xl p-3.5 tabular-nums">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <button type="button" onClick={() => openQuickFact(item.symbol)} title={`打开 ${item.symbol} 标的速览`} className="font-mono text-table font-semibold text-primary hover:text-info hover:underline">{item.symbol}</button>
          {assetClass && <span className="text-xs text-muted">{labelClass(assetClass)}</span>}
        </div>
        <StatusBadge tone={regime.tone}>{regime.shortLabel}</StatusBadge>
      </div>
      <dl className="grid grid-cols-2 gap-x-3 gap-y-1.5 text-xs">
        <div><dt className="text-muted">EWMA 波动</dt><dd className="font-mono text-table font-semibold text-info">{fmtPct(item.ewma_vol_pct)}</dd></div>
        <div><dt className="text-muted">GARCH(1,1)</dt><dd className="font-mono text-table font-semibold text-primary">{fmtPct(item.garch_vol_pct)}</dd></div>
        <div><dt className="text-muted">年化实现</dt><dd className="font-mono text-secondary">{fmtPct(item.ann_vol_pct)}</dd></div>
        <div><dt className="text-muted">波动损耗 (0.5σ²)</dt><dd className="font-mono text-warn">{fmtPct(item.vol_drag_pct, 2)}</dd></div>
      </dl>
      {valid.length >= 2 ? (
        <div className="rounded-md border border-border bg-canvas/85 px-1 py-1">
          <ResponsiveSvgChart height={134} defaultWidth={260} minWidth={160} ariaLabel={`${item.symbol} 近期 EWMA 与 21日实现波动走势`} tooltip={tooltip}>
            {({ width, height }) => {
              const [padL, padR, padT, padB] = [42, 10, 14, 24]
              const plotW = Math.max(40, width - padL - padR)
              const plotH = Math.max(30, height - padT - padB)
              const toX = (i: number) => padL + (plotW / (valid.length - 1)) * i
              const toY = (v: number) => padT + ((maxVal - v) / span) * plotH
              const poly = (fn: (p: (typeof valid)[number]) => number | null | undefined) =>
                valid.map((p, i) => { const v = fn(p); return isNum(v) ? `${toX(i).toFixed(1)},${toY(v).toFixed(1)}` : null }).filter(Boolean)
              const rv = poly((p) => p.realized_21d_pct)
              const ewma = poly((p) => p.ewma_vol_pct)
              const activePt = hoverIdx != null ? valid[hoverIdx] : null
              const activeX = hoverIdx != null ? toX(hoverIdx) : null
              return (
                <>
                  <WarRoomSvgDefs prefix={uid} />
                  {[0, 0.5, 1].map((t) => {
                    const y = padT + t * plotH
                    return (
                      <g key={t}>
                        <line x1={padL} x2={width - padR} y1={y} y2={y} stroke={CHART_COLORS.gridHorz} strokeWidth="1" />
                        {t !== 0.5 && <text x={padL - 6} y={y + 4} textAnchor="end" fontSize="12" fill={CHART_COLORS.axisText}>{(maxVal - t * span).toFixed(0)}%</text>}
                      </g>
                    )
                  })}
                  {firstDate && <text x={padL} y={height - 5} textAnchor="start" fontSize="12" fill={CHART_COLORS.axisText}>{firstDate}</text>}
                  {lastDate && <text x={width - padR} y={height - 5} textAnchor="end" fontSize="12" fill={CHART_COLORS.axisText}>{lastDate}</text>}
                  {rv.length >= 2 && <polyline points={rv.join(' ')} fill="none" stroke="#94A3B8" strokeWidth="1.4" strokeDasharray="3 2" />}
                  {ewma.length >= 2 && <polyline points={ewma.join(' ')} fill="none" stroke={CHART_COLORS.info} strokeWidth="2" filter={`url(#${uid}-glow-cyan)`} />}
                  {activePt && activeX != null && (
                    <>
                      <line x1={activeX} x2={activeX} y1={padT} y2={padT + plotH} stroke={CHART_COLORS.crosshair} strokeDasharray="2 2" />
                      {isNum(activePt.ewma_vol_pct) && <circle cx={activeX} cy={toY(activePt.ewma_vol_pct)} r="3.5" fill={CHART_COLORS.info} stroke={CHART_COLORS.canvas} strokeWidth="1.2" />}
                    </>
                  )}
                  <rect
                    x={padL}
                    y={padT}
                    width={plotW}
                    height={plotH}
                    fill="transparent"
                    className="cursor-crosshair"
                    onMouseMove={(e) => {
                      const rect = e.currentTarget.getBoundingClientRect()
                      const ratio = Math.max(0, Math.min(1, (e.clientX - rect.left) / Math.max(1, rect.width)))
                      const idx = Math.round(ratio * (valid.length - 1))
                      const pt = valid[idx]
                      if (!pt) return
                      setHoverIdx(idx)
                      setTooltip({
                        x: toX(idx),
                        y: isNum(pt.ewma_vol_pct) ? toY(pt.ewma_vol_pct) : padT + plotH / 2,
                        content: (
                          <div className="space-y-0.5 font-mono">
                            <div className="font-semibold text-primary">{pt.date}</div>
                            <div className="text-info">EWMA：{fmtPct(pt.ewma_vol_pct)}</div>
                            <div className="text-secondary">21d 实现：{fmtPct(pt.realized_21d_pct)}</div>
                          </div>
                        ),
                      })
                    }}
                    onMouseLeave={() => {
                      setHoverIdx(null)
                      setTooltip(null)
                    }}
                  />
                </>
              )
            }}
          </ResponsiveSvgChart>
        </div>
      ) : (
        <div className="flex h-[134px] items-center justify-center rounded border border-dashed border-border bg-canvas/70 text-xs text-muted">
          暂无近期波动轨迹
        </div>
      )}
    </article>
  )
}
