import { Plus } from 'lucide-react'
import type {
  CalcMethod,
  DossierViewResponse,
  LivePeerMetricCellModel,
  LivePeerRowModel,
  ValuationFactsRow,
} from '@/api/queries'
import { cn } from '@/lib/utils'
import { METHOD_LABELS, fmtMult, fmtPct, medianOf } from './helpers'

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

export function PeersPanel({
  row,
  view,
  isLoading = false,
  watchlistSymbols,
  onAddPeer,
  onInspectPeer,
  pendingAddSymbols,
}: {
  row: ValuationFactsRow
  view: DossierViewResponse | null
  isLoading?: boolean
  watchlistSymbols: Set<string>
  onAddPeer: (symbol: string) => void
  onInspectPeer?: (symbol: string) => void
  pendingAddSymbols: Record<string, true>
}) {
  if (isLoading) {
    return (
      <section aria-label="同业对标" className="rounded-lg border bg-background p-4 text-xs text-muted-foreground">
        正在读取 {row.symbol} 同业对标矩阵…
      </section>
    )
  }

  if (!view || view.live.peers.length === 0) {
    return (
      <section aria-label="同业对标" className="flex flex-col gap-2 rounded-lg border bg-background p-4 text-xs">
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
    <section aria-label="同业对标" className="flex flex-col gap-3 rounded-lg border bg-background p-3.5 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b pb-2">
        <div>
          <h3 className="text-sm font-semibold text-foreground">
            同业对标矩阵 · 口径 {METHOD_LABELS[basis]}
          </h3>
          <p className="mt-0.5 text-[11px] text-muted-foreground">
            复用档案 <code className="rounded bg-neutral-100 px-1">peers.rows</code>（{livePeerCount} 只 TB 实时 · {authoredOnlyCount} 只档案快照/未入库）；实时截至 {view.live.as_of ?? row.as_of ?? '—'}
          </p>
        </div>
        {peerMedian != null && (
          <span className="rounded border bg-neutral-50 px-2 py-0.5 text-[11px] tabular-nums">
            同业中位 <strong>{formatCellValue(peerMedian, primCol.format)}</strong>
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
          <thead className="bg-neutral-50 text-left text-[11px] text-muted-foreground">
            <tr className="border-b">
              <th className="px-2 py-1.5 font-medium whitespace-nowrap">代码 / 逻辑</th>
              <th className="px-2 py-1.5 font-medium whitespace-nowrap">角色</th>
              {columns.map((col) => (
                <th
                  key={col.key}
                  className={cn(
                    'px-2 py-1.5 text-right font-medium whitespace-nowrap',
                    col.isPrimary && 'bg-sky-50/70 text-sky-900',
                  )}
                >
                  {col.label}
                </th>
              ))}
              <th className="px-2 py-1.5 font-medium whitespace-nowrap">数据来源 / 截至日 / 操作</th>
            </tr>
          </thead>
          <tbody>
            {/* Subject row */}
            <tr className="border-b bg-neutral-50/80 font-medium">
              <td className="px-2 py-1.5 whitespace-nowrap">▶ {row.symbol}</td>
              <td className="px-2 py-1.5 whitespace-nowrap text-muted-foreground">主标的</td>
              {columns.map((col) => (
                <td
                  key={col.key}
                  className={cn(
                    'px-2 py-1.5 text-right whitespace-nowrap',
                    col.isPrimary && 'bg-sky-50/60 font-semibold text-foreground',
                  )}
                >
                  {formatCellValue(subjectValueForKey(row, col.key), col.format)}
                </td>
              ))}
              <td className="px-2 py-1.5 whitespace-nowrap">
                <span className="inline-flex rounded border border-emerald-200 bg-emerald-50 px-1.5 py-0 text-[10px] text-emerald-900">
                  TB 实时 · {row.as_of ?? '—'}
                </span>
              </td>
            </tr>

            {/* Peer rows */}
            {view.live.peers.map((peer) => {
              const inWatch = watchlistSymbols.has(peer.symbol)
              const authoredDate = latestAuthoredAsOf(peer)
              const hasAuthored = Object.keys(peer.authored_metrics).length > 0
              const isBusy = Boolean(pendingAddSymbols[peer.symbol])

              return (
                <tr key={peer.symbol} data-peer-symbol={peer.symbol} className="border-b last:border-b-0">
                  <td className="px-2 py-1.5 whitespace-nowrap">
                    <div className="flex items-center gap-1.5">
                      {peer.in_tb && onInspectPeer ? (
                        <button
                          type="button"
                          onClick={() => onInspectPeer(peer.symbol)}
                          className="font-semibold text-foreground hover:text-sky-700 hover:underline"
                        >
                          {peer.symbol}
                        </button>
                      ) : (
                        <span className="font-semibold text-foreground">{peer.symbol}</span>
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
                          'px-2 py-1.5 text-right whitespace-nowrap',
                          col.isPrimary && 'bg-sky-50/30',
                          isAuthored && 'italic text-amber-900',
                          isMissing && 'text-muted-foreground',
                        )}
                      >
                        {formatCellValue(cell.value, col.format)}
                        {isAuthored && (
                          <sup className="ml-0.5 text-[9px] font-semibold not-italic text-amber-700" aria-label="档案手填快照">
                            †
                          </sup>
                        )}
                      </td>
                    )
                  })}
                  <td className="px-2 py-1.5 whitespace-nowrap">
                    <div className="flex items-center gap-1.5">
                      {peer.in_tb ? (
                        <span className="inline-flex rounded border border-emerald-200 bg-emerald-50 px-1.5 py-0 text-[10px] text-emerald-900">
                          TB 实时{peer.as_of ? ` · ${peer.as_of}` : ''}
                        </span>
                      ) : hasAuthored ? (
                        <span className="inline-flex rounded border border-dashed border-amber-300 bg-amber-50 px-1.5 py-0 text-[10px] text-amber-900">
                          档案手填{authoredDate ? ` · ${authoredDate}` : ''}
                        </span>
                      ) : (
                        <span className="inline-flex rounded border border-neutral-200 bg-neutral-50 px-1.5 py-0 text-[10px] text-muted-foreground">
                          未入库
                        </span>
                      )}
                      {!inWatch && (
                        <button
                          type="button"
                          disabled={isBusy}
                          onClick={() => onAddPeer(peer.symbol)}
                          className="inline-flex items-center gap-0.5 rounded border border-neutral-300 bg-background px-1.5 py-0.5 text-[10px] font-medium text-foreground hover:bg-neutral-100 disabled:opacity-50"
                        >
                          <Plus className="h-2.5 w-2.5" aria-hidden="true" />
                          <span>{isBusy ? '加入中…' : '加入观察池'}</span>
                        </button>
                      )}
                    </div>
                  </td>
                </tr>
              )
            })}

            {/* Live-only Peer Median summary row */}
            {livePeerCount > 0 && (
              <tr className="border-t-2 border-neutral-200 bg-neutral-50/70 font-medium text-neutral-700">
                <td className="px-2 py-1.5 whitespace-nowrap">TB 实时同业中位</td>
                <td className="px-2 py-1.5 whitespace-nowrap text-[10px] text-muted-foreground">
                  {livePeerCount} 只入库
                </td>
                {columns.map((col) => (
                  <td
                    key={col.key}
                    className={cn(
                      'px-2 py-1.5 text-right whitespace-nowrap',
                      col.isPrimary && 'bg-sky-50/50 font-semibold text-foreground',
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
          † 标注为研究档案手填快照（悬停查看 <code className="rounded bg-neutral-100 px-1">as_of</code> 截至日），仅作参考，不参与「TB 实时同业中位」计算；TB 库内标的出现负盈利或缺失财务项时严格展示 <code className="rounded bg-neutral-100 px-1">N/A</code>，绝不用旧快照掩盖亏损。
        </p>
      )}
    </section>
  )
}
