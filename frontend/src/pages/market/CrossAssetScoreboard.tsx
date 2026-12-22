import { useQuery } from '@tanstack/react-query'
import { Activity, ArrowUpRight } from 'lucide-react'
import { useMemo, useRef, useState } from 'react'
import {
  type CoreAnchorModel,
  type CrossAssetClassKey,
  type CrossAssetRowModel,
  macroChartsQuery,
  volatilityQuery,
} from '@/api/queries'
import { useReportAiContext } from '@/components/AiWorkspaceContext'
import { CHART_COLORS } from '@/components/charts/chartTheme'
import { type ChartSeriesConfig, LightweightChartWrapper } from '@/components/charts/LightweightChartWrapper'
import {
  ChartCard,
  Disclosure,
  MethodologyPopover,
  SortHeader,
  StatusBadge,
} from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { TelemetryPlate } from '@/components/TelemetryPlate'
import { changeColor, percent, price } from '@/lib/format'
import { cn } from '@/lib/utils'
import { deriveVerdictToneFromText, fmtPct, isNum } from './marketFormat'

type AssetClassFilter = 'all' | CrossAssetClassKey
type SortKey = 'ret_1w' | 'ret_1m' | 'ret_3m' | 'tsmom_126' | 'ret_1y' | 'rv20' | 'max_dd_1y'

type AnchorGroupKey = 'equities' | 'bonds_credit' | 'commodities' | 'usd'

const ANCHOR_GROUPS: readonly {
  key: AnchorGroupKey
  label: string
  tag: string
  symbols: readonly string[]
}[] = [
  { key: 'equities', label: '权益 · Equities', tag: 'Risk-On', symbols: ['SPY', 'QQQ', 'IWM', 'EEM'] },
  { key: 'bonds_credit', label: '债券与信用 · Bonds/Credit', tag: 'Rates/Credit', symbols: ['TLT', 'IEF', 'HYG'] },
  { key: 'commodities', label: '大宗商品 · Commodities', tag: 'Real Assets', symbols: ['GLD', 'USO', 'DBC'] },
  { key: 'usd', label: '美元 · USD', tag: 'FX Anchor', symbols: ['UUP'] },
]

const ANCHOR_DEFAULT_LABELS: Record<string, string> = {
  SPY: '标普 500',
  QQQ: '纳斯达克 100',
  IWM: '罗素 2000 小盘',
  EEM: '新兴市场权益',
  TLT: '20年+ 长期美债',
  IEF: '7–10年 中期美债',
  HYG: '高收益企业债',
  GLD: '现货黄金',
  USO: 'WTI 原油',
  DBC: '一篮子大宗商品',
  UUP: '美元指数',
}

const CLASS_LABELS: Record<CrossAssetClassKey, string> = {
  us_broad: '美股宽基',
  us_sector: '美股板块',
  rates: '美债利率',
  credit: '信用利差',
  precious_metals: '黄金贵金属',
  commodities_fx: '大宗与外汇',
  international: '国际权益',
}
const CLASS_KEYS: readonly AssetClassFilter[] = [
  'all',
  'us_broad',
  'us_sector',
  'rates',
  'credit',
  'precious_metals',
  'commodities_fx',
  'international',
]

const SCOREBOARD_EXPLAINER: readonly string[] = [
  '11 核心锚覆盖权益、美债信用、大宗黄金与美元四大类资产，横向热力条宽度直观映射近 1 个月涨跌强弱。',
  '点击任意核心锚卡片可在下方 0ms 切换该资产近 1 年的 20 日已实现波动率（RV20）走势，无需额外等待或切换页面。',
  '当权益下跌而美债/黄金/美元同步走弱时，留意「状态二 · 跨资产同步抛售」跨资产流动性挤压特征；完整 36 只 ETF 收纳于底部折叠表。',
]

function rowRv20(row: CrossAssetRowModel): number | null {
  if (isNum(row.rv20_pct)) return row.rv20_pct
  return isNum(row.ann_vol) ? row.ann_vol : null
}

function fmtDrawdown(v: number | null | undefined): string {
  if (!isNum(v)) return '—'
  const neg = v > 0 ? -v : v
  return `${neg.toFixed(1)}%`
}

