import type {
  ExpiryChainSummaryModel,
  OpexContextModel,
  OptionsStructurePanelModel,
  OptionsVolumePcrRowModel,
} from '@/api/queries'
import { DataTable, type DataTableColumn, StatusBadge, type StatusBadgeTone } from '@/components/Primitives'
import { TelemetryPlate } from '@/components/TelemetryPlate'
import { cn } from '@/lib/utils'
import { isNum } from '@/pages/market/marketFormat'

const DEFAULT_CHAIN_NOTE =
  '尚未接入全量期权链快照（full_chain）；GEX、Gamma Flip、Call/Put Wall 与 Max Pain 均保持空值，不作虚构估算。'

const OPEX_WINDOW_META: Record<OpexContextModel['opex_window'], { label: string; tone: StatusBadgeTone }> = {
  opex_day: { label: 'OPEX 当日', tone: 'warn' },
  opex_week: { label: 'OPEX 当周', tone: 'info' },
  post_opex: { label: 'OPEX 后过渡期', tone: 'neutral' },
  mid_cycle: { label: '周期中段', tone: 'neutral' },
}

const EXPLAINER_STEPS: readonly string[] = [
  '顶部 OPEX 上下文提示月度期权到期窗口与刚结算到期日；大量合约到期解绑后，做市商 Gamma 锁定效应减弱，市场更容易出现正负 Gamma 体制切换。',
  'SPY / QQQ / IWM 的成交量 PCR（Put ÷ Call Volume）彼此独立展示，不作跨标的混合均值；可辅以 1Y 分位观察单日对冲热度。',
  '仅当系统接入真实全量期权链（full_chain）快照时才计算并展示 Net GEX、Gamma Flip、Call/Put Wall 与 Max Pain；缺链状态严格留空并提示原因。',
]

function fmtInt(v: number | null | undefined): string {
  if (!isNum(v)) return '—'
  return Math.round(v).toLocaleString('en-US')
}

function fmtNum(v: number | null | undefined, digits = 2): string {
  return isNum(v) ? v.toFixed(digits) : '—'
}

function fmtSignedBn(v: number | null | undefined): string {
  if (!isNum(v)) return '—'
  return `${v > 0 ? '+' : ''}${v.toFixed(2)}B`
}

