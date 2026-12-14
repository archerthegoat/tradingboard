import { useQuery } from '@tanstack/react-query'
import { Sparkles } from 'lucide-react'
import { useMemo, useState } from 'react'
import { type QuickFactPeerModel, quickFactQuery } from '@/api/quickFactQueries'
import type {
  CalcMethod,
  DossierViewResponse,
  LivePeerMetricCellModel,
  LivePeerRowModel,
  ValuationFactsRow,
} from '@/api/queries'
import { SortHeader } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { changeColor, price } from '@/lib/format'
import { cn } from '@/lib/utils'
import { METHOD_LABELS, fmtMult, fmtPct, fmtSignedPct, medianOf } from './helpers'

const ROLE_LABELS: Record<LivePeerRowModel['role'], string> = {
  direct: '直接',
  adjacent: '相邻',
  aspirational: '标杆',
}

const ESTIMATE_KEYS = new Set(['forward_pe_fy1', 'forward_pe_fy2', 'ev_ntm_sales'])

type MatrixColumn = {
  key: string
  label: string
  format: 'mult1' | 'mult2' | 'pct1' | 'num1'
  isPrimary?: boolean
}

type AutoPeerSortKey = 'symbol' | 'price' | 'ret_1m_pct' | 'pe' | 'ev_sales'

function primaryColForBasis(basis: CalcMethod): MatrixColumn {
  if (basis === 'pb') return { key: 'pb_now', label: 'PB', format: 'mult2', isPrimary: true }
  if (basis === 'ev_sales') return { key: 'ev_ntm_sales', label: 'EV/NTM S', format: 'mult2', isPrimary: true }
  if (basis === 'ev_ebitda') return { key: 'ev_ebitda_ttm', label: 'EV/EBITDA', format: 'mult1', isPrimary: true }
  if (basis === 'faded_dcf') return { key: 'fcf_yield_pct', label: 'FCF Yield', format: 'pct1', isPrimary: true }
  return { key: 'forward_pe_fy1', label: 'Fwd PE', format: 'mult1', isPrimary: true }
}

function buildMatrixColumns(basis: CalcMethod): MatrixColumn[] {
  const prim = primaryColForBasis(basis)
  const secondary: MatrixColumn[] = [
    { key: 'ttm_pe', label: 'TTM PE', format: 'mult1' },
    { key: 'pb_now', label: 'PB', format: 'mult2' },
    { key: 'ps_now', label: 'PS', format: 'mult2' },
    { key: 'ev_sales_ttm', label: 'EV/S (TTM)', format: 'mult2' },
    { key: 'revenue_yoy_pct', label: '营收 YoY', format: 'pct1' },
    { key: 'gross_margin_ttm_pct', label: '毛利率', format: 'pct1' },
    { key: 'fcf_margin_pct', label: 'FCF 率', format: 'pct1' },
    { key: 'rule_of_40', label: 'Rule 40', format: 'num1' },
  ]
  return [prim, ...secondary.filter((c) => c.key !== prim.key)]
}

function formatCellValue(value: number | null, format: MatrixColumn['format']): string {
  if (value == null || !Number.isFinite(value)) return 'N/A'
  if (format === 'mult1') return fmtMult(value, 1)
  if (format === 'mult2') return fmtMult(value, 2)
  if (format === 'pct1') return fmtPct(value, 1)
  return value.toFixed(1)
}

function subjectValueForKey(row: ValuationFactsRow, key: string): number | null {
  if (key === 'forward_pe_fy1') return row.forward_pe_fy1 ?? row.ttm_pe
  if (key === 'ttm_pe') return row.ttm_pe
  if (key === 'pb_now') return row.pb_now
  if (key === 'ps_now') return row.ps_now
  if (key === 'ev_ntm_sales') return row.ev_ntm_sales ?? row.ev_sales_ttm
  if (key === 'ev_sales_ttm') return row.ev_sales_ttm
  if (key === 'ev_ebitda_ttm') return row.ev_ebitda_ttm
  if (key === 'fcf_yield_pct') return row.fcf_yield_pct
  if (key === 'revenue_yoy_pct') return row.revenue_yoy_pct
  if (key === 'gross_margin_ttm_pct') return row.gross_margin_ttm_pct
  if (key === 'fcf_margin_pct') return row.fcf_margin_pct
  if (key === 'rule_of_40') return row.rule_of_40
  return null
}

