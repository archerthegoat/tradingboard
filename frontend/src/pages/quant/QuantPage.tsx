import { useQuery } from '@tanstack/react-query'
import { ArrowLeft, ArrowRight, ChevronDown, ChevronRight, Clock, Lock, ShieldAlert, ShieldCheck, X } from 'lucide-react'
import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router'
import {
  type CatalogItem,
  type EventPrompt,
  eventsQuery,
  eventsRadarQuery,
  eventTrialsQuery,
  marketQuery,
  researchInboxQuery,
  type StrategyRecordModel,
  strategiesQuery,
  strategyTrialsQuery,
} from '@/api/queries'
import { useReportAiContext } from '@/components/AiWorkspaceContext'
import {
  type MethodologyItem,
  MethodologyPopover,
  type ObsidianBadgeTone,
  PageSkeleton,
  Segmented,
  type SegmentedOption,
  StatusBadge,
} from '@/components/Primitives'
import { ESC_PRIORITY, useEscHandler, useHotkeysContext } from '@/lib/hotkeysStore'
import { cn } from '@/lib/utils'
import { CoOccurrenceMatrixCard } from '@/pages/market/CoOccurrenceMatrixCard'
import { fmtSignedPp } from '@/pages/market/marketFormat'
import { EventsVerificationView } from './EventsVerificationView'
import { factorLabQuery } from './factorLabContracts'
import { FactorLabView } from './FactorLabView'
import { ProductionSignalsView } from './ProductionSignalsView'
import type { EnrichedEventRecordModel, EnrichedEventsListResponse } from './quantContracts'
import {
  buildLatestVersionMap,
  groupEventsByKey,
  groupStrategiesByKey,
  MIN_GATE_SPREAD_PP,
  PROTOCOL_V2_FDR_ALPHA,
  PROTOCOL_V2_FINAL_OOS_START,
  PROTOCOL_V2_MIN_DEV_EPISODES,
  PROTOCOL_V2_MIN_SAME_SIGN_PCT,
  STRATEGY_FINAL_OOS_START,
} from './quantHelpers'
import { type LedgerScope, UnifiedLedgerPanel } from './UnifiedLedgerPanel'

const StrategiesWorkbenchPanel = lazy(() =>
  import('./StrategiesWorkbenchPanel').then((m) => ({ default: m.StrategiesWorkbenchPanel })),
)

type QuantTab = 'strategies' | 'factors' | 'events'
const EMPTY_EVENTS: EnrichedEventRecordModel[] = []
const EMPTY_CATALOG: CatalogItem[] = []
const EMPTY_STRATEGIES: StrategyRecordModel[] = []

function parseTab(raw: string | null): QuantTab {
  if (raw === 'factors') return 'factors'
  if (raw === 'events') return 'events'
  return 'strategies'
}

function parseScope(raw: string | null): LedgerScope {
  return raw === 'events' || raw === 'strategies' ? raw : 'all'
}

const METHODOLOGY_ITEMS: readonly MethodologyItem[] = [
  {
    label: '策略多维门控与组合试算',
    detail: `覆盖核心样本内检验、MinTRL 置信长度、因果 4 态波动分期稳定性及蒙特卡洛最大容忍回撤红线；多策略组合试算默认等权重（支持逆波动与 ERC），未全晋升严格截断于样本内，封存样本外 ≥ ${STRATEGY_FINAL_OOS_START}。`,
  },
  {
    label: '因子实验室 Stage-0 筛查',
    detail: `严守 Dev 封存（< ${STRATEGY_FINAL_OOS_START}）与 OOS 零访问边界，按 Rank IC、IC IR、Lag-1 自相关、与注册库去相关 (<0.70) 及 HAC Alpha 显著性筛选候选因子，沙盒仅执行纯只读 GET 试跑。`,
  },
  {
    label: '风险预警 Pattern 验证（非交易执行）',
    detail: `样本内 63 日独立轮次 ≥${PROTOCOL_V2_MIN_DEV_EPISODES} · 同向率 ≥${PROTOCOL_V2_MIN_SAME_SIGN_PCT}% · 超额 ≥${MIN_GATE_SPREAD_PP}pp · 两级多重检验 q ≤ ${PROTOCOL_V2_FDR_ALPHA} · 封存样本外 ≥ ${PROTOCOL_V2_FINAL_OOS_START}。`,
  },
  {
    label: '不可篡改防过拟合审计链',
    detail:
      '所有探索、晋升与失败试算均永久记入 SHA-256 哈希链与 FDR 家族分母 M；Web 工作台 100% 纯只读，变更操作仅通过隔离 CLI 授权链路执行。',
  },
]