const PER_EXPIRY_COLS: readonly DataTableColumn<ExpiryChainSummaryModel>[] = [
  { id: 'expiry', header: '到期日', render: (r) => <span className="font-mono font-medium text-primary">{r.expiry}</span> },
  { id: 'call_oi', header: 'Call OI', numeric: true, render: (r) => <span className="font-mono text-secondary">{fmtInt(r.call_oi)}</span> },
  { id: 'put_oi', header: 'Put OI', numeric: true, render: (r) => <span className="font-mono text-secondary">{fmtInt(r.put_oi)}</span> },
  { id: 'oi_pcr', header: 'OI PCR', numeric: true, render: (r) => <span className="font-mono text-primary">{fmtNum(r.oi_pcr, 2)}</span> },
  {
    id: 'net_gex_bn',
    header: 'Net GEX ($B)',
    numeric: true,
    render: (r) => (
      <span className={cn('font-mono font-medium', r.net_gex_bn > 0 ? 'text-pos' : r.net_gex_bn < 0 ? 'text-neg' : 'text-secondary')}>
        {fmtSignedBn(r.net_gex_bn)}
      </span>
    ),
  },
  { id: 'call_wall', header: 'Call Wall', numeric: true, render: (r) => <span className="font-mono text-secondary">{fmtNum(r.call_wall, 1)}</span> },
  { id: 'put_wall', header: 'Put Wall', numeric: true, render: (r) => <span className="font-mono text-secondary">{fmtNum(r.put_wall, 1)}</span> },
  { id: 'max_pain', header: 'Max Pain', numeric: true, render: (r) => <span className="font-mono text-secondary">{fmtNum(r.max_pain, 1)}</span> },
]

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

      {/* Translucent Call vs Put Volume Split Bar */}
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
          {callShare != null && putShare != null ? (
            <>
              <span
                className="h-full bg-emerald-600/35 transition-[width] duration-300"
                style={{ width: `${callShare.toFixed(1)}%` }}
              />
              <span className="h-full w-px shrink-0 bg-white/90" />
              <span
                className="h-full bg-rose-600/35 transition-[width] duration-300"
                style={{ width: `${putShare.toFixed(1)}%` }}
              />
            </>
          ) : null}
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
  const expiries = optionsStructure?.expiries ?? []
  const visibleExpiries = expiries.slice(0, 6)
  const extraExpiries = Math.max(0, expiries.length - visibleExpiries.length)
  const chainAvailable = optionsStructure?.chain_available === true
  const perExpiry = optionsStructure?.per_expiry ?? []
  const chainNote = optionsStructure?.chain_note?.trim() || DEFAULT_CHAIN_NOTE

  return (
    <div data-testid="options-structure-card">
      <TelemetryPlate
        title={compact ? 'OPEX 与期权结构' : '期权成交结构、OPEX 与链上 Greeks'}
        ariaLabel="期权成交结构、OPEX 与链上 Greeks"
        subtitle={subtitle}
        explainerTitle="期权成交结构、OPEX 与链上 Greeks · 怎么看"
        explainerSteps={EXPLAINER_STEPS}
      >
        <div className="flex flex-col gap-3.5">
          {/* OPEX Context Well */}
          <div
            data-testid="options-opex-context"
            className="tb-porcelain flex flex-col gap-2 px-3.5 py-3 text-xs tabular-nums"
          >
            {opex && opexMeta ? (
              <>
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <StatusBadge tone={opexMeta.tone}>{opexMeta.label}</StatusBadge>
                    <span className="font-mono text-warn font-semibold">
                      D-{opex.days_to_opex}
                    </span>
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
                {opex.regime_explainer_zh && (
                  <p className="border-t border-border pt-2 leading-relaxed text-secondary">
                    {opex.regime_explainer_zh}
                  </p>
                )}
              </>
            ) : (
              <p className="text-muted">暂无 OPEX 月度到期日历上下文。</p>
            )}
          </div>

          {/* Independent ETF Volume PCR Split-Bar Cards */}
          <div className="flex flex-col gap-2">
            <span className="text-xs font-medium tracking-[0.04em] text-muted">
              独立 ETF 期权成交量 PCR
            </span>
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

          {/* Upcoming Expiries Pills (6 visible + +N) */}
          {visibleExpiries.length > 0 && (
            <div className="tb-porcelain flex flex-col gap-2 px-3.5 py-2.5 text-xs tabular-nums">
              <div className="flex items-center justify-between gap-2">
                <span className="text-muted">近期到期日</span>
                {optionsStructure?.expiries_as_of && (
                  <span className="font-mono text-xs text-muted">
                    截至 {optionsStructure.expiries_as_of}
                  </span>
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

          {/* Full-Chain Greeks Section */}
          <div data-testid="options-chain-section" className="flex flex-col gap-2.5 border-t border-border pt-3">
            {chainAvailable && optionsStructure ? (
              <>
                <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-secondary tabular-nums">
                  <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1">
                    <span className="font-medium text-primary">全量期权链 Greeks 快照</span>
                    {optionsStructure.chain_source && (
                      <span className="rounded border border-border bg-elevated px-1.5 py-0.5 font-mono text-xs text-secondary">
                        {optionsStructure.chain_source}
                      </span>
                    )}
                    {isNum(optionsStructure.chain_spot) && (
                      <span className="font-mono">
                        Spot {optionsStructure.chain_spot.toFixed(2)}
                      </span>
                    )}
                    {optionsStructure.basis && (
                      <span className="font-mono text-muted">{optionsStructure.basis}</span>
                    )}
                  </div>
                  <span className="font-mono text-muted">截至 {optionsStructure.chain_as_of ?? '—'}</span>
                </div>

                <div className={cn('grid grid-cols-2 gap-2.5 tabular-nums', !compact && 'sm:grid-cols-3 lg:grid-cols-6')}>
                  <div className="tb-porcelain flex flex-col gap-0.5 px-3 py-2">
                    <span className="text-xs text-muted">Net GEX</span>
                    <span
                      className={cn(
                        'font-mono text-table font-semibold',
                        !isNum(optionsStructure.total_net_gex_bn)
                          ? 'text-muted'
                          : optionsStructure.total_net_gex_bn > 0
                            ? 'text-pos'
                            : optionsStructure.total_net_gex_bn < 0
                              ? 'text-neg'
                              : 'text-primary',
                      )}
                    >
                      {fmtSignedBn(optionsStructure.total_net_gex_bn)}
                    </span>
                  </div>
                  <div className="tb-porcelain flex flex-col gap-0.5 px-3 py-2">
                    <span className="text-xs text-muted">Gamma Flip</span>
                    <span className={cn('font-mono text-table font-semibold', isNum(optionsStructure.gamma_flip) ? 'text-warn' : 'text-muted')}>
                      {fmtNum(optionsStructure.gamma_flip, 1)}
                    </span>
                  </div>
                  <div className="tb-porcelain flex flex-col gap-0.5 px-3 py-2">
                    <span className="text-xs text-muted">Call Wall</span>
                    <span className={cn('font-mono text-table font-semibold', isNum(optionsStructure.call_wall) ? 'text-primary' : 'text-muted')}>
                      {fmtNum(optionsStructure.call_wall, 1)}
                    </span>
                  </div>
                  <div className="tb-porcelain flex flex-col gap-0.5 px-3 py-2">
                    <span className="text-xs text-muted">Put Wall</span>
                    <span className={cn('font-mono text-table font-semibold', isNum(optionsStructure.put_wall) ? 'text-primary' : 'text-muted')}>
                      {fmtNum(optionsStructure.put_wall, 1)}
                    </span>
                  </div>
                  <div className="tb-porcelain flex flex-col gap-0.5 px-3 py-2">
                    <span className="text-xs text-muted">Max Pain</span>
                    <span className={cn('font-mono text-table font-semibold', isNum(optionsStructure.max_pain) ? 'text-primary' : 'text-muted')}>
                      {fmtNum(optionsStructure.max_pain, 1)}
                    </span>
                  </div>
                  <div className="tb-porcelain flex flex-col gap-0.5 px-3 py-2">
                    <span className="text-xs text-muted">OI PCR</span>
                    <span className={cn('font-mono text-table font-semibold', isNum(optionsStructure.oi_pcr) ? 'text-primary' : 'text-muted')}>
                      {fmtNum(optionsStructure.oi_pcr, 2)}
                    </span>
                  </div>
                </div>

                {perExpiry.length > 0 && (
                  <div className="tb-porcelain overflow-x-auto">
                    <DataTable
                      columns={PER_EXPIRY_COLS}
                      rows={perExpiry}
                      getRowKey={(r) => r.expiry}
                      stickyHeader={false}
                    />
                  </div>
                )}
              </>
            ) : (
              <div className="tb-porcelain flex flex-col gap-2 px-3.5 py-3 text-xs leading-relaxed text-secondary">
                <span className="font-medium text-primary">full_chain Greeks</span>
                <p>{chainNote}</p>
              </div>
            )}
          </div>
        </div>
      </TelemetryPlate>
    </div>
  )
}