function avgFinite(vals: readonly (number | null | undefined)[]): number | null {
  const nums = vals.filter(isNum)
  if (nums.length === 0) return null
  return nums.reduce((acc, v) => acc + v, 0) / nums.length
}

function deriveRotationVerdict(anchors: readonly CoreAnchorModel[]): {
  headline: string
  tone: 'pos' | 'neg' | 'warn' | 'info'
} {
  const bySym = new Map(anchors.map((a) => [a.symbol.toUpperCase(), a]))
  const eqAvg = avgFinite(['SPY', 'QQQ', 'IWM', 'EEM'].map((s) => bySym.get(s)?.ret_1m_pct))
  const bondAvg = avgFinite(['TLT', 'IEF'].map((s) => bySym.get(s)?.ret_1m_pct))
  const goldRet = bySym.get('GLD')?.ret_1m_pct ?? null
  const usdRet = bySym.get('UUP')?.ret_1m_pct ?? null

  if (eqAvg != null && eqAvg >= 2 && (bondAvg == null || bondAvg <= 1) && (usdRet == null || usdRet <= 1.5)) {
    return { headline: 'Risk-On 主导：权益核心锚近 1M 领涨，避险美债与美元相对走弱', tone: 'pos' }
  }
  if (eqAvg != null && eqAvg <= -2 && ((bondAvg != null && bondAvg >= 1) || (goldRet != null && goldRet >= 2) || (usdRet != null && usdRet >= 1.5))) {
    return { headline: 'Risk-Off 防御占优：权益核心锚承压，资金偏向美债、黄金或美元避险', tone: 'neg' }
  }
  if (goldRet != null && goldRet >= 3 && eqAvg != null && eqAvg >= 0) {
    return { headline: '实物资产与权益并行走强：黄金与股指同步抬升，跨资产呈再通胀特征', tone: 'warn' }
  }
  return { headline: '跨资产温和分化：四大类核心锚暂未出现单边 Risk-On/Off 共振', tone: 'info' }
}

function heatBarStyle(ret1m: number | null | undefined): React.CSSProperties {
  if (!isNum(ret1m)) return { width: '0%' }
  const mag = Math.min(1, Math.abs(ret1m) / 10)
  const pct = Math.max(6, Math.round(mag * 100))
  const bg = ret1m >= 0
    ? `linear-gradient(90deg, rgba(16, 185, 129, ${(0.08 + mag * 0.22).toFixed(3)}) 0%, rgba(16, 185, 129, 0.02) 100%)`
    : `linear-gradient(90deg, rgba(244, 63, 94, ${(0.08 + mag * 0.24).toFixed(3)}) 0%, rgba(244, 63, 94, 0.02) 100%)`
  return { width: `${pct}%`, background: bg }
}

type ColDef = {
  id: string
  label: string
  sortKey?: SortKey
  title?: string
  render: (r: CrossAssetRowModel) => React.ReactNode
}

const DETAIL_COLS: readonly ColDef[] = [
  { id: 'price', label: '价格', render: (r) => <span className="text-primary">{price(r.price)}</span> },
  { id: 'w1', label: '1W', sortKey: 'ret_1w', render: (r) => <span className={changeColor(r.ret_1w)}>{percent(r.ret_1w)}</span> },
  { id: 'm1', label: '1M', sortKey: 'ret_1m', render: (r) => <span className={changeColor(r.ret_1m)}>{percent(r.ret_1m)}</span> },
  { id: 'm3', label: '3M', sortKey: 'ret_3m', render: (r) => <span className={changeColor(r.ret_3m)}>{percent(r.ret_3m)}</span> },
  {
    id: 'm6',
    label: '6M',
    sortKey: 'tsmom_126',
    title: '近 6 个月（126 交易日）累计涨跌幅',
    render: (r) => <span className={changeColor(r.tsmom_126)}>{percent(r.tsmom_126)}</span>,
  },
  { id: 'y1', label: '1Y', sortKey: 'ret_1y', render: (r) => <span className={changeColor(r.ret_1y)}>{percent(r.ret_1y)}</span> },
  {
    id: 'rv20',
    label: 'RV20',
    sortKey: 'rv20',
    title: '20 日年化已实现波动率',
    render: (r) => <span className="font-medium text-info">{fmtPct(rowRv20(r))}</span>,
  },
  {
    id: 'dd',
    label: '1Y 最大回撤',
    sortKey: 'max_dd_1y',
    render: (r) => <span className="text-neg">{fmtDrawdown(r.max_dd_1y)}</span>,
  },
]