export type QuantPageMode = 'signals' | 'lab'

export function QuantPage({ mode }: { mode?: QuantPageMode } = {}) {
  const [searchParams] = useSearchParams()
  const rawTab = searchParams.get('tab')
  const rawMode = searchParams.get('mode')
  const hasLabQuery =
    rawMode === 'lab' ||
    rawTab === 'strategies' ||
    rawTab === 'factors' ||
    rawTab === 'events' ||
    rawTab === 'ledger' ||
    searchParams.get('drawer') === 'ledger' ||
    searchParams.has('strategy') ||
    searchParams.has('skey') ||
    searchParams.has('key') ||
    searchParams.has('event')
  const resolvedMode: QuantPageMode =
    mode === 'lab' ? 'lab' : mode === 'signals' ? 'signals' : hasLabQuery ? 'lab' : 'signals'

  if (resolvedMode === 'signals') {
    return <QuantSignalsShell />
  }
  return <QuantLabView />
}

function QuantSignalsShell() {
  useReportAiContext({ page: 'quant', subTab: 'signals' })
  return <ProductionSignalsView />
}

function QuantLabView() {
  const [searchParams, setSearchParams] = useSearchParams()
  const rawTab = searchParams.get('tab')
  const activeTab = parseTab(rawTab)
  const urlWantsLedger = rawTab === 'ledger' || searchParams.get('drawer') === 'ledger'
  const urlKey = searchParams.get('key')
  const urlEventIdRaw = searchParams.get('event')
  const urlEventId = urlEventIdRaw != null && /^\d+$/.test(urlEventIdRaw) ? Number(urlEventIdRaw) : null
  const urlVerRaw = searchParams.get('v')
  const urlVer = urlVerRaw != null && /^\d+$/.test(urlVerRaw) ? Number(urlVerRaw) : null
  const urlEtab = searchParams.get('etab')
  const urlSub = searchParams.get('sub')
  const urlScope = parseScope(searchParams.get('scope'))

  const [ledgerOpenLocal, setLedgerOpenLocal] = useState(false)
  const [ledgerScopeLocal, setLedgerScopeLocal] = useState<LedgerScope | null>(null)
  const [backlogCoOccOpen, setBacklogCoOccOpen] = useState(false)
  const lastNonLedgerTabRef = useRef<QuantTab>(
    rawTab === 'factors'
      ? 'factors'
      : rawTab === 'events'
        ? 'events'
        : rawTab === 'ledger' && urlScope === 'events'
          ? 'events'
          : 'strategies',
  )
  useEffect(() => {
    if (rawTab === 'events' || rawTab === 'strategies' || rawTab === 'factors') {
      lastNonLedgerTabRef.current = rawTab
    }
  }, [rawTab])

  useReportAiContext({ page: 'quant', subTab: activeTab })

  const ledgerOpen = ledgerOpenLocal || urlWantsLedger
  const ledgerScope = ledgerScopeLocal ?? urlScope

  const openLedgerDrawer = useCallback((scope: LedgerScope = 'all') => {
    setLedgerScopeLocal(scope)
    setLedgerOpenLocal(true)
  }, [])

  const closeLedgerDrawer = useCallback(() => {
    setLedgerOpenLocal(false)
    setLedgerScopeLocal(null)
    if (urlWantsLedger) {
      const next = new URLSearchParams(searchParams)
      if (rawTab === 'ledger') {
        const restoreTab: QuantTab = urlScope === 'events' ? 'events' : lastNonLedgerTabRef.current
        next.set('tab', restoreTab)
      }
      next.delete('drawer')
      next.delete('scope')
      setSearchParams(next, { replace: true })
    }
  }, [rawTab, searchParams, setSearchParams, urlScope, urlWantsLedger])

  const hotkeysCtx = useHotkeysContext()
  useEscHandler(ESC_PRIORITY.INSPECTOR, ledgerOpen, closeLedgerDrawer)
  useEffect(() => {
    if (hotkeysCtx || !ledgerOpen) return
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') closeLedgerDrawer()
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [closeLedgerDrawer, hotkeysCtx, ledgerOpen])

  // Lazy query guards (B3+B4): fetch only what the active tab or audit drawer requires
  const needEvents = activeTab === 'events' || ledgerOpen
  const evQ = useQuery({ ...eventsQuery, enabled: needEvents })
  const evTrialsQ = useQuery({ ...eventTrialsQuery, enabled: needEvents })
  const needStrategies =
    activeTab === 'strategies' ||
    activeTab === 'factors' ||
    ledgerOpen ||
    (activeTab === 'events' && evQ.isSuccess)
  const stQ = useQuery({ ...strategiesQuery, enabled: needStrategies })
  const stTrialsQ = useQuery({ ...strategyTrialsQuery, enabled: needStrategies })
  const factorLabQ = useQuery({ ...factorLabQuery, retry: false })
  const inboxQ = useQuery({
    ...researchInboxQuery(7),
    retry: false,
    enabled: activeTab === 'strategies' || activeTab === 'factors',
  })
  const marketQ = useQuery({ ...marketQuery, enabled: activeTab === 'events' })
  const eventsRadarQ = useQuery({ ...eventsRadarQuery, retry: false, enabled: activeTab === 'events' && backlogCoOccOpen })

  const evData = evQ.data as unknown as EnrichedEventsListResponse | undefined
  const events = evData?.events ?? EMPTY_EVENTS
  const catalog = evData?.catalog ?? EMPTY_CATALOG
  const strategies = stQ.data?.items ?? EMPTY_STRATEGIES
  const groups = useMemo(() => groupEventsByKey(events), [events])
  const strategyGroups = useMemo(() => groupStrategiesByKey(strategies), [strategies])
  const latestVersionByKey = useMemo(() => buildLatestVersionMap(events), [events])
  const livePromptByKey = useMemo(
    () => new Map((marketQ.data?.event_prompts ?? []).map((p: EventPrompt) => [p.key, p])),
    [marketQ.data],
  )

  const resolvedUrlEventKey = useMemo(() => {
    if (urlKey) return urlKey
    if (urlEventId != null) {
      const matched = events.find((e) => e.id === urlEventId)
      if (matched) return matched.key
    }
    return null
  }, [events, urlEventId, urlKey])

  const anyChainInvalid =
    stQ.data?.chain_valid === false ||
    stTrialsQ.data?.chain_valid === false ||
    evTrialsQ.data?.chain_valid === false

  const liveStrategiesCount = useMemo(
    () => strategyGroups.filter((g) => g.promotedVersion != null).length,
    [strategyGroups],
  )
  const readyStrategiesCount = useMemo(
    () =>
      strategyGroups.filter((g) => {
        const rec = g.promotedVersion ?? g.latest
        return rec.status !== 'promoted' && (rec.promote_eligible || rec.promotable_trial_id != null)
      }).length,
    [strategyGroups],
  )
  const pendingOosUnsealCount =
    inboxQ.isSuccess && inboxQ.data?.configured
      ? (inboxQ.data.promote_ready_cards?.length ?? 0)
      : stQ.isSuccess
        ? readyStrategiesCount
        : null
  const activeEventsCount = useMemo(
    () => groups.filter((g) => g.publishedVersion != null).length,
    [groups],
  )

  const activeTabTrialsCount =
    activeTab === 'events'
      ? evTrialsQ.isSuccess
        ? evTrialsQ.data.trials.length
        : null
      : activeTab === 'strategies'
        ? stTrialsQ.isSuccess
          ? stTrialsQ.data.trials.length
          : null
        : null
  const activeTabTrialsScopeLabel = activeTab === 'events' ? '事件' : '策略'

  // Top tab bar exposes 3 workbenches: 策略 / 因子 / 事件
  const tabOptions: readonly SegmentedOption<QuantTab>[] = [
    { value: 'strategies', label: stQ.isSuccess ? `策略库 (${strategyGroups.length})` : '策略' },
    { value: 'factors', label: factorLabQ.isSuccess ? `因子实验室 (${factorLabQ.data.total_factors})` : '因子' },
    { value: 'events', label: evQ.isSuccess ? `风险预警 (${groups.length})` : '事件' },
  ]

  const setTab = (tab: QuantTab) => {
    setLedgerOpenLocal(false)
    const next = new URLSearchParams()
    next.set('tab', tab)
    setSearchParams(next)
  }

  const selectEvent = (key: string, version?: number, etab?: string) => {
    setLedgerOpenLocal(false)
    const next = new URLSearchParams()
    next.set('tab', 'events')
    next.set('key', key)
    if (version != null) next.set('v', String(version))
    if (etab && etab !== 'scorecard') next.set('etab', etab)
    setSearchParams(next)
  }

  const selectEventById = (eventId: number) => {
    setLedgerOpenLocal(false)
    const next = new URLSearchParams()
    next.set('tab', 'events')
    next.set('event', String(eventId))
    setSearchParams(next)
  }

  const inspectStrategy = (key: string, version?: number) => {
    setLedgerOpenLocal(false)
    const next = new URLSearchParams()
    next.set('tab', 'strategies')
    next.set('skey', key)
    if (version != null) next.set('sv', String(version))
    setSearchParams(next)
  }

  const inspectStrategyFromEvent = (key: string, strategyId?: number) => {
    setLedgerOpenLocal(false)
    const next = new URLSearchParams()
    next.set('tab', 'strategies')
    if (strategyId != null && strategyId > 0) {
      next.set('strategy', String(strategyId))
    } else {
      next.set('skey', key)
    }
    setSearchParams(next)
  }

  const inspectStrategyFromFactor = (key: string, strategyId?: number | null) => {
    setLedgerOpenLocal(false)
    const next = new URLSearchParams()
    next.set('tab', 'strategies')
    if (strategyId != null && strategyId > 0) {
      next.set('strategy', String(strategyId))
    } else if (key.trim()) {
      next.set('skey', key.trim())
    }
    setSearchParams(next)
  }

  const seriesCount = catalog.filter((c) => c.kind === 'series').length
  const stateCount = catalog.filter((c) => c.kind === 'state').length

  const factorRibbonTone: ObsidianBadgeTone =
    factorLabQ.isSuccess && factorLabQ.data.passed_count > 0 ? 'pos' : 'neutral'

  return (
    <main className="min-h-0 flex-1 overflow-y-auto overscroll-y-contain text-primary">
      <div className="mx-auto max-w-[1320px] space-y-6 px-5 pt-6 pb-24 sm:px-8">
        {/* Sticky Opaque 3-Tab Header + Compact 1-Line Verdict Ribbon (zero bleed-through) */}
        <section
          aria-label="量化验证概览"
          className="sticky top-0 z-30 flex flex-col gap-2.5 rounded-[18px] border border-border-strong bg-surface px-5 py-3 text-xs shadow-sm"
        >
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-3">
              <Link
                to="/quant"
                data-testid="back-to-production-signals-link"
                className="inline-flex h-7 items-center gap-1 rounded-full border border-border bg-elevated px-2.5 text-xs font-medium text-secondary transition-colors hover:border-border-strong hover:bg-hover hover:text-primary whitespace-nowrap"
              >
                <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
                <span>返回实盘信号台</span>
              </Link>
              <h1 className="tb-hero-metallic text-heading font-semibold tracking-tight">研究实验室</h1>
              <Segmented ariaLabel="量化验证子视图" value={activeTab} options={tabOptions} onChange={setTab} />
            </div>
            <div className="flex flex-wrap items-center gap-2.5">
              {activeTab === 'events' && evQ.isSuccess && (
                <span className="font-mono text-xs text-muted tabular-nums">
                  读数目录 {seriesCount} 序列 / {stateCount} 状态
                </span>
              )}
              <button
                type="button"
                onClick={() => openLedgerDrawer(activeTab === 'events' ? 'events' : 'strategies')}
                aria-expanded={ledgerOpen}
                aria-label="打开不可篡改账本审计抽屉"
                title="查看 SHA-256 防过拟合审计链与 FDR 家族账本"
                className={cn(
                  'inline-flex h-7 items-center gap-1.5 rounded-md border px-2.5 text-xs font-medium transition-colors tabular-nums',
                  anyChainInvalid
                    ? 'border-neg/[0.26] bg-neg/[0.10] text-neg hover:bg-neg/[0.16]'
                    : 'border-pos/[0.18] bg-pos/[0.07] text-pos hover:bg-pos/[0.12]',
                )}
              >
                {anyChainInvalid ? (
                  <>
                    <ShieldAlert className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                    <span>审计账本异常</span>
                  </>
                ) : (
                  <>
                    <ShieldCheck className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                    <span>审计账本</span>
                  </>
                )}
                {activeTabTrialsCount != null && activeTabTrialsCount > 0 && (
                  <span data-testid="ledger-header-count" className="rounded bg-elevated px-1.5 py-0 font-mono text-xs text-secondary">
                    {' '}· {activeTabTrialsCount} 条试验 ({activeTabTrialsScopeLabel})
                  </span>
                )}
              </button>
              <MethodologyPopover
                label="口径"
                title="量化验证防过拟合口径与协议边界"
                items={METHODOLOGY_ITEMS}
              />
            </div>
          </div>

          {/* 1-Line Verdict Ribbon */}
          <div
            aria-label="量化验证状态摘要"
            className="flex flex-wrap items-center gap-x-3 gap-y-1 border-t border-border pt-2 text-xs text-secondary tabular-nums"
          >
            <span className="inline-flex items-center gap-1.5 whitespace-nowrap">
              <span>实盘策略</span>
              <strong className={cn('font-mono', stQ.isSuccess && liveStrategiesCount > 0 ? 'text-pos' : 'text-primary')}>
                {stQ.isSuccess ? liveStrategiesCount : '—'}
              </strong>
            </span>
            <span aria-hidden="true" className="text-muted">·</span>
            <span className="inline-flex items-center gap-1.5 whitespace-nowrap">
              <span>待解封 OOS</span>
              <strong className={cn('font-mono', pendingOosUnsealCount != null && pendingOosUnsealCount > 0 ? 'text-info' : 'text-primary')}>
                {pendingOosUnsealCount ?? '—'}
              </strong>
            </span>
            <span aria-hidden="true" className="text-muted">·</span>
            <span
              className="inline-flex items-center gap-1.5 whitespace-nowrap"
              title={
                factorLabQ.isSuccess
                  ? `存活 ${factorLabQ.data.passed_count} / 累计候选 ${factorLabQ.data.total_factors} · 已编译策略 ${factorLabQ.data.compiled_strategy_count} · 今日筛选 ${factorLabQ.data.daily_screened_count}/${factorLabQ.data.max_daily_candidates}`
                  : undefined
              }
            >
              <span>Stage-0 存活</span>
              <StatusBadge tone={factorRibbonTone} className="px-1.5 py-0">
                <span className="font-mono">
                  {factorLabQ.isSuccess
                    ? `${factorLabQ.data.passed_count}/${factorLabQ.data.total_factors}`
                    : '—'}
                </span>
              </StatusBadge>
              {factorLabQ.isSuccess && (
                <span className="font-mono text-muted">
                  · 日 {factorLabQ.data.daily_screened_count}/{factorLabQ.data.max_daily_candidates}
                </span>
              )}
            </span>
            <span aria-hidden="true" className="text-muted">·</span>
            <span className="inline-flex items-center gap-1.5 whitespace-nowrap">
              <span>活跃预警</span>
              <strong className="font-mono text-primary">
                {evQ.isSuccess ? activeEventsCount : '—'}
              </strong>
            </span>
          </div>
        </section>

        {activeTab === 'strategies' && (
          <Suspense fallback={<PageSkeleton />}>
            <StrategiesWorkbenchPanel
              urlTabParam={{ key: 'tab', value: 'strategies' }}
              onOpenLedgerDrawer={openLedgerDrawer}
              onSelectEventById={selectEventById}
              onSelectEventByKey={(key, version) => selectEvent(key, version)}
            />
          </Suspense>
        )}

        {activeTab === 'factors' && (
          <FactorLabView
            data={factorLabQ.data}
            isPending={factorLabQ.isPending}
            isError={factorLabQ.isError}
            errorMessage={factorLabQ.error instanceof Error ? factorLabQ.error.message : undefined}
            onInspectStrategy={inspectStrategyFromFactor}
          />
        )}

        {activeTab === 'events' && (
          evQ.isPending ? (
            <PageSkeleton />
          ) : evQ.isError ? (
            <div role="alert" className="tb-plate border-l-2 border-l-neg p-4 text-xs text-neg">
              量化验证数据加载失败：{evQ.error.message}
            </div>
          ) : (
          <>
            <EventsVerificationView
              events={events}
              groups={groups}
              catalog={catalog}
              latestVersionByKey={latestVersionByKey}
              livePromptByKey={livePromptByKey}
              chainValid={evTrialsQ.data?.chain_valid ?? true}
              urlKey={resolvedUrlEventKey}
              urlVersion={urlVer}
              urlEtab={urlEtab}
              initialGroupByStage={urlSub === 'review'}
              onSelectEvent={selectEvent}
              onInspectStrategy={inspectStrategyFromEvent}
            />

            <section aria-label="研究候补池与历史四柱共现对照" className="tb-plate overflow-hidden">
              <button
                type="button"
                aria-expanded={backlogCoOccOpen}
                onClick={() => setBacklogCoOccOpen((v) => !v)}
                className="flex w-full items-center justify-between gap-3 px-4 py-2.5 text-left text-table transition-colors hover:bg-hover/60"
              >
                <div className="flex min-w-0 flex-1 items-center gap-2">
                  {backlogCoOccOpen ? (
                    <ChevronDown className="h-4 w-4 shrink-0 text-secondary" aria-hidden="true" />
                  ) : (
                    <ChevronRight className="h-4 w-4 shrink-0 text-secondary" aria-hidden="true" />
                  )}
                  <span className="shrink-0 font-medium text-primary">研究候补池与历史四柱共现对照矩阵</span>
                  <span className="min-w-0 truncate text-xs text-secondary">
                    按事件对比今日四柱状态与历史触发共振，并查看待样本外验收/冻结观察池（严守 OOS 零泄漏边界）
                  </span>
                </div>
                <StatusBadge tone="neutral">{backlogCoOccOpen ? '收起' : '展开'}</StatusBadge>
              </button>
              {backlogCoOccOpen && (
                <div className="flex flex-col gap-4 border-t border-border p-4">
                  <CoOccurrenceMatrixCard
                    eventPrompts={marketQ.data?.event_prompts ?? []}
                    publishedEvents={eventsRadarQ.data?.published_all ?? []}
                  />
                  <QuantResearchBacklog
                    waitingOosPool={eventsRadarQ.data?.waiting_oos_pool ?? []}
                    watchPool={eventsRadarQ.data?.watch_pool ?? []}
                    oosStart={eventsRadarQ.data?.oos_start ?? PROTOCOL_V2_FINAL_OOS_START}
                    onSelectEvent={(key, version) => selectEvent(key, version)}
                    onReviewEvent={(key) => {
                      const next = new URLSearchParams({ tab: 'events', sub: 'review', key })
                      setSearchParams(next)
                    }}
                  />
                </div>
              )}
            </section>
          </>
          )
        )}
      </div>

      {/* Demoted Slide-Over Audit Drawer for Immutable Hash-Chain Ledger */}
      {ledgerOpen && (
        <div
          className="fixed inset-0 z-40 flex justify-end bg-slate-900/25 backdrop-blur-[2px]"
          onClick={closeLedgerDrawer}
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-label="不可篡改账本审计抽屉"
            className="tb-quartz-rail flex h-full w-full max-w-[920px] flex-col"
            onClick={(e) => e.stopPropagation()}
          >
            <header className="tb-drawer-header flex items-center justify-between gap-3 border-b border-border bg-elevated/60 px-5 py-3.5">
              <div className="flex items-center gap-2">
                {anyChainInvalid ? (
                  <ShieldAlert className="h-4 w-4 text-neg" aria-hidden="true" />
                ) : (
                  <ShieldCheck className="h-4 w-4 text-pos" aria-hidden="true" />
                )}
                <h2 className="tb-hero-metallic text-heading font-semibold tracking-tight">防过拟合不可篡改审计账本</h2>
              </div>
              <button
                type="button"
                onClick={closeLedgerDrawer}
                aria-label="关闭审计账本抽屉"
                className="inline-flex h-7 w-7 items-center justify-center rounded-md text-secondary transition-colors hover:bg-hover hover:text-primary"
              >
                <X className="h-4 w-4" aria-hidden="true" />
              </button>
            </header>
            <div className="min-h-0 flex-1 overflow-y-auto p-4">
              <UnifiedLedgerPanel
                key={`ledger-${ledgerScope}`}
                events={events}
                initialScope={ledgerScope}
                onInspectEvent={(key, version) => selectEvent(key, version)}
                onInspectStrategy={inspectStrategy}
              />
            </div>
          </div>
        </div>
      )}
    </main>
  )
}

type BacklogPoolItem = {
  key: string
  version: number
  name: string
  target_symbol: string
  legacy_version?: string | null
  events_version?: string | null
  protocol_version?: string | null
  recent_trigger_date?: string | null
  triggered_today?: boolean
  triggered_last_30d?: boolean
  oos_peek_count?: number
  promote_recheck_after?: string | null
  oos_snapshot?: { trial_id: number; n_episodes: number; mean_excess_pp?: number | null } | null
}

function QuantResearchBacklog({
  waitingOosPool,
  watchPool,
  oosStart,
  onSelectEvent,
  onReviewEvent,
}: {
  waitingOosPool: readonly BacklogPoolItem[]
  watchPool: readonly BacklogPoolItem[]
  oosStart: string
  onSelectEvent: (k: string, v: number) => void
  onReviewEvent: (k: string) => void
}) {
  if (waitingOosPool.length === 0 && watchPool.length === 0) return null

  return (
    <section aria-label="研究候补池" className="flex flex-col gap-3 border-t border-border pt-4 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="text-table font-semibold text-primary">研究候补池（严守样本外零泄漏边界）</span>
        <span className="font-mono text-muted">
          待样本外验收 {waitingOosPool.length} 项 · 冻结观察池 {watchPool.length} 项 · OOS ≥ {oosStart}
        </span>
      </div>

      {waitingOosPool.length > 0 && (
        <div aria-label="待 OOS 样本候选池" className="flex flex-col gap-2">
          <div className="flex flex-wrap items-center gap-2 text-secondary">
            <Clock className="h-3.5 w-3.5 text-warn" aria-hidden="true" />
            <span className="font-semibold text-primary">Dev+FDR 已通过 · 待 OOS 样本（{waitingOosPool.length} 项）</span>
            <span className="text-muted">仅展示上次入账冻结快照，零新增泄漏</span>
          </div>
          <div className="grid gap-2.5 lg:grid-cols-2">
            {waitingOosPool.map((item) => (
              <div
                key={`${item.key}-v${item.version}`}
                className="flex flex-col gap-2 rounded-lg border border-warn/35 bg-warn/[0.08] p-3"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex min-w-0 flex-wrap items-baseline gap-2">
                    <span className="text-table font-semibold text-primary">{item.name}</span>
                    <span className="font-mono text-muted">{item.key}</span>
                  </div>
                  <StatusBadge tone={item.triggered_today ? 'info' : 'neutral'}>
                    {item.triggered_today ? '今日触发' : item.triggered_last_30d ? '近30日触发' : '近30日未触发'}
                  </StatusBadge>
                </div>
                <div className="flex flex-wrap items-center justify-between gap-2 text-secondary tabular-nums">
                  <span>
                    标的 <strong className="font-mono text-primary">{item.target_symbol}</strong> · 样本外查看{' '}
                    {item.oos_peek_count ?? 0}/3
                    {item.promote_recheck_after ? ` · 复检解锁 ${item.promote_recheck_after}` : ''}
                  </span>
                  <button
                    type="button"
                    onClick={() => onReviewEvent(item.key)}
                    className="inline-flex items-center gap-1 font-medium text-info hover:underline"
                  >
                    <span>查看审核档案</span>
                    <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
                  </button>
                </div>
                {item.oos_snapshot && (
                  <div className="tb-porcelain flex flex-wrap items-center gap-2 border-warn/25 px-2.5 py-1.5 font-mono text-secondary">
                    <Lock className="h-3.5 w-3.5 text-warn" aria-hidden="true" />
                    <span>
                      冻结快照 #{item.oos_snapshot.trial_id}：{item.oos_snapshot.n_episodes}/2 轮 ·{' '}
                      {fmtSignedPp(item.oos_snapshot.mean_excess_pp, 2)}
                    </span>
                  </div>
                )}
              </div>
            ))}
          </div>
        </div>
      )}

      {watchPool.length > 0 && (
        <div aria-label="冻结观察池" className="flex flex-col gap-2">
          <div className="flex flex-wrap items-center gap-2 text-secondary">
            <Lock className="h-3.5 w-3.5 text-muted" aria-hidden="true" />
            <span className="font-semibold text-primary">研究观察池（未挂出 · 共 {watchPool.length} 项）</span>
            <span className="text-muted">严禁泄露 OOS 收益</span>
          </div>
          <div className="grid gap-2 md:grid-cols-2 lg:grid-cols-3">
            {watchPool.map((item) => (
              <button
                key={`${item.key}-v${item.version}`}
                type="button"
                onClick={() => onSelectEvent(item.key, item.version)}
                className="tb-plate-hairline flex items-center justify-between gap-2 px-3 py-2 text-left transition-colors hover:border-border-strong hover:bg-hover/60"
              >
                <div className="min-w-0">
                  <div className="truncate font-medium text-primary">{item.name}</div>
                  <div className="font-mono text-muted">
                    {item.key} v{item.version} · {item.target_symbol}
                    {item.recent_trigger_date ? ` · ${item.recent_trigger_date}` : ''}
                    {item.legacy_version ? ` · ${item.legacy_version} 归档` : (item.events_version === 'v2.0' || item.protocol_version === 'v2.0') ? ' · v2.0 归档' : ''}
                  </div>
                </div>
                <StatusBadge tone={item.triggered_today ? 'info' : 'neutral'}>
                  {item.triggered_today ? '今日触发' : '观察中'}
                </StatusBadge>
              </button>
            ))}
          </div>
        </div>
      )}
    </section>
  )
}
