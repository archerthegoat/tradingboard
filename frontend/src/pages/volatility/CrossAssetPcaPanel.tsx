import { useQuery } from '@tanstack/react-query'
import { Layers } from 'lucide-react'
import { useMemo, useState } from 'react'
import {
  type CrossAssetLedoitWolfSummary,
  type CrossAssetPcaSummary,
  crossAssetProfileQuery,
  type PcaVerdictModel,
} from '@/api/queries'
import { useReportAiContext } from '@/components/AiWorkspaceContext'
import { CHART_COLORS, darkCorrCellStyle } from '@/components/charts/chartTheme'
import { ResponsiveSvgChart } from '@/components/charts/ResponsiveSvgChart'
import { KpiMetric, MethodologyPopover, Segmented, StatusBadge, type StatusBadgeTone } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { TelemetryPlate } from '@/components/TelemetryPlate'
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
const RETURN_BASIS_ZH: Record<string, string> = {
  total_return: '含息总回报口径',
  price_return_only: '价格收益口径（不含分红）',
  log_return: '对数收益口径',
}

const PCA_EXPLAINER: readonly string[] = [
  '有效独立赌注（N_eff）衡量跨资产组合实际存在多少个独立风险源；数值越低说明各类资产趋同共振，分散保护减弱。',
  'Kritzman 吸收率（AR ≥ 80%）与 PC1 占比（≥ 65%）越高，说明市场被单一宏观因子主导（常见于通胀冲击或流动性紧缩）。',
  'SPY↔TLT 相关系数体检股债传统对冲是否有效：负相关代表美债能缓冲股市下跌，正相关则提示股债同向风险。',
]

const VERDICT_STYLE: Record<
  PcaVerdictModel['verdict_level'],
  { badge: string; tone: StatusBadgeTone; banner: string; dot: string }
> = {
  red: {
    badge: '高度共振',
    tone: 'neg',
    banner: 'border-rose-500/35 bg-rose-500/10',
    dot: 'bg-rose-400',
  },
  amber: {
    badge: '温和集中',
    tone: 'warn',
    banner: 'border-amber-500/35 bg-amber-500/10',
    dot: 'bg-amber-400',
  },
  green: {
    badge: '结构分散',
    tone: 'pos',
    banner: 'border-emerald-500/35 bg-emerald-500/10',
    dot: 'bg-emerald-400',
  },
}

const labelClass = (k: string | undefined) => (k ? (CLASS_LABELS[k] ?? k) : '—')
const fmtProb = (v: number | null | undefined) => (isNum(v) ? `${(Math.max(0, Math.min(1, v)) * 100).toFixed(1)}%` : '—')

function extractPairCorr(lw: CrossAssetLedoitWolfSummary | null, a: string, b: string): number | null {
  if (!lw?.symbols?.length || !lw.corr_matrix?.length) return null
  const ia = lw.symbols.findIndex((s) => s.toUpperCase() === a)
  const ib = lw.symbols.findIndex((s) => s.toUpperCase() === b)
  if (ia < 0 || ib < 0) return null
  const val = lw.corr_matrix[ia]?.[ib]
  return isNum(val) ? val : null
}

function resolvePcaVerdict(
  explicit: PcaVerdictModel | null | undefined,
  pca: CrossAssetPcaSummary | null,
  lw: CrossAssetLedoitWolfSummary | null,
): PcaVerdictModel {
  const fallbackCorr = extractPairCorr(lw, 'SPY', 'TLT')
  const spyTltCorr = isNum(explicit?.spy_tlt_corr) ? explicit.spy_tlt_corr : fallbackCorr
  const fallbackHedgeLabel =
    spyTltCorr == null
      ? '暂无 SPY↔TLT 样本'
      : spyTltCorr <= -0.2
        ? '对冲有效（负相关）'
        : spyTltCorr >= 0.2
          ? '股债同向风险（正相关）'
          : '对冲弱化（近零相关）'

  if (explicit?.verdict_headline?.trim()) {
    return {
      verdict_level: explicit.verdict_level,
      verdict_headline: explicit.verdict_headline.trim(),
      spy_tlt_corr: spyTltCorr,
      spy_tlt_hedge_label: explicit.spy_tlt_hedge_label?.trim() || fallbackHedgeLabel,
    }
  }

  const ar = pca?.absorption_ratio
  const pc1 = pca?.pc1_explained_pct
  const neff = pca?.n_eff_shannon
  if ((isNum(ar) && ar >= 0.8) || (isNum(pc1) && pc1 >= 65)) {
    return {
      verdict_level: 'red',
      verdict_headline: '跨资产高度共振：系统性单因子主导波动，常规分散保护显著减弱',
      spy_tlt_corr: spyTltCorr,
      spy_tlt_hedge_label: fallbackHedgeLabel,
    }
  }
  if ((isNum(ar) && ar >= 0.7) || (isNum(pc1) && pc1 >= 50) || (isNum(neff) && neff <= 3.0)) {
    return {
      verdict_level: 'amber',
      verdict_headline: '跨资产相关性温和抬升：主因子解释度偏高，留意同向联动放大',
      spy_tlt_corr: spyTltCorr,
      spy_tlt_hedge_label: fallbackHedgeLabel,
    }
  }
  return {
    verdict_level: 'green',
    verdict_headline: '跨资产结构保持分散：多独立因子驱动，常规跨资产分散机制正常',
    spy_tlt_corr: spyTltCorr,
    spy_tlt_hedge_label: fallbackHedgeLabel,
  }
}

