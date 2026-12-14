import { useQuery } from '@tanstack/react-query'
import { Activity, Layers } from 'lucide-react'
import { useMemo, useState } from 'react'
import {
  type CrossAssetLedoitWolfSummary,
  type CrossAssetPcaSummary,
  type CrossAssetVolSeriesItem,
  crossAssetProfileQuery,
} from '@/api/queries'
import { ResponsiveSvgChart } from '@/components/charts/ResponsiveSvgChart'
import { CHART_COLORS, darkCorrCellStyle } from '@/components/charts/chartTheme'
import { MethodNote, Segmented } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { cn } from '@/lib/utils'
import {
  fmtFiniteFixed,
  fmtFinitePct,
  fmtProbPct,
  formatAssetClassLabel,
  isFiniteNum,
  VOL_REGIME_META,
} from '@/pages/quant/v4QuantFormat'

type WindowChoice = '126' | '252' | '504'

const WINDOW_OPTIONS: ReadonlyArray<{ value: WindowChoice; label: string }> = [
  { value: '126', label: '126日' },
  { value: '252', label: '252日' },
  { value: '504', label: '504日' },
]

export function CrossAssetPcaPanel() {
  const [windowChoice, setWindowChoice] = useState<WindowChoice>('252')
  const windowNum = Number(windowChoice)
  const query = useQuery(crossAssetProfileQuery(windowNum))

  const data = query.data
  const hasAnyData = Boolean(
    data && (data.pca != null || data.ledoit_wolf != null || (data.vol_series && data.vol_series.length > 0)),
  )

  if (query.isPending) {
    return (
      <div
        role="status"
        aria-busy="true"
        aria-label="跨资产 PCA 加载中"
        className="rounded-lg border border-border bg-surface p-3.5 text-xs text-muted-foreground"
      >
        <div className="flex items-center justify-between gap-2">
          <span className="font-semibold text-foreground">跨资产 PCA、Ledoit-Wolf 相关性与因果波动率</span>
          <span className="text-[11px]">加载中…</span>
        </div>
        <div className="mt-2.5 grid grid-cols-2 gap-2 lg:grid-cols-4">
          <div className="h-16 rounded border border-border bg-inset" />
          <div className="h-16 rounded border border-border bg-inset" />
          <div className="h-16 rounded border border-border bg-inset" />
          <div className="h-16 rounded border border-border bg-inset" />
        </div>
      </div>
    )
  }

  if (query.isError || !hasAnyData || !data) {
    return (
      <section
        aria-label="跨资产 PCA 与因果波动率"
        className="flex flex-col gap-2 rounded-lg border border-dashed border-border bg-surface p-4 text-xs"
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-1.5 font-semibold text-foreground">
            <Layers className="h-3.5 w-3.5 text-muted-foreground" aria-hidden="true" />
            <span>跨资产 PCA、Ledoit-Wolf 相关性与因果波动率</span>
          </div>
          <Segmented
            ariaLabel="跨资产回看窗口"
            value={windowChoice}
            options={WINDOW_OPTIONS}
            onChange={setWindowChoice}
            size="xs"
          />
        </div>
        <p className="text-muted-foreground">
          暂无跨资产量化画像数据（可能因 v4 数学端点未就绪或公共跨资产 ETF 历史窗口不足）。
        </p>
        <p className="font-mono text-[11px] text-slate-400">
          只读看板 · 运行 CLI: tb math cross-asset --window {windowNum}
        </p>
      </section>
    )
  }

  const pca = data.pca
  const lw = data.ledoit_wolf
  const absPctText = fmtProbPct(pca?.absorption_ratio, 1)
  const absFillPct = isFiniteNum(pca?.absorption_ratio)
    ? Math.max(0, Math.min(100, pca.absorption_ratio * 100))
    : 0
  const highConcentration = isFiniteNum(pca?.pc1_explained_pct) && pca.pc1_explained_pct >= 65

  return (
    <section
      aria-label="跨资产 PCA 与因果波动率"
      className="flex flex-col gap-3 rounded-lg border border-border bg-surface p-3.5 text-xs"
    >
      {/* Header Bar */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border pb-2">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="flex items-center gap-1.5 text-sm font-semibold text-foreground">
            <Layers className="h-4 w-4 text-info" aria-hidden="true" />
            <span>跨资产 PCA、Ledoit-Wolf 相关性与因果波动率</span>
          </h3>
          <span className="rounded border border-border bg-inset px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground tabular-nums">
            窗口 {data.window}日 · {data.symbols.length} 资产 · 截至 {data.as_of ?? '—'}
          </span>
          {data.return_basis && (
            <span className="rounded border border-border bg-elevated px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
              {data.return_basis}
            </span>
          )}
          <MethodNote label="口径" title="跨资产协方差收缩、PCA 谱分解与因果波动率口径">
            <div className="space-y-1.5">
              <p>
                <strong>有效独立赌注 (N_eff)</strong>：基于相关性矩阵特征值占比计算 Shannon 指数熵{' '}
                <code className="font-mono">exp(-Σ pᵢ ln pᵢ)</code> 与参与率倒数{' '}
                <code className="font-mono">1 / Σ pᵢ²</code>，衡量跨资产实际分散度。
              </p>
              <p>
                <strong>Kritzman 吸收率</strong>：前 <code className="font-mono">ceil(N/5)</code>{' '}
                主成分吸收的总方差比例；读数越高表示跨资产协方差结构越紧凑（纯描述性事实指标）。
              </p>
              <p>
                <strong>Ledoit-Wolf 收缩</strong>：以解析最优收缩系数 δ 将样本协方差向常相关目标收缩，显著压低条件数 κ，缓解有限样本相关性噪声。
              </p>
              <p>
                <strong>因果波动率与波动损耗 (0.5σ²)</strong>：EWMA 与 GARCH(1,1) 仅使用历史已实现收益因果递推，无前视泄漏；波动损耗刻画几何复利相对算术均值的方差衰减。
              </p>
            </div>
          </MethodNote>
        </div>

        <div className="flex items-center gap-1.5">
          <span className="text-[11px] text-muted-foreground">回看窗口</span>
          <Segmented
            ariaLabel="跨资产回看窗口"
            value={windowChoice}
            options={WINDOW_OPTIONS}
            onChange={setWindowChoice}
            size="xs"
          />
        </div>
      </div>

      {/* Headline 4-Card KPI Strip */}
      <div className="grid grid-cols-2 gap-2 lg:grid-cols-4 tabular-nums">
        <article aria-label="有效独立赌注" className="rounded-md border border-border bg-inset p-2.5">
          <div className="flex items-center justify-between gap-1 text-[11px] text-muted-foreground">
            <span>有效独立赌注 (N_eff)</span>
            {isFiniteNum(pca?.n_signal_components) && (
              <span className="rounded border border-sky-500/28 bg-sky-500/14 px-1.5 py-0 text-[10px] font-medium text-sky-300">
                MP 信号 {pca.n_signal_components}
              </span>
            )}
          </div>
          <div className="mt-1 flex items-baseline gap-1.5">
            <span className="font-mono text-base font-semibold text-foreground">
              {fmtFiniteFixed(pca?.n_eff_shannon, 2)}
            </span>
            <span className="text-[11px] text-muted-foreground">
              Shannon / {isFiniteNum(pca?.n_assets) ? `${pca.n_assets} 资产` : '—'}
            </span>
          </div>
          <div className="mt-0.5 font-mono text-[10px] text-muted-foreground">
            参与率 PR = {fmtFiniteFixed(pca?.n_eff_pr, 2)}
          </div>
        </article>

        <article aria-label="PC1 方差占比" className="rounded-md border border-border bg-inset p-2.5">
          <div className="flex items-center justify-between gap-1 text-[11px] text-muted-foreground">
            <span>PC1 方差占比</span>
            {highConcentration && (
              <span className="rounded border border-amber-500/28 bg-amber-500/14 px-1.5 py-0 text-[10px] font-medium text-amber-300">
                主因子聚焦
              </span>
            )}
          </div>
          <div className="mt-1 font-mono text-base font-semibold text-foreground">
            {fmtFinitePct(pca?.pc1_explained_pct, 1)}
          </div>
          <div className="mt-0.5 font-mono text-[10px] text-muted-foreground">
            前 3 主成分累计 {fmtFinitePct(pca?.top3_explained_pct, 1)}
          </div>
        </article>

        <article aria-label="Kritzman 吸收率" className="rounded-md border border-border bg-inset p-2.5">
          <div className="text-[11px] text-muted-foreground">Kritzman 吸收率 (AR)</div>
          <div className="mt-1 font-mono text-base font-semibold text-foreground">{absPctText}</div>
          <div className="mt-1 h-1.5 w-full overflow-hidden rounded-full bg-elevated">
            <div
              className={cn(
                'h-full rounded-full transition-all',
                absFillPct >= 80 ? 'bg-amber-400' : 'bg-sky-400',
              )}
              style={{ width: `${absFillPct}%` }}
            />
          </div>
        </article>

        <article aria-label="Ledoit-Wolf 收缩与条件数" className="rounded-md border border-border bg-inset p-2.5">
          <div className="text-[11px] text-muted-foreground">Ledoit-Wolf 收缩 δ 与条件数 κ</div>
          <div className="mt-1 flex items-baseline gap-2">
            <span className="font-mono text-base font-semibold text-foreground">
              δ = {fmtFiniteFixed(lw?.shrinkage_delta, 3)}
            </span>
          </div>
          <div className="mt-0.5 font-mono text-[10px] text-muted-foreground">
            条件数 κ：{fmtFiniteFixed(lw?.cond_sample, 1)} → {fmtFiniteFixed(lw?.cond_shrunk, 1)}
          </div>
        </article>
      </div>

      {/* Band 1 (Full Width): PCA Scree (7 cols) + PC1–PC3 Top Loadings Breakdown (5 cols) */}
      <PcaSpectrumBand pca={pca} assetClasses={data.asset_classes} />

      {/* Band 2 (Full Width): Ledoit-Wolf Shrunk Correlation Heatmap (zero clipping on 19×19 at 1280px & 1440px) */}
      <LedoitWolfHeatmapCard ledoitWolf={lw} assetClasses={data.asset_classes} />

      {/* Causal EWMA / GARCH(1,1) Volatility & Vol-Drag Cards */}
      <div className="space-y-2 border-t border-border pt-2.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h4 className="flex items-center gap-1.5 text-xs font-semibold text-foreground">
            <Activity className="h-3.5 w-3.5 text-info" aria-hidden="true" />
            <span>跨资产因果 EWMA / GARCH(1,1) 波动率与波动损耗 (0.5σ²)</span>
          </h4>
          <span className="text-[10px] text-muted-foreground">
            实线 EWMA · 虚线 21日实现波动（严格因果 ≤ t-1 分期）
          </span>
        </div>

        {data.vol_series.length === 0 ? (
          <p className="rounded border border-dashed border-border bg-inset px-3 py-4 text-center text-[11px] text-muted-foreground">
            暂无跨资产基准波动率序列。
          </p>
        ) : (
          <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-4">
            {data.vol_series.map((item) => (
              <VolBenchmarkCard
                key={item.symbol}
                item={item}
                assetClass={data.asset_classes[item.symbol]}
              />
            ))}
          </div>
        )}
      </div>
    </section>
  )
}

function PcaSpectrumBand({
  pca,
  assetClasses,
}: {
  pca: CrossAssetPcaSummary | null
  assetClasses: Record<string, string>
}) {
  const { openQuickFact } = useQuickFact()
  const [hoveredIdx, setHoveredIdx] = useState<number | null>(null)

  const bars = useMemo(() => {
    const raw = pca?.explained_variance_ratios ?? []
    const finite = raw.filter((v) => isFiniteNum(v) && v >= 0).slice(0, 12)
    const out: Array<{ index: number; component: number; pct: number; cumPct: number }> = []
    let cumulative = 0
    for (let idx = 0; idx < finite.length; idx += 1) {
      const pct = finite[idx]! * 100
      cumulative = Math.min(100, cumulative + pct)
      out.push({
        index: idx,
        component: idx + 1,
        pct,
        cumPct: cumulative,
      })
    }
    return out
  }, [pca?.explained_variance_ratios])

  const topLoadingsByComp = useMemo(() => {
    const map = new Map<number, Array<{ symbol: string; value: number }>>()
    for (const item of pca?.top_loadings ?? []) {
      const comp = item.component ?? item.component_index
      if (comp == null || !Number.isFinite(comp)) continue
      const entries = Object.entries(item.loadings ?? {})
        .filter(([, val]) => isFiniteNum(val))
        .map(([symbol, value]) => ({ symbol, value }))
        .sort((a, b) => Math.abs(b.value) - Math.abs(a.value))
      map.set(comp, entries)
    }
    return map
  }, [pca?.top_loadings])

  const topThreeComponents = useMemo(() => {
    const list: Array<{
      component: number
      pct: number | null
      entries: Array<{ symbol: string; value: number }>
    }> = []
    for (const comp of [1, 2, 3]) {
      const entries = topLoadingsByComp.get(comp) ?? []
      const bar = bars.find((b) => b.component === comp)
      const itemMeta = (pca?.top_loadings ?? []).find(
        (it) => (it.component ?? it.component_index) === comp,
      )
      const pct =
        bar?.pct ??
        (isFiniteNum(itemMeta?.explained_variance_pct) ? itemMeta.explained_variance_pct : null)
      if (entries.length > 0 || bar != null) {
        list.push({ component: comp, pct, entries })
      }
    }
    return list
  }, [bars, pca?.top_loadings, topLoadingsByComp])

  const activeIdx = hoveredIdx != null && hoveredIdx < bars.length ? hoveredIdx : bars.length > 0 ? 0 : null
  const activeBar = activeIdx != null ? bars[activeIdx] : null
  const activeLoadings = activeBar ? topLoadingsByComp.get(activeBar.component) ?? [] : []
  const signalCount = isFiniteNum(pca?.n_signal_components) ? pca.n_signal_components : null

  const maxBarPct = Math.max(25, ...bars.map((b) => b.pct))
  const barYMax = Math.min(100, Math.ceil(maxBarPct / 10) * 10 + 5)

  return (
    <div className="grid items-stretch gap-3 lg:grid-cols-12">
      {/* Left (7 cols): Full-Bleed ResponsiveSvgChart PCA Scree */}
      <div className="flex flex-col justify-between gap-2 rounded-lg border border-border bg-inset/60 p-3 lg:col-span-7">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h4 className="text-xs font-semibold text-foreground">PCA 碎石图与累计解释方差</h4>
            <p className="text-[10px] text-muted-foreground">
              悬停或聚焦主成分柱查看单项/累计方差及主载荷
            </p>
          </div>
          <div className="flex items-center gap-2.5 text-[10px] text-muted-foreground">
            <span className="inline-flex items-center gap-1 whitespace-nowrap">
              <span className="inline-block h-2.5 w-2.5 rounded-xs bg-sky-400" />
              {signalCount != null ? 'MP 信号因子' : '主成分方差'}
            </span>
            <span className="inline-flex items-center gap-1 whitespace-nowrap">
              <span className="inline-block h-0.5 w-3.5 bg-slate-200" />
              累计占比
            </span>
          </div>
        </div>

        {/* Deterministic Hover / Focus Readout Bar */}
        <div
          role="status"
          aria-live="polite"
          data-testid="pca-scree-tooltip"
          className="flex flex-wrap items-center justify-between gap-2 rounded border border-border bg-surface px-2.5 py-1.5 text-[11px] tabular-nums"
        >
          {activeBar ? (
            <>
              <span className="font-mono font-medium text-foreground whitespace-nowrap">
                PC{activeBar.component}：单项 {activeBar.pct.toFixed(1)}% · 累计 {activeBar.cumPct.toFixed(1)}%
              </span>
              {activeLoadings.length > 0 && (
                <span className="font-mono text-[10px] text-slate-300">
                  主载荷：
                  {activeLoadings
                    .slice(0, 4)
                    .map((l) => `${l.symbol} ${l.value >= 0 ? '+' : ''}${l.value.toFixed(2)}`)
                    .join(' · ')}
                </span>
              )}
            </>
          ) : (
            <span className="text-muted-foreground">暂无有效 PCA 特征值分解结果</span>
          )}
        </div>

        {bars.length > 0 ? (
          <div className="rounded-md border border-border bg-inset px-1 py-1">
            <ResponsiveSvgChart
              height={210}
              defaultWidth={620}
              minWidth={280}
              ariaLabel="PCA 碎石图与累计解释方差"
            >
              {({ width, height }) => {
                const padL = 38
                const padR = 38
                const padT = 18
                const padB = 26
                const plotW = Math.max(80, width - padL - padR)
                const plotH = Math.max(60, height - padT - padB)
                const colW = plotW / bars.length
                const barW = Math.min(38, Math.max(10, colW * 0.56))
                const toBarY = (pct: number) => padT + ((barYMax - pct) / (barYMax || 1)) * plotH
                const toCumY = (cumPct: number) => padT + ((100 - cumPct) / 100) * plotH
                const cumPolyline = bars
                  .map((b, idx) => {
                    const cx = padL + idx * colW + colW / 2
                    return `${cx.toFixed(1)},${toCumY(b.cumPct).toFixed(1)}`
                  })
                  .join(' ')

                return (
                  <>
                    {[0, 0.5, 1].map((t) => {
                      const y = padT + t * plotH
                      const leftVal = barYMax * (1 - t)
                      const rightVal = 100 * (1 - t)
                      return (
                        <g key={t}>
                          <line
                            x1={padL}
                            x2={width - padR}
                            y1={y}
                            y2={y}
                            stroke={CHART_COLORS.gridHorz}
                            strokeWidth="1"
                          />
                          <text x={padL - 6} y={y + 3} textAnchor="end" fontSize="9.5" fill={CHART_COLORS.axisText}>
                            {leftVal.toFixed(0)}%
                          </text>
                          <text
                            x={width - padR + 6}
                            y={y + 3}
                            textAnchor="start"
                            fontSize="9.5"
                            fill={CHART_COLORS.axisText}
                          >
                            {rightVal.toFixed(0)}%
                          </text>
                        </g>
                      )
                    })}

                    {bars.map((bar, idx) => {
                      const cx = padL + idx * colW + colW / 2
                      const x = cx - barW / 2
                      const yTop = toBarY(bar.pct)
                      const h = Math.max(2, padT + plotH - yTop)
                      const isSignal = signalCount != null ? idx < signalCount : idx === 0
                      const isHovered = activeIdx === idx
                      return (
                        <g
                          key={bar.component}
                          tabIndex={0}
                          role="button"
                          aria-label={`PC${bar.component} 解释方差 ${bar.pct.toFixed(1)}% 累计 ${bar.cumPct.toFixed(1)}%`}
                          data-pc={bar.component}
                          onMouseEnter={() => setHoveredIdx(idx)}
                          onFocus={() => setHoveredIdx(idx)}
                          onClick={() => setHoveredIdx(idx)}
                          className="cursor-pointer outline-none"
                        >
                          <rect
                            x={padL + idx * colW}
                            y={padT}
                            width={colW}
                            height={plotH}
                            fill={isHovered ? 'rgba(56, 189, 248, 0.08)' : 'transparent'}
                          />
                          <rect
                            x={x}
                            y={yTop}
                            width={barW}
                            height={h}
                            rx={2.5}
                            fill={isSignal ? '#38BDF8' : '#4B586E'}
                            fillOpacity={isHovered ? 1 : 0.85}
                            stroke={isHovered ? '#E6EDF7' : 'none'}
                            strokeWidth={isHovered ? 1.2 : 0}
                          />
                          <text
                            x={cx}
                            y={height - 7}
                            textAnchor="middle"
                            fontSize="9.5"
                            fill={isHovered ? CHART_COLORS.primaryText : CHART_COLORS.labelText}
                          >
                            PC{bar.component}
                          </text>
                        </g>
                      )
                    })}

                    {bars.length >= 2 && (
                      <polyline
                        data-series="cumulative"
                        points={cumPolyline}
                        fill="none"
                        stroke={CHART_COLORS.primaryText}
                        strokeWidth="2"
                        strokeLinejoin="round"
                      />
                    )}
                    {bars.map((bar, idx) => {
                      const cx = padL + idx * colW + colW / 2
                      const cy = toCumY(bar.cumPct)
                      const isHovered = activeIdx === idx
                      return (
                        <circle
                          key={`dot-${bar.component}`}
                          cx={cx}
                          cy={cy}
                          r={isHovered ? 4 : 2.8}
                          fill={CHART_COLORS.primaryText}
                          stroke={CHART_COLORS.inset}
                          strokeWidth="1.2"
                          pointerEvents="none"
                        />
                      )
                    })}
                  </>
                )
              }}
            </ResponsiveSvgChart>
          </div>
        ) : (
          <div className="flex h-52 items-center justify-center rounded border border-dashed border-border bg-inset text-[11px] text-muted-foreground">
            有效资产不足，暂无法绘制 PCA 碎石图
          </div>
        )}
      </div>

      {/* Right (5 cols): PC1 / PC2 / PC3 Top Loadings Breakdown */}
      <div
        role="region"
        aria-label="主成分载荷拆解"
        className="flex flex-col gap-2 rounded-lg border border-border bg-inset/60 p-3 lg:col-span-5"
      >
        <div className="flex items-center justify-between gap-2">
          <div>
            <h4 className="text-xs font-semibold text-foreground">PC1 / PC2 / PC3 主载荷拆解</h4>
            <p className="text-[10px] text-muted-foreground">
              按绝对载荷排序，点击主成分联动碎石图，点击代码看速览
            </p>
          </div>
          <div className="flex items-center gap-2 text-[10px] text-muted-foreground">
            <span className="inline-flex items-center gap-1 whitespace-nowrap">
              <span className="inline-block h-2 w-2 rounded-xs bg-sky-400" />
              正载荷
            </span>
            <span className="inline-flex items-center gap-1 whitespace-nowrap">
              <span className="inline-block h-2 w-2 rounded-xs bg-amber-400" />
              负载荷
            </span>
          </div>
        </div>

        {topThreeComponents.length > 0 ? (
          <div className="flex flex-1 flex-col justify-between gap-2">
            {topThreeComponents.map((comp) => {
              const isFocused = activeBar?.component === comp.component
              const compIdx = bars.findIndex((b) => b.component === comp.component)
              const topEntries = comp.entries.slice(0, 5)
              const maxAbs = Math.max(0.25, ...topEntries.map((e) => Math.abs(e.value)))
              return (
                <div
                  key={comp.component}
                  onMouseEnter={() => {
                    if (compIdx >= 0) setHoveredIdx(compIdx)
                  }}
                  onClick={() => {
                    if (compIdx >= 0) setHoveredIdx(compIdx)
                  }}
                  className={cn(
                    'rounded-md border bg-surface px-2.5 py-1.5 transition-colors tabular-nums',
                    compIdx >= 0 && 'cursor-pointer',
                    isFocused ? 'border-sky-400/60 ring-1 ring-sky-400/30' : 'border-border',
                  )}
                >
                  <div className="flex items-center justify-between gap-2 text-[11px]">
                    <span className="font-mono font-semibold text-foreground">PC{comp.component}</span>
                    <span className="font-mono text-[10px] text-muted-foreground whitespace-nowrap">
                      解释方差 {isFiniteNum(comp.pct) ? `${comp.pct.toFixed(1)}%` : '—'}
                    </span>
                  </div>
                  {topEntries.length > 0 ? (
                    <div className="mt-1 grid grid-cols-5 gap-1.5">
                      {topEntries.map((entry) => {
                        const pctW = Math.min(100, Math.round((Math.abs(entry.value) / maxAbs) * 100))
                        const pos = entry.value >= 0
                        const acLabel = assetClasses[entry.symbol]
                          ? formatAssetClassLabel(assetClasses[entry.symbol]!)
                          : ''
                        return (
                          <div
                            key={entry.symbol}
                            title={`${entry.symbol}${acLabel ? ` (${acLabel})` : ''}: ${pos ? '+' : ''}${entry.value.toFixed(3)}`}
                            className="flex flex-col gap-0.5"
                          >
                            <div className="flex items-baseline justify-between gap-0.5 font-mono text-[10px]">
                              <button
                                type="button"
                                onClick={(e) => {
                                  e.stopPropagation()
                                  openQuickFact(entry.symbol)
                                }}
                                className="font-medium text-foreground underline-offset-2 hover:text-info hover:underline"
                              >
                                {entry.symbol}
                              </button>
                              <span className={cn('text-[9px]', pos ? 'text-sky-300' : 'text-amber-300')}>
                                {pos ? '+' : ''}
                                {entry.value.toFixed(2)}
                              </span>
                            </div>
                            <div className="h-1.5 w-full overflow-hidden rounded-full bg-elevated">
                              <div
                                className={cn('h-full rounded-full', pos ? 'bg-sky-400/85' : 'bg-amber-400/85')}
                                style={{ width: `${Math.max(10, pctW)}%` }}
                              />
                            </div>
                          </div>
                        )
                      })}
                    </div>
                  ) : (
                    <div className="mt-1 text-[10px] text-muted-foreground">暂无该主成分资产载荷明细</div>
                  )}
                </div>
              )
            })}
          </div>
        ) : (
          <div className="flex flex-1 items-center justify-center rounded border border-dashed border-border bg-inset p-4 text-[11px] text-muted-foreground">
            暂无主成分资产载荷拆解数据
          </div>
        )}
      </div>
    </div>
  )
}

function LedoitWolfHeatmapCard({
  ledoitWolf,
  assetClasses,
}: {
  ledoitWolf: CrossAssetLedoitWolfSummary | null
  assetClasses: Record<string, string>
}) {
  const { openQuickFact } = useQuickFact()
  const [hoveredCell, setHoveredCell] = useState<{ row: number; col: number } | null>(null)
  const symbols = ledoitWolf?.symbols ?? []
  const matrix = ledoitWolf?.corr_matrix ?? []
  const hasMatrix = symbols.length >= 2 && matrix.length === symbols.length

  const validHover =
    hasMatrix &&
    hoveredCell != null &&
    hoveredCell.row >= 0 &&
    hoveredCell.col >= 0 &&
    hoveredCell.row < symbols.length &&
    hoveredCell.col < symbols.length
      ? hoveredCell
      : null

  const activePair =
    hasMatrix && validHover
      ? {
          a: symbols[validHover.row]!,
          b: symbols[validHover.col]!,
          rho: matrix[validHover.row]?.[validHover.col],
        }
      : hasMatrix
        ? {
            a: symbols[0]!,
            b: symbols[1]!,
            rho: matrix[0]?.[1],
          }
        : null

  return (
    <div
      role="region"
      aria-label="Ledoit-Wolf 收缩相关系数矩阵"
      className="flex flex-col gap-2 rounded-lg border border-border bg-inset/60 p-3"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h4 className="text-xs font-semibold text-foreground">Ledoit-Wolf 收缩相关性热力矩阵</h4>
          <p className="text-[10px] text-muted-foreground">
            红正相关 / 蓝负相关，悬停格查看精确收缩相关系数 ρ，点击行/列标的打开速览
          </p>
        </div>
        <div className="flex items-center gap-1 text-[10px] text-muted-foreground tabular-nums">
          <span>-1.0</span>
          <span
            aria-hidden="true"
            className="inline-block h-2.5 w-16 rounded-xs border border-border"
            style={{
              background: 'linear-gradient(90deg, #0284C7 0%, #121721 50%, #E11D48 100%)',
            }}
          />
          <span>+1.0</span>
        </div>
      </div>

      {/* Hover Readout Strip */}
      <div
        role="status"
        aria-live="polite"
        data-testid="lw-corr-tooltip"
        className="flex flex-wrap items-center justify-between gap-2 rounded border border-border bg-surface px-2.5 py-1.5 text-[11px] tabular-nums"
      >
        {activePair ? (
          <>
            <span className="font-mono font-medium text-foreground">
              {activePair.a} × {activePair.b}：ρ = {fmtFiniteFixed(activePair.rho, 3, true)}
            </span>
            <span className="text-[10px] text-muted-foreground">
              {assetClasses[activePair.a] ? formatAssetClassLabel(assetClasses[activePair.a]!) : '—'} vs{' '}
              {assetClasses[activePair.b] ? formatAssetClassLabel(assetClasses[activePair.b]!) : '—'}
            </span>
          </>
        ) : (
          <span className="text-muted-foreground">暂无 Ledoit-Wolf 收缩相关性矩阵</span>
        )}
      </div>

      {hasMatrix ? (
        <div className="overflow-x-auto">
          <table
            style={{ minWidth: `${48 + symbols.length * 38}px` }}
            className="w-full table-fixed border-separate border-spacing-[2px] text-center font-mono text-[10px] tabular-nums"
          >
            <thead>
              <tr>
                <th className="sticky left-0 z-10 w-11 bg-inset px-0.5 py-0.5 text-left font-normal text-muted-foreground" />
                {symbols.map((sym) => (
                  <th
                    key={sym}
                    className="px-0.5 py-0.5 font-medium text-muted-foreground whitespace-nowrap"
                  >
                    <button
                      type="button"
                      onClick={() => openQuickFact(sym)}
                      title={`打开 ${sym} 标的速览`}
                      className="transition-colors hover:text-info"
                    >
                      {sym}
                    </button>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {symbols.map((rowSym, rIdx) => (
                <tr key={rowSym}>
                  <th
                    scope="row"
                    className="sticky left-0 z-10 w-11 bg-inset pr-1 text-left font-medium text-foreground whitespace-nowrap"
                  >
                    <button
                      type="button"
                      onClick={() => openQuickFact(rowSym)}
                      title={`打开 ${rowSym} 标的速览`}
                      className="transition-colors hover:text-info"
                    >
                      {rowSym}
                    </button>
                  </th>
                  {symbols.map((colSym, cIdx) => {
                    const rho = matrix[rIdx]?.[cIdx]
                    const isDiag = rIdx === cIdx
                    const cellStyle = darkCorrCellStyle(rho, isDiag)
                    const isFocused = validHover?.row === rIdx && validHover?.col === cIdx
                    const displayVal = isDiag ? '1.00' : fmtFiniteFixed(rho, 2)
                    return (
                      <td key={`${rowSym}-${colSym}`} className="p-0">
                        <button
                          type="button"
                          onMouseEnter={() => setHoveredCell({ row: rIdx, col: cIdx })}
                          onFocus={() => setHoveredCell({ row: rIdx, col: cIdx })}
                          onClick={() => setHoveredCell({ row: rIdx, col: cIdx })}
                          aria-label={`${rowSym} 与 ${colSym} 相关系数 ${fmtFiniteFixed(rho, 3, true)}`}
                          title={`${rowSym} × ${colSym}: ρ = ${fmtFiniteFixed(rho, 3, true)}`}
                          style={cellStyle}
                          className={cn(
                            'flex h-6 w-full min-w-[34px] items-center justify-center rounded-xs border border-transparent text-[10px] leading-none transition-shadow',
                            isFocused && 'ring-1 ring-sky-400',
                          )}
                        >
                          {displayVal}
                        </button>
                      </td>
                    )
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <div className="flex h-44 items-center justify-center rounded border border-dashed border-border bg-inset text-[11px] text-muted-foreground">
          有效资产不足，暂无法构建 Ledoit-Wolf 相关系数矩阵
        </div>
      )}
    </div>
  )
}

function VolBenchmarkCard({
  item,
  assetClass,
}: {
  item: CrossAssetVolSeriesItem
  assetClass?: string
}) {
  const { openQuickFact } = useQuickFact()
  const regime = VOL_REGIME_META[item.regime_label] ?? VOL_REGIME_META.unknown

  return (
    <article
      aria-label={`${item.symbol} 因果波动率`}
      className="flex flex-col justify-between gap-2 rounded-lg border border-border bg-inset p-2.5 tabular-nums"
    >
      <div className="flex items-center justify-between gap-1.5">
        <div className="flex items-center gap-1.5">
          <button
            type="button"
            onClick={() => openQuickFact(item.symbol)}
            title={`打开 ${item.symbol} 标的速览`}
            className="font-mono text-xs font-semibold text-foreground underline-offset-2 transition-colors hover:text-info hover:underline"
          >
            {item.symbol}
          </button>
          {assetClass && (
            <span className="rounded bg-elevated px-1 py-0 text-[9px] text-muted-foreground">
              {formatAssetClassLabel(assetClass)}
            </span>
          )}
        </div>
        <span className={cn('rounded border px-1.5 py-0 text-[10px] font-medium', regime.chip)}>
          {regime.shortLabel}
        </span>
      </div>

      <dl className="grid grid-cols-2 gap-x-2 gap-y-1 text-[11px]">
        <div>
          <dt className="text-[10px] text-muted-foreground">EWMA 波动</dt>
          <dd className="font-mono font-semibold text-sky-300">{fmtFinitePct(item.ewma_vol_pct, 1)}</dd>
        </div>
        <div>
          <dt className="text-[10px] text-muted-foreground">GARCH(1,1)</dt>
          <dd className="font-mono font-semibold text-foreground">{fmtFinitePct(item.garch_vol_pct, 1)}</dd>
        </div>
        <div>
          <dt className="text-[10px] text-muted-foreground">年化实现</dt>
          <dd className="font-mono text-slate-300">{fmtFinitePct(item.ann_vol_pct, 1)}</dd>
        </div>
        <div>
          <dt className="text-[10px] text-muted-foreground">波动损耗 (0.5σ²)</dt>
          <dd className="font-mono text-warn">{fmtFinitePct(item.vol_drag_pct, 2)}</dd>
        </div>
      </dl>

      <VolTrajectoryChart symbol={item.symbol} points={item.recent_points} />
    </article>
  )
}

function VolTrajectoryChart({
  symbol,
  points,
}: {
  symbol: string
  points: CrossAssetVolSeriesItem['recent_points']
}) {
  const valid = points.filter((p) => isFiniteNum(p.ewma_vol_pct) || isFiniteNum(p.realized_21d_pct))
  if (valid.length < 2) {
    return (
      <div className="flex h-[84px] items-center justify-center rounded border border-dashed border-border bg-surface text-[10px] text-muted-foreground">
        暂无近期波动轨迹
      </div>
    )
  }

  const allVals: number[] = []
  for (const p of valid) {
    if (isFiniteNum(p.ewma_vol_pct)) allVals.push(p.ewma_vol_pct)
    if (isFiniteNum(p.realized_21d_pct)) allVals.push(p.realized_21d_pct)
  }
  const minVal = Math.min(...allVals)
  const maxVal = Math.max(...allVals)
  const span = Math.max(1, maxVal - minVal)

  return (
    <div className="rounded border border-border bg-surface px-1 py-0.5">
      <ResponsiveSvgChart
        height={84}
        defaultWidth={240}
        minWidth={140}
        ariaLabel={`${symbol} 近期 EWMA 与 21日实现波动走势`}
      >
        {({ width, height }) => {
          const padL = 28
          const padR = 6
          const padT = 8
          const padB = 8
          const plotW = Math.max(40, width - padL - padR)
          const plotH = Math.max(20, height - padT - padB)
          const stepX = plotW / (valid.length - 1)
          const toX = (idx: number) => padL + idx * stepX
          const toY = (v: number) => padT + ((maxVal - v) / span) * plotH

          const ewmaCoords = valid
            .map((p, idx) =>
              isFiniteNum(p.ewma_vol_pct) ? `${toX(idx).toFixed(1)},${toY(p.ewma_vol_pct).toFixed(1)}` : null,
            )
            .filter((s): s is string => s != null)
          const rvCoords = valid
            .map((p, idx) =>
              isFiniteNum(p.realized_21d_pct)
                ? `${toX(idx).toFixed(1)},${toY(p.realized_21d_pct).toFixed(1)}`
                : null,
            )
            .filter((s): s is string => s != null)

          return (
            <>
              {[0, 0.5, 1].map((t) => {
                const y = padT + t * plotH
                const val = maxVal - t * span
                return (
                  <g key={t}>
                    <line
                      x1={padL}
                      x2={width - padR}
                      y1={y}
                      y2={y}
                      stroke={CHART_COLORS.gridHorz}
                      strokeWidth="0.75"
                    />
                    {t !== 0.5 && (
                      <text x={padL - 4} y={y + 3} textAnchor="end" fontSize="8.5" fill={CHART_COLORS.axisText}>
                        {val.toFixed(0)}%
                      </text>
                    )}
                  </g>
                )
              })}
              {rvCoords.length >= 2 && (
                <polyline
                  points={rvCoords.join(' ')}
                  fill="none"
                  stroke="#94A3B8"
                  strokeWidth="1.2"
                  strokeDasharray="3 2"
                />
              )}
              {ewmaCoords.length >= 2 && (
                <polyline
                  points={ewmaCoords.join(' ')}
                  fill="none"
                  stroke="#38BDF8"
                  strokeWidth="1.75"
                />
              )}
            </>
          )
        }}
      </ResponsiveSvgChart>
    </div>
  )
}