export function CrossAssetScoreboard() {
  const { openQuickFact } = useQuickFact()
  const rv20ChartRef = useRef<HTMLDivElement>(null)
  const volQuery = useQuery(volatilityQuery)
  const macroQuery = useQuery(macroChartsQuery('MAX'))
  const [selectedSymbol, setSelectedSymbol] = useState<string | null>(null)
  const [rv20Open, setRv20Open] = useState(false)
  const [classFilter, setClassFilter] = useState<AssetClassFilter>('all')
  const [sortKey, setSortKey] = useState<SortKey>('ret_1m')
  const [sortDir, setSortDir] = useState<'desc' | 'asc'>('desc')

  const volData = volQuery.data
  const macroData = macroQuery.data
  const rows = useMemo<CrossAssetRowModel[]>(
    () => macroData?.cross_asset_36 ?? [],
    [macroData?.cross_asset_36],
  )

  const coreAnchors = useMemo<CoreAnchorModel[]>(() => {
    if (volData?.core_anchors?.length) return volData.core_anchors

    const rowBySym = new Map(rows.map((r) => [r.symbol.toUpperCase(), r]))
    const built: CoreAnchorModel[] = []
    for (const grp of ANCHOR_GROUPS) {
      for (const sym of grp.symbols) {
        const r = rowBySym.get(sym)
        if (!r) continue
        built.push({
          symbol: r.symbol,
          label: ANCHOR_DEFAULT_LABELS[sym] ?? r.name,
          asset_class: grp.key,
          as_of: macroData?.as_of ?? volData?.as_of ?? null,
          price: r.price,
          ret_1m_pct: r.ret_1m,
          ret_6m_pct: r.tsmom_126,
          max_dd_1y_pct: r.max_dd_1y,
          rv20_pct: rowRv20(r),
          rv20_series: [],
        })
      }
    }
    return built
  }, [macroData, rows, volData])

  const anchorBySym = useMemo(
    () => new Map(coreAnchors.map((a) => [a.symbol.toUpperCase(), a])),
    [coreAnchors],
  )

  const activeSymbol = useMemo(() => {
    if (selectedSymbol && anchorBySym.has(selectedSymbol.toUpperCase())) return selectedSymbol.toUpperCase()
    if (anchorBySym.has('SPY')) return 'SPY'
    return coreAnchors[0]?.symbol.toUpperCase() ?? rows[0]?.symbol.toUpperCase() ?? 'SPY'
  }, [anchorBySym, coreAnchors, rows, selectedSymbol])

  useReportAiContext({
    page: 'market',
    subTab: 'cross_asset:scoreboard',
    focusSymbol: activeSymbol,
  })

  const activeAnchor = anchorBySym.get(activeSymbol) ?? null

  const inlineRv20Series = useMemo<ChartSeriesConfig[]>(() => {
    const pts = (activeAnchor?.rv20_series ?? [])
      .filter((p) => Boolean(p.date) && isNum(p.rv20_pct))
      .map((p) => ({ time: p.date, value: p.rv20_pct }))
    if (pts.length === 0) return []
    return [
      {
        id: 'rv20',
        label: `${activeSymbol} RV20 (20日已实现波动)`,
        kind: 'area',
        color: CHART_COLORS.info,
        topColor: 'rgba(56, 189, 248, 0.24)',
        bottomColor: 'rgba(56, 189, 248, 0.02)',
        glow: true,
        lineWidth: 2,
        data: pts,
        formatValue: (v) => `${v.toFixed(1)}%`,
      },
    ]
  }, [activeAnchor?.rv20_series, activeSymbol])

  const counts = useMemo(() => {
    const c: Record<AssetClassFilter, number> = {
      all: rows.length,
      us_broad: 0,
      us_sector: 0,
      rates: 0,
      credit: 0,
      precious_metals: 0,
      commodities_fx: 0,
      international: 0,
    }
    for (const r of rows) if (r.asset_class in c) c[r.asset_class] += 1
    return c
  }, [rows])

  const visibleRows = useMemo(() => {
    const base = classFilter === 'all' ? rows : rows.filter((r) => r.asset_class === classFilter)
    const sign = sortDir === 'desc' ? -1 : 1
    return [...base].sort((a, b) => {
      const av = sortKey === 'rv20' ? rowRv20(a) : a[sortKey]
      const bv = sortKey === 'rv20' ? rowRv20(b) : b[sortKey]
      if (av == null && bv == null) return a.symbol.localeCompare(b.symbol)
      if (av == null) return 1
      if (bv == null) return -1
      return av !== bv ? sign * (av - bv) : a.symbol.localeCompare(b.symbol)
    })
  }, [classFilter, rows, sortDir, sortKey])

  const isLoading = volQuery.isPending && macroQuery.isPending
  if (isLoading) {
    return (
      <section aria-label="跨资产 ETF 记分牌" className="tb-plate p-4 text-table text-secondary">
        正在加载 11 核心锚跨资产热力条与 RV20 序列…
      </section>
    )
  }
  if (coreAnchors.length === 0 && rows.length === 0) {
    return (
      <section aria-label="跨资产 ETF 记分牌" className="tb-plate flex flex-wrap items-center justify-between gap-2 px-4 py-3 text-table text-secondary">
        <span className="inline-flex items-center gap-2">
          <Activity className="h-4 w-4 text-muted" aria-hidden="true" />
          <span>{macroQuery.isError ? macroQuery.error.message : '跨资产核心锚序列暂未就绪，请切换查看期权 IV 或相关性矩阵。'}</span>
        </span>
      </section>
    )
  }

  const backendVerdict = volData?.rotation_verdict?.trim() || null
  const fallbackVerdict = deriveRotationVerdict(coreAnchors)
  const verdictHeadline = backendVerdict ?? fallbackVerdict.headline
  const verdictTone = backendVerdict ? deriveVerdictToneFromText(backendVerdict) : fallbackVerdict.tone
  const asOf = volData?.as_of ?? macroData?.as_of ?? '—'
  const isState2 = volData?.collateral_state?.state_code === 'state_2_centripetal'

  return (
    <TelemetryPlate
      ariaLabel="跨资产 ETF 记分牌"
      title="11 核心锚跨资产 Risk-On / Off 热力条"
      subtitle={`四大类资产客观对比 · 点击任意核心锚 0ms 切换 1Y RV20 走势 · 截至 ${asOf}`}
      verdictTone={verdictTone}
      stressed={isState2 || verdictTone === 'neg'}
      explainerTitle="11 核心锚跨资产热力条 · 怎么看"
      explainerSteps={SCOREBOARD_EXPLAINER}
      chartFocus={{
        chartId: 'cross-asset-11-anchors',
        title: '11 核心锚跨资产 Risk-On / Off 热力条',
        summaryMetrics: {
          active_symbol: activeSymbol,
          active_rv20: activeAnchor?.rv20_pct ?? null,
          active_ret_1m: activeAnchor?.ret_1m_pct ?? null,
          collateral_state: volData?.collateral_state?.state_code ?? null,
        },
      }}
      actions={
        <div className="flex flex-wrap items-center gap-2">
          <MethodologyPopover
            label="口径"
            title="11 核心锚热力条与 RV20 波动口径"
            items={[
              {
                label: '0ms 内联 RV20 走势',
                detail: '点击任意核心锚卡片直接绘制后端预计算内联的近 1 年 20 日已实现波动率（RV20），零额外网络往返。',
              },
              {
                label: '客观描述口径',
                detail: '热力条宽度映射 1M 涨跌幅度，同时展示 6M 动量、1Y 最大回撤与 RV20；完整 36 只跨资产 ETF 明细收纳于下方折叠栏。',
              },
            ]}
          />
        </div>
      }
    >
      <div className="flex flex-col gap-4">
        <div
          role="status"
          aria-label="跨资产轮动判词"
          className={cn(
            'flex flex-wrap items-center justify-between gap-2 rounded-lg border px-3.5 py-2.5 text-table',
            verdictTone === 'pos'
              ? 'border-emerald-500/25 bg-emerald-500/[0.07] text-primary'
              : verdictTone === 'neg'
                ? 'border-rose-500/30 bg-rose-500/[0.09] text-primary'
                : verdictTone === 'warn'
                  ? 'border-amber-500/30 bg-amber-500/[0.08] text-primary'
                  : verdictTone === 'neutral'
                    ? 'border-border bg-canvas/70 text-primary'
                    : 'border-sky-500/30 bg-sky-500/[0.08] text-primary',
          )}
        >
          <div className="flex items-center gap-2.5">
            <StatusBadge tone={verdictTone}>
              {verdictTone === 'pos' ? 'Risk-On' : verdictTone === 'neg' ? 'Risk-Off' : verdictTone === 'warn' ? '实物/通胀' : '分化震荡'}
            </StatusBadge>
            <span className="font-medium text-primary">{verdictHeadline}</span>
          </div>
          <span className="font-mono text-xs text-muted tabular-nums">11 核心锚 · 4 大类</span>
        </div>

        <div aria-label="11 核心锚跨资产热力条" role="region" className="grid gap-3 lg:grid-cols-2">
          {ANCHOR_GROUPS.map((grp) => {
            const items = grp.symbols
              .map((sym) => anchorBySym.get(sym))
              .filter((x): x is CoreAnchorModel => x != null)
            if (items.length === 0) return null
            const avg1m = avgFinite(items.map((a) => a.ret_1m_pct))
            return (
              <div key={grp.key} className="tb-plate-hairline flex flex-col gap-2 p-3">
                <div className="flex items-center justify-between gap-2 border-b border-border pb-1.5 text-xs">
                  <div className="flex items-center gap-2">
                    <span className="text-table font-semibold text-primary">{grp.label}</span>
                    <span className="text-xs text-muted">{grp.tag}</span>
                  </div>
                  <span className={cn('font-mono font-medium tabular-nums', changeColor(avg1m))}>
                    1M 均值 {percent(avg1m)}
                  </span>
                </div>

                <div className="flex flex-col gap-1.5">
                  {items.map((anchor) => {
                    const isSel = anchor.symbol.toUpperCase() === activeSymbol
                    return (
                      <div key={anchor.symbol} className="flex items-stretch gap-1.5">
                        <button
                          type="button"
                          data-anchor-symbol={anchor.symbol}
                          aria-pressed={isSel}
                          onClick={() => {
                            setSelectedSymbol(anchor.symbol)
                            setRv20Open(true)
                          }}
                          className={cn(
                            'relative flex min-w-0 flex-1 items-center justify-between gap-2 overflow-hidden rounded-md border px-3 py-2 text-left text-xs tabular-nums transition-colors',
                            isSel
                              ? 'border-sky-400/60 bg-hover ring-1 ring-sky-400/30'
                              : 'border-border bg-canvas/75 hover:border-border-strong hover:bg-hover/60',
                          )}
                        >
                          <span
                            aria-hidden="true"
                            className="pointer-events-none absolute inset-y-0 left-0 transition-all"
                            style={heatBarStyle(anchor.ret_1m_pct)}
                          />
                          <div className="relative flex min-w-0 items-baseline gap-2">
                            <span className="font-mono text-table font-semibold text-primary">{anchor.symbol}</span>
                            <span className="truncate text-secondary">{anchor.label || ANCHOR_DEFAULT_LABELS[anchor.symbol] || anchor.symbol}</span>
                          </div>
                          <div className="relative grid shrink-0 grid-cols-4 items-center gap-2.5 text-right font-mono">
                            <div>
                              <div className="text-muted">1M</div>
                              <div className={cn('font-semibold', changeColor(anchor.ret_1m_pct))}>{percent(anchor.ret_1m_pct)}</div>
                            </div>
                            <div>
                              <div className="text-muted">6M</div>
                              <div className={changeColor(anchor.ret_6m_pct)}>{percent(anchor.ret_6m_pct)}</div>
                            </div>
                            <div>
                              <div className="text-muted">1Y回撤</div>
                              <div className="text-neg">{fmtDrawdown(anchor.max_dd_1y_pct)}</div>
                            </div>
                            <div>
                              <div className="text-muted">RV20</div>
                              <div className="font-medium text-info">{fmtPct(anchor.rv20_pct)}</div>
                            </div>
                          </div>
                        </button>
                        <button
                          type="button"
                          onClick={() => openQuickFact(anchor.symbol)}
                          aria-label={`打开 ${anchor.symbol} 标的速览`}
                          title={`打开 ${anchor.symbol} 标的速览`}
                          className="inline-flex shrink-0 items-center justify-center rounded-md border border-border bg-canvas/80 px-2 text-xs text-secondary transition-colors hover:border-sky-400/60 hover:bg-hover hover:text-info"
                        >
                          <ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" />
                        </button>
                      </div>
                    )
                  })}
                </div>
              </div>
            )
          })}
        </div>

        <div ref={rv20ChartRef} role="region" aria-label="核心锚 1Y 波动率走势" className="scroll-mt-16">
          <section className="overflow-hidden rounded-lg border border-white/[0.07]">
            <button
              type="button"
              aria-expanded={rv20Open}
              onClick={() => setRv20Open((v) => !v)}
              className="flex w-full items-center justify-between gap-3 px-4 py-2.5 text-left text-table transition-colors hover:bg-white/[0.04]"
            >
              <div className="flex min-w-0 flex-1 items-center gap-2">
                <span className="shrink-0 font-medium text-primary">
                  展开 {activeSymbol} 1Y RV20 波动率走势
                </span>
                {activeAnchor && (
                  <span className="min-w-0 truncate font-mono text-xs text-secondary tabular-nums">
                    RV20 {fmtPct(activeAnchor.rv20_pct)} · 1Y 回撤 {fmtDrawdown(activeAnchor.max_dd_1y_pct)} · 1M {percent(activeAnchor.ret_1m_pct)}
                  </span>
                )}
              </div>
              <span className="shrink-0 text-xs text-muted">{rv20Open ? '收起' : '展开'}</span>
            </button>
            {rv20Open && (
              <div className="border-t border-white/[0.07] p-3">
                <ChartCard
                  title={
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-mono text-table font-semibold text-primary">{activeSymbol}</span>
                      {activeAnchor && (
                        <>
                          <span className="text-secondary">{activeAnchor.label}</span>
                          <span className="font-mono text-xs text-info">RV20 {fmtPct(activeAnchor.rv20_pct)}</span>
                          <span className="font-mono text-xs text-muted">1Y 回撤 {fmtDrawdown(activeAnchor.max_dd_1y_pct)}</span>
                        </>
                      )}
                    </div>
                  }
                  subtitle={
                    activeAnchor
                      ? `1M ${percent(activeAnchor.ret_1m_pct)} · 6M ${percent(activeAnchor.ret_6m_pct)} · 0ms 本地内联 1Y RV20 序列`
                      : '点击上方核心锚立即切换 1Y RV20 走势'
                  }
                  actions={
                    <button
                      type="button"
                      onClick={() => openQuickFact(activeSymbol)}
                      className="inline-flex items-center gap-1 rounded border border-sky-500/35 bg-sky-500/14 px-2.5 py-0.5 font-mono text-xs font-medium text-info hover:bg-sky-500/24"
                    >
                      <span>{activeSymbol} 速览</span>
                      <ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" />
                    </button>
                  }
                >
                  <LightweightChartWrapper
                    frameless
                    series={inlineRv20Series}
                    height={224}
                    testId="cross-asset-rv20-chart"
                    emptyMessage={`暂无 ${activeSymbol} 内联 1Y RV20 波动轨迹`}
                  />
                </ChartCard>
              </div>
            )}
          </section>
        </div>

        {rows.length > 0 && (
          <Disclosure
            ariaLabel="全部跨资产 ETF 明细折叠栏"
            label={`全部跨资产 ETF 明细（共 ${rows.length} 只）`}
            summary="按 7 大资产类别筛选与排序 · 6M 动量 / RV20 / 1Y 最大回撤（默认折叠）"
            badge={<span className="font-mono text-xs text-muted tabular-nums">{rows.length} ETF</span>}
          >
            <div className="flex flex-col gap-3 p-3.5">
              <div role="group" aria-label="资产类别筛选" className="flex flex-wrap items-center gap-1.5">
                {CLASS_KEYS.map((key) => {
                  const count = counts[key]
                  if (key !== 'all' && count === 0) return null
                  const active = classFilter === key
                  return (
                    <button
                      key={key}
                      type="button"
                      aria-pressed={active}
                      onClick={() => setClassFilter(key)}
                      className={cn(
                        'inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs whitespace-nowrap transition-colors',
                        active
                          ? 'border-sky-400/50 bg-sky-500/15 font-medium text-sky-200'
                          : 'border-border bg-canvas text-secondary hover:border-border-strong hover:text-primary',
                      )}
                    >
                      <span>{key === 'all' ? '全部' : CLASS_LABELS[key]}</span>
                      <span className="font-mono tabular-nums opacity-75">{count}</span>
                    </button>
                  )
                })}
              </div>

              <div className="overflow-x-auto rounded-md border border-border bg-canvas/70">
                <table className="w-full border-collapse text-table tabular-nums">
                  <thead className="sticky top-0 z-10 bg-surface text-xs text-secondary">
                    <tr className="border-b border-border">
                      <th className="h-9 px-3 text-left font-medium whitespace-nowrap">标的</th>
                      {DETAIL_COLS.map((c) => (
                        <th key={c.id} title={c.title} className="h-9 px-2.5 text-right font-medium whitespace-nowrap last:px-3">
                          {c.sortKey ? (
                            <SortHeader
                              label={c.label}
                              active={sortKey === c.sortKey}
                              direction={sortDir}
                              onClick={() =>
                                sortKey === c.sortKey
                                  ? setSortDir((d) => (d === 'desc' ? 'asc' : 'desc'))
                                  : (setSortKey(c.sortKey!), setSortDir('desc'))
                              }
                            />
                          ) : (
                            c.label
                          )}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {visibleRows.map((row) => {
                      const isAnchor = anchorBySym.has(row.symbol.toUpperCase())
                      const isSelected = isAnchor && row.symbol.toUpperCase() === activeSymbol
                      const handleSelectAnchor = () => {
                        setSelectedSymbol(row.symbol)
                        setRv20Open(true)
                        rv20ChartRef.current?.scrollIntoView?.({ behavior: 'smooth', block: 'nearest' })
                      }
                      return (
                        <tr
                          key={row.symbol}
                          data-etf-symbol={row.symbol}
                          data-is-anchor={isAnchor ? 'true' : 'false'}
                          aria-selected={isAnchor ? isSelected : undefined}
                          tabIndex={isAnchor ? 0 : undefined}
                          title={isAnchor ? `点击切换上方 ${row.symbol} 1Y RV20 走势图` : undefined}
                          onClick={isAnchor ? handleSelectAnchor : undefined}
                          onKeyDown={
                            isAnchor
                              ? (e) => {
                                  if (e.key === 'Enter' || e.key === ' ') {
                                    e.preventDefault()
                                    handleSelectAnchor()
                                  }
                                }
                              : undefined
                          }
                          className={cn(
                            'h-10 border-b border-border last:border-b-0 transition-colors',
                            isAnchor ? 'cursor-pointer focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-sky-400/60' : 'cursor-default',
                            isSelected ? 'bg-hover ring-1 ring-inset ring-sky-400/40' : isAnchor ? 'even:bg-elevated/35 hover:bg-hover/70' : 'even:bg-elevated/25',
                          )}
                        >
                          <td className="px-3 py-2 whitespace-nowrap">
                            <div className="flex items-center gap-2">
                              <button
                                type="button"
                                onClick={(e) => {
                                  e.stopPropagation()
                                  openQuickFact(row.symbol)
                                }}
                                title={`打开 ${row.symbol} 标的速览`}
                                className="rounded border border-border-strong bg-canvas px-2 py-0.5 font-mono text-xs font-semibold text-primary hover:border-sky-400/60 hover:text-info"
                              >
                                {row.symbol}
                              </button>
                              <span className="max-w-[160px] truncate text-secondary" title={row.name}>
                                {row.name}
                              </span>
                              <span className="text-xs text-muted">{CLASS_LABELS[row.asset_class]}</span>
                              {isAnchor && (
                                <span className={cn('text-xs font-medium', isSelected ? 'text-info' : 'text-muted')}>
                                  {isSelected ? '当前 RV20' : '核心锚'}
                                </span>
                              )}
                            </div>
                          </td>
                          {DETAIL_COLS.map((c) => (
                            <td key={c.id} className="px-2.5 py-2 text-right font-mono whitespace-nowrap last:px-3">
                              {c.render(row)}
                            </td>
                          ))}
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              </div>
            </div>
          </Disclosure>
        )}
      </div>
    </TelemetryPlate>
  )
}