function resolvePeerCell(peer: LivePeerRowModel, key: string): LivePeerMetricCellModel {
  const fromBackend = peer.resolved_metrics?.[key]
  if (fromBackend) return fromBackend

  if (peer.in_tb) {
    const liveVal = peer.metrics[key]
    if (liveVal != null && Number.isFinite(liveVal)) {
      return { value: liveVal, source: 'live', as_of: peer.as_of }
    }
    if (ESTIMATE_KEYS.has(key)) {
      const am = peer.authored_metrics[key]
      if (am && Number.isFinite(am.value)) {
        return { value: am.value, source: 'authored', as_of: am.as_of }
      }
    }
    return { value: null, source: 'missing', as_of: peer.as_of }
  }

  const am = peer.authored_metrics[key]
  if (am && Number.isFinite(am.value)) {
    return { value: am.value, source: 'authored', as_of: am.as_of }
  }
  return { value: null, source: 'missing', as_of: null }
}

function latestAuthoredAsOf(peer: LivePeerRowModel): string | null {
  let latest: string | null = null
  for (const am of Object.values(peer.authored_metrics)) {
    if (am?.as_of && (latest == null || am.as_of > latest)) {
      latest = am.as_of
    }
  }
  return latest
}

function AutoPeersTable({
  row,
  peers,
  sectorEtf,
  onInspectPeer,
}: {
  row: ValuationFactsRow
  peers: QuickFactPeerModel[]
  sectorEtf: string | null | undefined
  onInspectPeer?: (symbol: string) => void
}) {
  const { openQuickFact } = useQuickFact()
  const [sortKey, setSortKey] = useState<AutoPeerSortKey>('ret_1m_pct')
  const [sortDir, setSortDir] = useState<'asc' | 'desc'>('desc')

  const handleSort = (next: AutoPeerSortKey) => {
    if (sortKey === next) {
      setSortDir((d) => (d === 'desc' ? 'asc' : 'desc'))
    } else {
      setSortKey(next)
      setSortDir(next === 'symbol' ? 'asc' : 'desc')
    }
  }

  const sortedPeers = useMemo(() => {
    const copy = [...peers]
    copy.sort((a, b) => {
      if (sortKey === 'symbol') {
        return sortDir === 'asc' ? a.symbol.localeCompare(b.symbol) : b.symbol.localeCompare(a.symbol)
      }
      const av = a[sortKey]
      const bv = b[sortKey]
      if (av == null && bv == null) return a.symbol.localeCompare(b.symbol)
      if (av == null) return 1
      if (bv == null) return -1
      return sortDir === 'asc' ? av - bv : bv - av
    })
    return copy
  }, [peers, sortDir, sortKey])

  const peMedian = useMemo(
    () => medianOf(peers.map((p) => p.pe).filter((v): v is number => v != null && Number.isFinite(v))),
    [peers],
  )
  const evsMedian = useMemo(
    () => medianOf(peers.map((p) => p.ev_sales).filter((v): v is number => v != null && Number.isFinite(v))),
    [peers],
  )

  return (
    <section aria-label="同业对标" className="flex flex-col gap-3 rounded-lg border border-border bg-surface p-3.5 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border pb-2">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="text-sm font-semibold text-foreground">自动同业对标 · {row.symbol}</h3>
            <span className="rounded border border-sky-500/28 bg-sky-500/14 px-1.5 py-0 text-[10px] font-medium text-sky-300">
              自动 GICS / 板块同业{sectorEtf ? ` · ${sectorEtf}` : ''}
            </span>
          </div>
          <p className="mt-0.5 text-[11px] text-muted-foreground">
            当前未声明手工档案同业，已自动加载 {peers.length} 只同板块参考同业（点击代码切换估值详情，或点击「速览」打开侧滑抽屉）。
          </p>
        </div>
        {(peMedian != null || evsMedian != null) && (
          <span className="rounded border border-border bg-inset px-2 py-0.5 font-mono text-[11px] text-slate-300 tabular-nums">
            同业中位 {peMedian != null ? `PE ${fmtMult(peMedian, 1)}` : ''}
            {peMedian != null && evsMedian != null ? ' · ' : ''}
            {evsMedian != null ? `EV/S ${fmtMult(evsMedian, 2)}` : ''}
          </span>
        )}
      </div>

      <div className="overflow-x-auto">
        <table className="w-full border-collapse text-xs tabular-nums">
          <thead className="bg-inset text-left text-[11px] text-muted-foreground">
            <tr className="border-b border-border">
              <th className="px-2 py-1.5 font-medium">
                <SortHeader
                  label="标的 / 名称"
                  active={sortKey === 'symbol'}
                  direction={sortDir}
                  onClick={() => handleSort('symbol')}
                  align="left"
                />
              </th>
              <th className="px-2 py-1.5 text-right font-medium">
                <SortHeader
                  label="现价"
                  active={sortKey === 'price'}
                  direction={sortDir}
                  onClick={() => handleSort('price')}
                />
              </th>
              <th className="px-2 py-1.5 text-right font-medium">
                <SortHeader
                  label="1M 涨跌"
                  active={sortKey === 'ret_1m_pct'}
                  direction={sortDir}
                  onClick={() => handleSort('ret_1m_pct')}
                />
              </th>
              <th className="px-2 py-1.5 text-right font-medium">
                <SortHeader
                  label="PE"
                  active={sortKey === 'pe'}
                  direction={sortDir}
                  onClick={() => handleSort('pe')}
                />
              </th>
              <th className="px-2 py-1.5 text-right font-medium">
                <SortHeader
                  label="EV/Sales"
                  active={sortKey === 'ev_sales'}
                  direction={sortDir}
                  onClick={() => handleSort('ev_sales')}
                />
              </th>
              <th className="px-2 py-1.5 text-right font-medium">操作</th>
            </tr>
          </thead>
          <tbody>
            {/* Subject row pinned at top */}
            <tr className="border-b border-border bg-elevated/60 font-medium">
              <td className="px-2 py-1.5 whitespace-nowrap">
                <span className="font-mono font-semibold text-foreground">▶ {row.symbol}</span>
                <span className="ml-1.5 text-[10px] text-muted-foreground">主标的</span>
              </td>
              <td className="px-2 py-1.5 text-right font-mono text-foreground">{price(row.price)}</td>
              <td className="px-2 py-1.5 text-right font-mono text-muted-foreground">—</td>
              <td className="px-2 py-1.5 text-right font-mono text-foreground">
                {fmtMult(row.forward_pe_fy1 ?? row.ttm_pe, 1)}
              </td>
              <td className="px-2 py-1.5 text-right font-mono text-foreground">
                {fmtMult(row.ev_ntm_sales ?? row.ev_sales_ttm, 2)}
              </td>
              <td className="px-2 py-1.5 text-right">
                <button
                  type="button"
                  onClick={() => openQuickFact(row.symbol)}
                  className="inline-flex items-center gap-0.5 rounded border border-border-strong bg-inset px-1.5 py-0.5 text-[10px] text-sky-300 transition-colors hover:bg-hover"
                >
                  <Sparkles className="h-2.5 w-2.5" aria-hidden="true" />
                  <span>速览</span>
                </button>
              </td>
            </tr>

            {sortedPeers.map((peer) => (
              <tr
                key={peer.symbol}
                data-peer-symbol={peer.symbol}
                className="border-b border-border last:border-b-0 transition-colors hover:bg-hover/40"
              >
                <td className="px-2 py-1.5">
                  <div className="flex items-center gap-1.5">
                    {onInspectPeer ? (
                      <button
                        type="button"
                        onClick={() => onInspectPeer(peer.symbol)}
                        className="font-mono font-semibold text-foreground hover:text-info hover:underline"
                      >
                        {peer.symbol}
                      </button>
                    ) : (
                      <span className="font-mono font-semibold text-foreground">{peer.symbol}</span>
                    )}
                  </div>
                  {peer.name && (
                    <div className="max-w-[200px] truncate text-[10px] text-muted-foreground">{peer.name}</div>
                  )}
                </td>
                <td className="px-2 py-1.5 text-right font-mono text-foreground">{price(peer.price)}</td>
                <td className={cn('px-2 py-1.5 text-right font-mono font-medium', changeColor(peer.ret_1m_pct))}>
                  {fmtSignedPct(peer.ret_1m_pct, 1)}
                </td>
                <td className="px-2 py-1.5 text-right font-mono text-foreground">
                  {peer.pe != null ? fmtMult(peer.pe, 1) : <span className="text-muted-foreground">N/A</span>}
                </td>
                <td className="px-2 py-1.5 text-right font-mono text-foreground">
                  {peer.ev_sales != null ? (
                    fmtMult(peer.ev_sales, 2)
                  ) : (
                    <span className="text-muted-foreground">N/A</span>
                  )}
                </td>
                <td className="px-2 py-1.5 text-right">
                  <button
                    type="button"
                    aria-label={`速览 ${peer.symbol}`}
                    onClick={() => openQuickFact(peer.symbol)}
                    className="inline-flex items-center gap-0.5 rounded border border-border-strong bg-inset px-1.5 py-0.5 text-[10px] text-sky-300 transition-colors hover:bg-hover"
                  >
                    <Sparkles className="h-2.5 w-2.5" aria-hidden="true" />
                    <span>速览</span>
                  </button>
                </td>
              </tr>
            ))}

            {/* Auto-peer median row */}
            <tr className="border-t-2 border-border-strong bg-inset font-medium text-slate-300">
              <td className="px-2 py-1.5">自动同业中位 ({peers.length} 只)</td>
              <td className="px-2 py-1.5 text-right text-muted-foreground">—</td>
              <td className="px-2 py-1.5 text-right text-muted-foreground">—</td>
              <td className="px-2 py-1.5 text-right font-mono text-foreground">
                {peMedian != null ? fmtMult(peMedian, 1) : 'N/A'}
              </td>
              <td className="px-2 py-1.5 text-right font-mono text-foreground">
                {evsMedian != null ? fmtMult(evsMedian, 2) : 'N/A'}
              </td>
              <td className="px-2 py-1.5 text-right text-[10px] text-muted-foreground">只读事实</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>
  )
}