function hedgeBadgeTone(corr: number | null | undefined): StatusBadgeTone {
  if (!isNum(corr)) return 'neutral'
  if (corr <= -0.2) return 'pos'
  if (corr >= 0.2) return 'neg'
  return 'warn'
}

export function CrossAssetPcaPanel() {
  const [windowChoice, setWindowChoice] = useState<WindowChoice>('252')
  const windowNum = Number(windowChoice)
  const query = useQuery(crossAssetProfileQuery(windowNum))

  useReportAiContext({
    page: 'market',
    subTab: 'cross_asset:pca',
    timeRange: `${windowChoice}D`,
  })

  const data = query.data
  const hasAny = Boolean(data && (data.pca != null || data.ledoit_wolf != null))

  if (query.isPending) {
    return (
      <div role="status" aria-busy="true" aria-label="跨资产 PCA 加载中" className="tb-plate p-4 text-table text-secondary">
        正在加载跨资产 PCA 与 Ledoit-Wolf 相关性矩阵…
      </div>
    )
  }
  if (query.isError || !hasAny || !data) {
    return (
      <section aria-label="跨资产 PCA 与因果波动率" className="tb-plate flex flex-col gap-2.5 p-4 text-table">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span className="inline-flex items-center gap-2 font-semibold text-primary">
            <Layers className="h-4 w-4 text-muted" aria-hidden="true" />
            <span>跨资产 PCA 与 Ledoit-Wolf 相关性结构</span>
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
  const verdict = resolvePcaVerdict(data.pca_verdict, pca, lw)
  const verdictUi = VERDICT_STYLE[verdict.verdict_level]
  const hedgeTone = hedgeBadgeTone(verdict.spy_tlt_corr)

  return (
    <TelemetryPlate
      ariaLabel="跨资产 PCA 与因果波动率"
      title="跨资产 PCA 与 Ledoit-Wolf 相关性结构"
      subtitle={`窗口 ${data.window}日 · 共 ${data.symbols.length} 只跨资产 ETF · 截至 ${data.as_of ?? '—'}`}
      verdictTone={verdictUi.tone}
      stressed={verdict.verdict_level === 'red'}
      explainerTitle="跨资产 PCA 与相关性 · 怎么看"
      explainerSteps={PCA_EXPLAINER}
      chartFocus={{
        chartId: 'cross-asset-pca',
        title: '跨资产 PCA 与 Ledoit-Wolf 相关性结构',
        summaryMetrics: {
          window: data.window,
          n_eff_shannon: pca?.n_eff_shannon ?? null,
          pc1_explained_pct: pca?.pc1_explained_pct ?? null,
          absorption_ratio: pca?.absorption_ratio ?? null,
          spy_tlt_corr: verdict.spy_tlt_corr ?? null,
        },
      }}
      actions={
        <div className="flex flex-wrap items-center gap-2">
          <MethodologyPopover
            label="口径"
            title="跨资产 PCA 谱分解与 Ledoit-Wolf 收缩口径"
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
                label: 'Ledoit-Wolf 收缩与条件数',
                detail: `收缩强度 δ = ${fmtFixed(lw?.shrinkage_delta, 3)} · 条件数 κ：${fmtFixed(lw?.cond_sample, 1)} → ${fmtFixed(lw?.cond_shrunk, 1)}（压低样本协方差噪声特征值，稳定相关系数矩阵）。`,
              },
            ]}
          />
          <Segmented ariaLabel="跨资产回看窗口" value={windowChoice} options={WINDOW_OPTIONS} onChange={setWindowChoice} size="xs" />
        </div>
      }
    >
      <div className="flex flex-col gap-4">
        <div
          role="status"
          aria-label="跨资产 PCA 情绪判词"
          data-verdict-level={verdict.verdict_level}
          className={cn('flex flex-wrap items-center justify-between gap-3 rounded-lg border px-4 py-3', verdictUi.banner)}
        >
          <div className="flex min-w-0 flex-wrap items-center gap-2.5">
            <StatusBadge tone={verdictUi.tone}>
              <span className={cn('h-1.5 w-1.5 rounded-full', verdictUi.dot)} aria-hidden="true" />
              <span>{verdictUi.badge}</span>
            </StatusBadge>
            <p className="text-table font-semibold text-primary">{verdict.verdict_headline}</p>
          </div>

          <div
            aria-label="SPY与TLT股债对冲体检"
            className="inline-flex shrink-0 flex-wrap items-center gap-2 rounded-md border border-border-strong bg-canvas/85 px-3 py-1.5 text-xs tabular-nums"
          >
            <span className="font-mono font-semibold text-primary">
              SPY↔TLT ρ = {fmtFixed(verdict.spy_tlt_corr, 2, true)}
            </span>
            <StatusBadge tone={hedgeTone}>{verdict.spy_tlt_hedge_label ?? '—'}</StatusBadge>
          </div>
        </div>

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <article aria-label="有效独立赌注" className="tb-plate-hairline p-3.5">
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
          <article aria-label="PC1 方差占比" className="tb-plate-hairline p-3.5">
            <div className="flex items-center justify-between gap-2">
              <span className="text-xs text-secondary">PC1 方差占比</span>
              {isNum(pca?.pc1_explained_pct) && pca.pc1_explained_pct >= 65 && <StatusBadge tone="warn">主因子聚焦</StatusBadge>}
            </div>
            <KpiMetric label="" value={fmtPct(pca?.pc1_explained_pct)} meta={`前 3 主成分累计 ${fmtPct(pca?.top3_explained_pct)}`} />
          </article>
          <article aria-label="Kritzman 吸收率" className="tb-plate-hairline p-3.5">
            <KpiMetric label="Kritzman 吸收率 (AR)" value={fmtProb(pca?.absorption_ratio)} />
            <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-elevated">
              <div className={cn('h-full rounded-full', absFill >= 80 ? 'bg-amber-400' : 'bg-sky-400')} style={{ width: `${absFill}%` }} />
            </div>
          </article>
        </div>

        <PcaSpectrumBand pca={pca} assetClasses={data.asset_classes} />
        <LedoitWolfHeatmapCard ledoitWolf={lw} assetClasses={data.asset_classes} />
      </div>
    </TelemetryPlate>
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
      <div className="tb-plate-hairline flex flex-col justify-between gap-2.5 p-3.5 lg:col-span-7">
        <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
          <h4 className="text-table font-semibold text-primary">PCA 碎石图与累计解释方差</h4>
          <div className="flex items-center gap-3 text-secondary">
            <span className="inline-flex items-center gap-1.5"><span className="h-2.5 w-2.5 rounded-xs bg-sky-400" />{signalCount != null ? 'MP 信号因子' : '主成分方差'}</span>
            <span className="inline-flex items-center gap-1.5"><span className="h-0.5 w-3.5 bg-slate-200" />累计占比</span>
          </div>
        </div>
        <div role="status" aria-live="polite" data-testid="pca-scree-tooltip" className="flex flex-wrap items-center justify-between gap-2 rounded border border-border bg-canvas/85 px-3 py-1.5 text-xs tabular-nums">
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

      <div role="region" aria-label="主成分载荷拆解" className="tb-plate-hairline flex flex-col gap-2.5 p-3.5 lg:col-span-5">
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
                  className={cn('rounded-md border bg-canvas/80 px-3 py-2 text-xs tabular-nums transition-colors', compIdx >= 0 && 'cursor-pointer', activeBar?.component === comp.component ? 'border-sky-400/60 ring-1 ring-sky-400/30' : 'border-border')}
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
    <div role="region" aria-label="Ledoit-Wolf 收缩相关系数矩阵" className="tb-plate-hairline flex flex-col gap-2.5 p-3.5">
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <div className="flex flex-wrap items-center gap-2">
          <h4 className="text-table font-semibold text-primary">Ledoit-Wolf 收缩相关性热力矩阵</h4>
          {canCompact && <ToggleChip active={showFull} onClick={() => { setShowFull((v) => !v); setHovered(null) }}>{showFull ? '切换核心 12 资产' : `展开全部 ${rawCount} 资产`}</ToggleChip>}
        </div>
        <div className="flex items-center gap-2 text-muted tabular-nums">
          <span>-1.0</span>
          <span aria-hidden="true" className="inline-block h-2.5 w-20 rounded-xs border border-border" style={{ background: 'linear-gradient(90deg, #0284C7 0%, #F8FAFC 50%, #E11D48 100%)' }} />
          <span>+1.0</span>
        </div>
      </div>

      <div role="status" aria-live="polite" data-testid="lw-corr-tooltip" className="flex flex-wrap items-center justify-between gap-2 rounded border border-border bg-canvas/85 px-3 py-1.5 text-xs tabular-nums">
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
