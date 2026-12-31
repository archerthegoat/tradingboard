import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AlertTriangle,
  ArrowLeft,
  PanelRightOpen,
  RefreshCw,
  Search,
  Sparkles,
  Terminal,
} from 'lucide-react'
import { type FormEvent, useMemo, useState } from 'react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router'
import {
  ApiError,
  type MultipleMetricKey,
  type NewsBriefItem,
  type ValuationHarnessResponse,
  valuationHarnessQuery,
  valuationHistoryQuery,
} from '@/api/queries'
import {
  aiHealthQueryOptions,
  proposeSidecarAction,
  type SidecarActionProposal,
  SidecarApiError,
} from '@/api/sidecar'
import { AiActionConfirmCard } from '@/components/AiActionConfirmCard'
import { useAiWorkspace, useReportAiContext } from '@/components/AiWorkspaceContext'
import { ModuleCard } from '@/components/ModuleCard'
import { PageSkeleton, StatusBadge } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { price } from '@/lib/format'
import {
  ArchetypeScorecardSection,
  BubbleDiagnosticsSection,
  DcfAndOverridesSection,
  HistoryAndCatalystsSection,
} from './ValuationDeskBlocks'
import {
  ARCHETYPE_LABELS_ZH,
  ARCHETYPE_TONE,
  BUBBLE_VERDICT_META,
  buildDraftFromOverrides,
  CAPEX_PROFILE_LABELS_ZH,
  ESTIMATES_STATUS_META_ZH,
  fmtUsdCompact,
  humanizeFactsSource,
  isFinNum,
  isValidUsValuationTicker,
  normalizeValuationTicker,
  type OverrideDraftFormState,
  parseDraftToSearchParams,
  parseOverridesFromSearchParams,
  selectDefaultHistoryTab,
} from './valuationDeskUtils'

function buildFourDriverPrompt(symbol: string): string {
  return `请调用 tb_get_ticker_valuation_bundle 读取 ${symbol} 的确定性估值与泡沫体检事实及近期 SEC 8-K / 新闻催化，严格引用反向 DCF 隐含增速与 Bear/Base/Bull 估值带（绝不虚构单点目标价），将近期催化逐条映射至 Mauboussin 四大价值驱动（增长持续性、稳态利润率上限、资本与股权激励再投资效率、折现率与护城河），并输出「多头证据 | 空头反证 | 量化证伪触发条件」三联结论。`
}