export function PeersPanel({
  row,
  view,
  isLoading = false,
  onInspectPeer,
}: {
  row: ValuationFactsRow
  view: DossierViewResponse | null
  isLoading?: boolean
  onInspectPeer?: (symbol: string) => void
}) {
  const { openQuickFact } = useQuickFact()
  const hasManualPeers = Boolean(view && view.live.peers.length > 0)
  const autoPeerQuery = useQuery({
    ...quickFactQuery(row.symbol),
    enabled: !isLoading && !hasManualPeers,
  })

  if (isLoading) {
    return (
      <section aria-label="同业对标" className="rounded-lg border border-border bg-surface p-4 text-xs text-muted-foreground">
        正在读取 {row.symbol} 同业对标矩阵…
      </section>
    )
  }

  if (!view || view.live.peers.length === 0) {
    const autoPeers = autoPeerQuery.data?.auto_peers ?? []
    if (autoPeers.length > 0) {
      return (
        <AutoPeersTable
          row={row}
          peers={autoPeers}
          sectorEtf={autoPeerQuery.data?.sector_etf ?? row.sector_context.sector_etf}
          onInspectPeer={onInspectPeer}
        />
      )
    }

    return (
      <section aria-label="同业对标" className="flex flex-col gap-2 rounded-lg border border-border bg-surface p-4 text-xs">
        <h3 className="text-sm font-semibold text-foreground">同业对标矩阵 · {row.symbol}</h3>
        <p className="text-muted-foreground">
          {view
            ? '当前研究档案未声明同业列表（可在研究档案 dossier/1 的 peers.rows 中补充，或通过顶部「代码查询」并排对比多只代码）。'
            : '尚未发布研究档案，暂无预设同业组。可在顶部输入逗号分隔的代码（如 SYM,PEER_A,PEER_B）进行临时横向对比。'}
        </p>
      </section>
    )
  }

  const basis = view.dossier.peers.basis
  const columns = buildMatrixColumns(basis)
  const primCol = columns[0]!
  const isPctBasis = basis === 'faded_dcf'

  // Compute strict TB-live-only peer medians per column (never mix stale authored snapshots into medians).
  const liveMedianByKey = new Map<string, number | null>()
  let hasAnyAuthoredCell = false
  for (const col of columns) {
    const liveVals: number[] = []
    for (const p of view.live.peers) {
      const cell = resolvePeerCell(p, col.key)
      if (cell.source === 'authored') hasAnyAuthoredCell = true
      if (cell.source === 'live' && cell.value != null && Number.isFinite(cell.value)) {
        liveVals.push(cell.value)
      }
    }
    liveMedianByKey.set(col.key, medianOf(liveVals))
  }

  const peerMedian = liveMedianByKey.get(primCol.key) ?? null
  const baseMultiple = view.dossier.valuation.scenarios.base.multiple
  const sameValuationBasis = view.dossier.valuation.method === basis
  const baseVsMedianPct =
    sameValuationBasis && !isPctBasis && peerMedian != null && peerMedian > 0
      ? ((baseMultiple - peerMedian) / peerMedian) * 100
      : null

  const livePeerCount = view.live.peers.filter((p) => p.in_tb).length
  const authoredOnlyCount = view.live.peers.length - livePeerCount

  return (
    <section aria-label="同业对标" className="flex flex-col gap-3 rounded-lg border border-border bg-surface p-3.5 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border pb-2">
        <div>
          <h3 className="text-sm font-semibold text-foreground">
            同业对标矩阵 · 口径 {METHOD_LABELS[basis]}
          </h3>
          <p className="mt-0.5 text-[11px] text-muted-foreground">
            复用档案 <code className="rounded border border-border bg-inset px-1">peers.rows</code>（{livePeerCount} 只 TB 实时 · {authoredOnlyCount} 只档案快照/未入库）；实时截至 {view.live.as_of ?? row.as_of ?? '—'}
          </p>
        </div>
        {peerMedian != null && (
          <span className="rounded border border-border bg-inset px-2 py-0.5 font-mono text-[11px] tabular-nums">
            同业中位 <strong className="text-foreground">{formatCellValue(peerMedian, primCol.format)}</strong>
            {baseVsMedianPct != null && (
              <span className="ml-1.5 text-muted-foreground">
                · Base ({baseMultiple}x) 较中位 {baseVsMedianPct >= 0 ? '+' : ''}
                {baseVsMedianPct.toFixed(0)}%
              </span>
            )}
          </span>
        )}
      </div>

      <div className="overflow-x-auto">
        <table className="w-full border-collapse text-xs tabular-nums">
          <thead className="bg-inset text-left text-[11px] text-muted-foreground">
            <tr className="border-b border-border">
              <th className="px-2 py-1.5 font-medium whitespace-nowrap">代码 / 逻辑</th>
              <th className="px-2 py-1.5 font-medium whitespace-nowrap">角色</th>
              {columns.map((col) => (
                <th
                  key={col.key}
                  className={cn(
                    'px-2 py-1.5 text-right font-medium whitespace-nowrap',
                    col.isPrimary && 'bg-sky-500/14 text-sky-300',
                  )}
                >
                  {col.label}
                </th>
              ))}
              <th className="px-2 py-1.5 font-medium whitespace-nowrap">数据来源 / 截至日</th>
            </tr>
          </thead>
          <tbody>
            {/* Subject row */}
            <tr className="border-b border-border bg-elevated/60 font-medium">
              <td className="px-2 py-1.5 font-mono whitespace-nowrap text-foreground">▶ {row.symbol}</td>
              <td className="px-2 py-1.5 whitespace-nowrap text-muted-foreground">主标的</td>
              {columns.map((col) => (
                <td
                  key={col.key}
                  className={cn(
                    'px-2 py-1.5 text-right font-mono whitespace-nowrap text-foreground',
                    col.isPrimary && 'bg-sky-500/12 font-semibold text-sky-200',
                  )}
                >
                  {formatCellValue(subjectValueForKey(row, col.key), col.format)}
                </td>
              ))}
              <td className="px-2 py-1.5 whitespace-nowrap">
                <span className="inline-flex rounded border border-emerald-500/25 bg-emerald-500/12 px-1.5 py-0 text-[10px] text-emerald-300">
                  TB 实时 · {row.as_of ?? '—'}
                </span>
              </td>
            </tr>

            {/* Peer rows */}
            {view.live.peers.map((peer) => {
              const authoredDate = latestAuthoredAsOf(peer)
              const hasAuthored = Object.keys(peer.authored_metrics).length > 0

              return (
                <tr
                  key={peer.symbol}
                  data-peer-symbol={peer.symbol}
                  className="border-b border-border last:border-b-0 hover:bg-hover/40"
                >
                  <td className="px-2 py-1.5 whitespace-nowrap">
                    <div className="flex items-center gap-1.5">
                      {peer.in_tb && onInspectPeer ? (
                        <button
                          type="button"
                          onClick={() => onInspectPeer(peer.symbol)}
                          className="font-mono font-semibold text-foreground hover:text-info hover:underline"
                        >
                          {peer.symbol}
                        </button>
                      ) : (
                        <span className="font-mono font-semibold text-foreground">{peer.symbol}</span>
                      )}
                      {peer.in_tb && (
                        <button
                          type="button"
                          aria-label={`速览 ${peer.symbol}`}
                          onClick={() => openQuickFact(peer.symbol)}
                          className="rounded border border-border-strong bg-inset px-1 py-0 text-[9px] text-sky-300 hover:bg-hover"
                        >
                          速览
                        </button>
                      )}
                    </div>
                    <div className="max-w-[200px] truncate text-[10px] text-muted-foreground" title={peer.rationale}>
                      {peer.rationale}
                    </div>
                  </td>
                  <td className="px-2 py-1.5 whitespace-nowrap text-muted-foreground">{ROLE_LABELS[peer.role]}</td>
                  {columns.map((col) => {
                    const cell = resolvePeerCell(peer, col.key)
                    const isAuthored = cell.source === 'authored'
                    const isMissing = cell.value == null
                    return (
                      <td
                        key={col.key}
                        title={
                          isAuthored
                            ? `档案手填快照（截至 ${cell.as_of ?? '未知'}）`
                            : cell.source === 'live'
                              ? `TB 实时库数据（截至 ${cell.as_of ?? '—'}）`
                              : peer.in_tb
                                ? 'TB 实时 N/A（亏损/负分母或缺少财报，绝不用旧快照掩盖）'
                                : '暂无数据'
                        }
                        className={cn(
                          'px-2 py-1.5 text-right font-mono whitespace-nowrap text-foreground',
                          col.isPrimary && 'bg-sky-500/8',
                          isAuthored && 'italic text-amber-300',
                          isMissing && 'text-muted-foreground',
                        )}
                      >
                        {formatCellValue(cell.value, col.format)}
                        {isAuthored && (
                          <sup className="ml-0.5 text-[9px] font-semibold not-italic text-warn" aria-label="档案手填快照">
                            †
                          </sup>
                        )}
                      </td>
                    )
                  })}
                  <td className="px-2 py-1.5 whitespace-nowrap">
                    <div className="flex items-center gap-1.5">
                      {peer.in_tb ? (
                        <span className="inline-flex rounded border border-emerald-500/25 bg-emerald-500/12 px-1.5 py-0 text-[10px] text-emerald-300">
                          TB 实时{peer.as_of ? ` · ${peer.as_of}` : ''}
                        </span>
                      ) : hasAuthored ? (
                        <span className="inline-flex rounded border border-dashed border-amber-500/28 bg-amber-500/14 px-1.5 py-0 text-[10px] text-amber-300">
                          档案手填{authoredDate ? ` · ${authoredDate}` : ''}
                        </span>
                      ) : (
                        <span className="inline-flex rounded border border-border bg-inset px-1.5 py-0 text-[10px] text-muted-foreground">
                          未入库
                        </span>
                      )}
                    </div>
                  </td>
                </tr>
              )
            })}

            {/* Live-only Peer Median summary row */}
            {livePeerCount > 0 && (
              <tr className="border-t-2 border-border-strong bg-inset font-medium text-slate-300">
                <td className="px-2 py-1.5 whitespace-nowrap">TB 实时同业中位</td>
                <td className="px-2 py-1.5 whitespace-nowrap text-[10px] text-muted-foreground">
                  {livePeerCount} 只入库
                </td>
                {columns.map((col) => (
                  <td
                    key={col.key}
                    className={cn(
                      'px-2 py-1.5 text-right font-mono whitespace-nowrap',
                      col.isPrimary && 'bg-sky-500/12 font-semibold text-foreground',
                    )}
                  >
                    {formatCellValue(liveMedianByKey.get(col.key) ?? null, col.format)}
                  </td>
                ))}
                <td className="px-2 py-1.5 whitespace-nowrap text-[10px] text-muted-foreground">
                  仅统计 TB 实时同行
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>

      {hasAnyAuthoredCell && (
        <p className="text-[11px] text-muted-foreground">
          † 标注为研究档案手填快照（悬停查看 <code className="rounded border border-border bg-inset px-1">as_of</code> 截至日），仅作参考，不参与「TB 实时同业中位」计算；TB 库内标的出现负盈利或缺失财务项时严格展示 <code className="rounded border border-border bg-inset px-1">N/A</code>，绝不用旧快照掩盖亏损。
        </p>
      )}
    </section>
  )
}