export function ValuationDeskPage() {
  const { symbol: rawParamSymbol = '' } = useParams()
  const symbol = normalizeValuationTicker(rawParamSymbol)
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const [searchParams, setSearchParams] = useSearchParams()
  const { openCopilot } = useAiWorkspace()
  const { openQuickFact } = useQuickFact()

  const committedOverrides = useMemo(
    () => parseOverridesFromSearchParams(searchParams),
    [searchParams],
  )
  const searchStr = searchParams.toString()
  const currentRoute = `/valuation/${encodeURIComponent(symbol)}${searchStr ? `?${searchStr}` : ''}`

  useReportAiContext({
    page: 'valuation',
    subTab: null,
    focusSymbol: symbol || null,
  })

  const [switcherInput, setSwitcherInput] = useState(symbol)
  const [switcherError, setSwitcherError] = useState<string | null>(null)
  const [clientFormError, setClientFormError] = useState<string | null>(null)

  const harnessQ = useQuery({
    ...valuationHarnessQuery(symbol, committedOverrides),
    enabled: Boolean(symbol),
  })

  // Retain last valid response for the active symbol so HTTP 422 override errors render inline without blanking the desk.
  const [lastValidBySym, setLastValidBySym] = useState<{
    symbol: string
    data: ValuationHarnessResponse
  } | null>(null)

  const currentHarnessData =
    harnessQ.data && harnessQ.data.symbol === symbol ? harnessQ.data : null

  if (currentHarnessData && lastValidBySym?.data !== currentHarnessData) {
    setLastValidBySym({ symbol, data: currentHarnessData })
  }

  const cachedBaseData = queryClient.getQueryData<ValuationHarnessResponse>(
    valuationHarnessQuery(symbol).queryKey,
  )
  const activeData: ValuationHarnessResponse | null =
    currentHarnessData ??
    (lastValidBySym?.symbol === symbol ? lastValidBySym.data : null) ??
    (cachedBaseData?.symbol === symbol ? cachedBaseData : null) ??
    null

  const isUnhydrated = Boolean(activeData && activeData.valuation_facts === null)

  const historyQ = useQuery({
    ...valuationHistoryQuery(symbol, committedOverrides.as_of),
    enabled: Boolean(symbol) && Boolean(activeData) && activeData?.symbol === symbol && !isUnhydrated,
  })
  const currentHistoryData =
    historyQ.data && historyQ.data.symbol === symbol ? historyQ.data : null

  const sidecarHealthQ = useQuery(aiHealthQueryOptions)
  const sidecarOnline = Boolean(
    sidecarHealthQ.data?.status === 'ok' && sidecarHealthQ.data?.tb_reachable,
  )

  const [draft, setDraft] = useState<OverrideDraftFormState>(() =>
    buildDraftFromOverrides(committedOverrides, activeData?.price),
  )

  // Re-sync draft inputs whenever URL search params or symbol change (or when price first arrives for Fwd P/E helper).
  const committedKey = `${symbol}|${searchStr}|${activeData?.price ?? 'na'}`
  const [lastSyncedKey, setLastSyncedKey] = useState(committedKey)
  if (committedKey !== lastSyncedKey) {
    setLastSyncedKey(committedKey)
    setDraft(buildDraftFromOverrides(committedOverrides, activeData?.price))
    setClientFormError(null)
  }

  const defaultHistMetric = activeData
    ? selectDefaultHistoryTab(activeData.archetype.archetype)
    : 'ev_sales'
  const [metricChoice, setMetricChoice] = useState<{
    symbol: string
    metric: MultipleMetricKey
  } | null>(null)
  const selectedHistoryMetric: MultipleMetricKey =
    metricChoice?.symbol === symbol ? metricChoice.metric : defaultHistMetric

  // Ring-1 proposal state for unhydrated symbol watchlist sync
  const [proposingSync, setProposingSync] = useState(false)
  const [syncProposal, setSyncProposal] = useState<SidecarActionProposal | null>(null)
  const [syncProposalError, setSyncProposalError] = useState<string | null>(null)

  const [lastSymbol, setLastSymbol] = useState(symbol)
  if (lastSymbol !== symbol) {
    setLastSymbol(symbol)
    setSwitcherInput(symbol)
    setSwitcherError(null)
    setSyncProposal(null)
    setSyncProposalError(null)
    setProposingSync(false)
  }

  const handleTickerSwitch = (e: FormEvent) => {
    e.preventDefault()
    const target = normalizeValuationTicker(switcherInput)
    if (!isValidUsValuationTicker(target)) {
      setSwitcherError('请输入有效美股代码（如 PANW、CRWD、NVDA、MSFT、JPM、BRK-B）')
      return
    }
    setSwitcherError(null)
    const asOfParam = committedOverrides.as_of
      ? `?as_of=${encodeURIComponent(committedOverrides.as_of)}`
      : ''
    void navigate(`/valuation/${encodeURIComponent(target)}${asOfParam}`)
  }

  const handleApplyOverrides = (e: FormEvent) => {
    e.preventDefault()
    const { nextParams, error } = parseDraftToSearchParams(draft, searchParams, activeData?.price)
    if (error) {
      setClientFormError(error)
      return
    }
    setClientFormError(null)
    setSearchParams(nextParams, { replace: false })
  }

  const handleResetOverrides = () => {
    const next = new URLSearchParams()
    if (committedOverrides.as_of) {
      next.set('as_of', committedOverrides.as_of)
    }
    setClientFormError(null)
    setSearchParams(next, { replace: false })
  }

  const handleProposeWatchlistSync = async () => {
    if (!symbol || proposingSync) return
    setProposingSync(true)
    setSyncProposalError(null)
    try {
      const created = await proposeSidecarAction('propose_watchlist_sync', {
        watch: [symbol],
      })
      setSyncProposal(created)
    } catch (err) {
      const msg =
        err instanceof SidecarApiError
          ? err.detail
          : err instanceof Error && err.message.trim()
            ? err.message.trim()
            : '生成自选同步确认卡失败'
      setSyncProposalError(msg)
    } finally {
      setProposingSync(false)
    }
  }

  const handleAskCatalystDsh = (item: NewsBriefItem) => {
    openCopilot({
      focusSymbol: symbol,
      prompt: `请结合 ${symbol} 当前估值与泡沫体检事实，评估这条催化（「${item.title}」，来源：${item.source_name ?? '新闻简报'}）对 Mauboussin 四大价值驱动（增长持续性、稳态利润率上限、资本/SBC效率、折现率与护城河）是短期噪音还是结构性改变，并给出证伪观测点。`,
    })
  }

  const backend422Message =
    harnessQ.isError && harnessQ.error instanceof ApiError && harnessQ.error.status === 422
      ? harnessQ.error.message
      : harnessQ.isError && activeData
        ? harnessQ.error instanceof Error
          ? harnessQ.error.message
          : '调参重算失败'
        : null

  const inlineOverrideError = clientFormError ?? backend422Message

  if ((harnessQ.isPending || harnessQ.isFetching) && !activeData) {
    return (
      <main className="min-h-0 flex-1 overflow-y-auto overscroll-y-contain pb-24">
        <div className="mx-auto max-w-[1360px] px-4 pt-5 sm:px-7 sm:pt-6">
          <PageSkeleton />
        </div>
      </main>
    )
  }

  if (!activeData) {
    const errMsg =
      harnessQ.error instanceof Error ? harnessQ.error.message : '未能读取该标的估值体检数据'
    return (
      <main className="min-h-0 flex-1 overflow-y-auto overscroll-y-contain pb-24 text-primary">
        <div className="mx-auto flex max-w-[1360px] flex-col gap-4 px-4 pt-5 sm:px-7 sm:pt-6">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <Link
              to="/radar"
              className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-surface px-3 py-1.5 text-xs font-medium text-secondary hover:bg-hover hover:text-primary"
            >
              <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
              <span>返回今日决策</span>
            </Link>
            <form onSubmit={handleTickerSwitch} className="flex items-center gap-2">
              <input
                type="text"
                aria-label="切换估值体检标的代码"
                value={switcherInput}
                onChange={(e) => setSwitcherInput(e.target.value.toUpperCase())}
                placeholder="输入代码回车切换，如 PANW / CRWD / NVDA / MSFT / JPM"
                className="h-8 w-64 rounded-lg border border-border-strong bg-surface px-3 font-mono text-xs text-primary outline-none placeholder:font-sans placeholder:text-muted focus:border-info"
              />
              <button
                type="submit"
                className="inline-flex h-8 items-center rounded-lg border border-border-strong bg-elevated px-3 text-xs font-medium text-primary hover:bg-hover"
              >
                切换
              </button>
            </form>
          </div>
          <div
            role="alert"
            data-testid="valuation-fatal-error"
            className="tb-plate flex flex-wrap items-center justify-between gap-3 border-l-2 border-l-neg p-5 text-xs text-neg"
          >
            <span>
              {symbol || '未知代码'} 估值体检读取失败：{errMsg}
            </span>
            {searchStr && (
              <button
                type="button"
                onClick={handleResetOverrides}
                className="inline-flex h-8 items-center gap-1 rounded-md border border-border-strong bg-surface px-3 text-xs font-medium text-primary hover:bg-hover"
              >
                重置查询参数
              </button>
            )}
          </div>
        </div>
      </main>
    )
  }

  const arch = activeData.archetype
  const archLabel = arch.archetype_label || ARCHETYPE_LABELS_ZH[arch.archetype]
  const archTone = ARCHETYPE_TONE[arch.archetype] ?? 'neutral'
  const capexLabel = arch.capex_profile ? CAPEX_PROFILE_LABELS_ZH[arch.capex_profile] : null
  const verdictMeta =
    BUBBLE_VERDICT_META[activeData.bubble_diagnostics.bubble_verdict] ??
    BUBBLE_VERDICT_META.insufficient_data
  const estMeta =
    ESTIMATES_STATUS_META_ZH[activeData.estimates_status.status] ??
    ESTIMATES_STATUS_META_ZH.missing_consensus
  const isFinancial = arch.archetype === 'FINANCIAL'

  return (
    <main
      aria-label={`${symbol} 估值与泡沫体检台`}
      className="min-h-0 flex-1 overflow-y-auto overscroll-y-contain pb-24 text-primary"
    >
      <div className="mx-auto flex max-w-[1360px] flex-col gap-5 px-4 pt-5 sm:gap-6 sm:px-7 sm:pt-6">
        {/* Top Navigation, Zero-Watchlist Ticker Switcher & Action Bar */}
        <header className="flex flex-col gap-2.5">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-2.5">
              <Link
                to="/radar"
                data-testid="valuation-back-link"
                className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-border bg-surface px-3 text-xs font-medium text-secondary transition-colors hover:bg-hover hover:text-primary"
              >
                <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
                <span>返回今日决策</span>
              </Link>

              <form
                onSubmit={handleTickerSwitch}
                data-testid="valuation-ticker-switcher"
                className="flex items-center gap-1.5"
              >
                <div className="relative flex items-center">
                  <Search
                    className="pointer-events-none absolute left-2.5 h-3.5 w-3.5 text-muted"
                    aria-hidden="true"
                  />
                  <input
                    type="text"
                    data-testid="valuation-ticker-input"
                    aria-label="切换估值体检标的代码"
                    value={switcherInput}
                    onChange={(e) => {
                      setSwitcherInput(e.target.value.toUpperCase())
                      if (switcherError) setSwitcherError(null)
                    }}
                    placeholder="输入代码回车切换，如 PANW / CRWD / NVDA / MSFT / JPM"
                    className="h-8 w-64 rounded-lg border border-border-strong bg-surface pr-2.5 pl-8 font-mono text-xs uppercase text-primary outline-none placeholder:font-sans placeholder:normal-case placeholder:text-muted focus:border-info sm:w-80"
                  />
                </div>
                <button
                  type="submit"
                  className="inline-flex h-8 shrink-0 items-center rounded-lg border border-border-strong bg-elevated px-3 text-xs font-medium text-primary transition-colors hover:bg-hover"
                >
                  切换标的
                </button>
              </form>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                data-testid="valuation-open-quickfact-btn"
                onClick={() => openQuickFact(symbol)}
                className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-border-strong bg-surface px-3 text-xs font-medium text-secondary transition-colors hover:bg-hover hover:text-primary"
              >
                <PanelRightOpen className="h-3.5 w-3.5" aria-hidden="true" />
                <span>技术快照抽屉</span>
              </button>
              <button
                type="button"
                data-testid="valuation-dsh-deep-btn"
                onClick={() =>
                  openCopilot({
                    focusSymbol: symbol,
                    prompt: buildFourDriverPrompt(symbol),
                  })
                }
                className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-info/40 bg-info/[0.10] px-3.5 text-xs font-semibold text-info transition-colors hover:bg-info/20 hover:text-primary"
              >
                <Sparkles className="h-3.5 w-3.5" aria-hidden="true" />
                <span>DSH 结合新闻四驱动深研</span>
              </button>
            </div>
          </div>

          {switcherError && (
            <p role="alert" className="m-0 text-xs text-neg">
              {switcherError}
            </p>
          )}
        </header>

        {/* Hero Identity & Verdict Strip (Draggable to DSH) */}
        <ModuleCard
          moduleId={`valuation:verdict:${symbol}`}
          kind="valuation_verdict_strip"
          title={`${symbol}${activeData.name && activeData.name !== symbol ? ` · ${activeData.name}` : ''} — 商业分型与泡沫总评`}
          subtitle={
            activeData.data_date
              ? `最新财报期末 ${activeData.data_date} · 行情截至 ${activeData.as_of ?? '—'}`
              : activeData.as_of
                ? `行情截至 ${activeData.as_of}`
                : '按需点时估值体检'
          }
          asOf={activeData.as_of ?? null}
          route={currentRoute}
          symbols={[symbol]}
          testId="valuation-verdict-card"
          actions={
            <div className="flex flex-wrap items-center gap-1.5">
              <StatusBadge tone={archTone}>{archLabel}</StatusBadge>
              {capexLabel && <StatusBadge tone="neutral">{capexLabel}</StatusBadge>}
              <span data-testid="valuation-overall-verdict-pill">
                <StatusBadge tone={verdictMeta.tone}>泡沫诊断：{verdictMeta.label}</StatusBadge>
              </span>
            </div>
          }
          getContext={() => ({
            symbol,
            name: activeData.name ?? null,
            price: activeData.price ?? null,
            market_cap_usd: activeData.market_cap ?? null,
            enterprise_value_usd: activeData.enterprise_value ?? null,
            archetype_zh: archLabel,
            bubble_verdict_zh: verdictMeta.label,
            facts_source: humanizeFactsSource(activeData.facts_source),
            data_date: activeData.data_date ?? null,
          })}
        >
          <div className="space-y-4 text-xs tabular-nums">
            {/* Key Identity KPI Row */}
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
              <div className="rounded-xl border border-border bg-elevated/60 px-3.5 py-2.5">
                <div className="text-muted">最新收盘价</div>
                <div className="mt-0.5 font-mono text-base font-semibold text-primary">
                  {isFinNum(activeData.price) ? `$${price(activeData.price)}` : '—'}
                </div>
              </div>

              <div className="rounded-xl border border-border bg-elevated/60 px-3.5 py-2.5">
                <div className="text-muted">总市值</div>
                <div className="mt-0.5 font-mono text-base font-semibold text-primary">
                  {fmtUsdCompact(activeData.market_cap)}
                </div>
              </div>

              <div
                data-testid="valuation-header-ev-tile"
                className="rounded-xl border border-border bg-elevated/60 px-3.5 py-2.5"
              >
                <div className="text-muted">企业价值 (EV)</div>
                {isFinancial ? (
                  <div className="mt-1">
                    <StatusBadge tone="info">金融负债属经营端（不适用 EV）</StatusBadge>
                  </div>
                ) : (
                  <div className="mt-0.5 font-mono text-base font-semibold text-primary">
                    {fmtUsdCompact(activeData.enterprise_value)}
                  </div>
                )}
              </div>

              <div className="rounded-xl border border-border bg-elevated/60 px-3.5 py-2.5">
                <div className="text-muted">法定财报源</div>
                <div className="mt-1 flex flex-wrap items-center gap-1.5">
                  <StatusBadge tone={activeData.facts_source ? 'pos' : 'neutral'}>
                    {humanizeFactsSource(activeData.facts_source)}
                  </StatusBadge>
                </div>
              </div>

              <div className="rounded-xl border border-border bg-elevated/60 px-3.5 py-2.5">
                <div className="text-muted">前瞻预期口径</div>
                <div className="mt-1 flex flex-wrap items-center gap-1.5">
                  <StatusBadge tone={estMeta.tone}>{estMeta.label}</StatusBadge>
                </div>
              </div>
            </div>

            {/* 1-Sentence Plain-Chinese Archetype Summary & Disclosure */}
            <div className="rounded-xl border border-border bg-canvas/60 px-4 py-3 leading-relaxed">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-semibold text-primary">商业模式与定价主锚说明：</span>
                <span className="text-secondary">{arch.archetype_summary}</span>
              </div>
              <p className="mt-1 mb-0 text-xs text-muted">
                {activeData.estimates_status.disclosure_zh}
              </p>
            </div>

            {(activeData.limitations?.length ?? 0) > 0 && (
              <div className="flex items-start gap-2 rounded-lg border border-warn/30 bg-warn/[0.05] px-3.5 py-2.5 text-xs text-secondary">
                <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-warn" aria-hidden="true" />
                <ul className="m-0 list-disc space-y-0.5 pl-4">
                  {(activeData.limitations ?? []).map((lim, idx) => (
                    <li key={idx}>{lim}</li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        </ModuleCard>

        {/* Graceful Empty / Unhydrated State for ETFs, Indices, or Unsynced Tickers */}
        {isUnhydrated ? (
          <section
            aria-label="未入库或非公司财报标的提示"
            data-testid="valuation-unhydrated-card"
            className="tb-plate space-y-4 p-6 text-xs"
          >
            <div className="space-y-1.5">
              <div className="flex flex-wrap items-center gap-2">
                <h2 className="text-sm font-semibold text-primary">
                  {symbol} 当前缺少本地 SEC EDGAR 公司财报事实
                </h2>
                <StatusBadge tone="neutral">零猜测留空保护</StatusBadge>
              </div>
              <p className="m-0 leading-relaxed text-secondary">
                若该标的为宽基/行业 ETF 或宏观指数，因其不存在公司级利润表与自由现金流，系统按设计暂停企业估值分型（可点击右上角「技术快照抽屉」检视技术面）。若该标的为尚未同步财报的美股个股，无需长期加入核心持仓池，按需补拉一次日线与 SEC 10-K/10-Q/8-K 即可立即启用全套体检。
              </p>
            </div>

            <div className="rounded-xl border border-border bg-canvas/75 p-4">
              <div className="flex items-center gap-1.5 font-semibold text-primary">
                <Terminal className="h-3.5 w-3.5 text-info" aria-hidden="true" />
                <span>按需补拉单票日线 + SEC EDGAR 财报 + 8-K/新闻催化（命令行）</span>
              </div>
              <code
                data-testid="valuation-cli-hydrate-hint"
                className="mt-2 block select-all rounded-lg border border-border bg-surface px-3 py-2 font-mono text-xs text-primary"
              >
                tb data sync-symbols {symbol} --scopes bars,edgar,calendar,news
              </code>
            </div>

            {sidecarOnline ? (
              <div className="space-y-3 rounded-xl border border-info/30 bg-info/[0.05] p-4">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div className="space-y-0.5">
                    <div className="font-semibold text-primary">
                      DSH Sidecar 在线 · 一键生成观察池同步提案（Ring 1 人工确认）
                    </div>
                    <p className="m-0 text-xs text-secondary">
                      将 {symbol} 加入观察名单（watch）以便日常增量同步自动维护该标的财报与价格。
                    </p>
                  </div>
                  <button
                    type="button"
                    data-testid="valuation-propose-sync-btn"
                    disabled={proposingSync}
                    onClick={() => void handleProposeWatchlistSync()}
                    className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-info/45 bg-info/15 px-3.5 text-xs font-semibold text-info transition-colors hover:bg-info/25 hover:text-primary disabled:opacity-50"
                  >
                    <RefreshCw
                      className={proposingSync ? 'h-3.5 w-3.5 animate-spin' : 'h-3.5 w-3.5'}
                      aria-hidden="true"
                    />
                    <span>{proposingSync ? '正在生成确认卡…' : `生成 ${symbol} 观察同步确认卡`}</span>
                  </button>
                </div>
                {syncProposalError && (
                  <div role="alert" className="text-xs text-neg">
                    {syncProposalError}
                  </div>
                )}
                {syncProposal && <AiActionConfirmCard proposal={syncProposal} />}
              </div>
            ) : (
              <p className="m-0 text-xs text-muted">
                当前 DSH 辅助侧车离线；请在终端执行上方{' '}
                <code className="font-mono text-secondary">tb data sync-symbols</code> 命令补拉后刷新本页。
              </p>
            )}
          </section>
        ) : (
          <>
            {/* Block 1: 4-Pillar Bubble Diagnostics */}
            <BubbleDiagnosticsSection
              symbol={symbol}
              asOf={activeData.as_of ?? null}
              route={currentRoute}
              data={activeData}
            />

            {/* Block 2: Archetype-Aware Metric Scorecard */}
            <ArchetypeScorecardSection
              symbol={symbol}
              asOf={activeData.as_of ?? null}
              route={currentRoute}
              data={activeData}
            />

            {/* Block 3: Fixed 3-Scenario DCF, WACC/Equity Duration & Pure-GET Overrides */}
            <DcfAndOverridesSection
              symbol={symbol}
              asOf={activeData.as_of ?? null}
              route={currentRoute}
              data={activeData}
              committedOverrides={committedOverrides}
              draft={draft}
              onDraftChange={(next) => {
                setDraft(next)
                if (clientFormError) setClientFormError(null)
              }}
              onApplySubmit={handleApplyOverrides}
              onResetOverrides={handleResetOverrides}
              inlineError={inlineOverrideError}
              isFetchingOverrides={harnessQ.isFetching}
            />

            {/* Block 4: 5Y Historical Multiple Chart & Recent SEC 8-K / News Catalysts */}
            <HistoryAndCatalystsSection
              symbol={symbol}
              asOf={activeData.as_of ?? null}
              route={currentRoute}
              data={activeData}
              historyData={currentHistoryData}
              historyLoading={historyQ.isPending || (historyQ.isFetching && !currentHistoryData)}
              selectedMetric={selectedHistoryMetric}
              onSelectMetric={(next) => setMetricChoice({ symbol, metric: next })}
              onAskCatalystDsh={handleAskCatalystDsh}
            />
          </>
        )}
      </div>
    </main>
  )
}
