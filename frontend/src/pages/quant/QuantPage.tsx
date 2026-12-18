import { useQuery } from '@tanstack/react-query'
import { ShieldAlert, ShieldCheck, X } from 'lucide-react'
import { lazy, Suspense, useCallback, useEffect, useMemo, useState } from 'react'
import { useSearchParams } from 'react-router'
import {
  type CatalogItem,
  type EventPrompt,
  eventsQuery,
  eventTrialsQuery,
  marketQuery,
  type StrategyRecordModel,
  strategiesQuery,
  strategyTrialsQuery,
} from '@/api/queries'
import { useReportAiContext } from '@/components/AiWorkspaceContext'
import {
  type MethodologyItem,
  MethodologyPopover,
  PageSkeleton,
  Segmented,
  type SegmentedOption,
} from '@/components/Primitives'
import { ESC_PRIORITY, useEscHandler, useHotkeysContext } from '@/lib/hotkeysStore'
import { cn } from '@/lib/utils'
import { EventsVerificationView } from './EventsVerificationView'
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

type QuantTab = 'strategies' | 'events'
const EMPTY_EVENTS: EnrichedEventRecordModel[] = []
const EMPTY_CATALOG: CatalogItem[] = []
const EMPTY_STRATEGIES: StrategyRecordModel[] = []

function parseTab(raw: string | null): QuantTab {
  return raw === 'events' ? 'events' : 'strategies'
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
    label: '风险预警 Pattern 验证（非交易执行）',
    detail: `样本内 63 日独立轮次 ≥${PROTOCOL_V2_MIN_DEV_EPISODES} · 同向率 ≥${PROTOCOL_V2_MIN_SAME_SIGN_PCT}% · 超额 ≥${MIN_GATE_SPREAD_PP}pp · 两级多重检验 q ≤ ${PROTOCOL_V2_FDR_ALPHA} · 封存样本外 ≥ ${PROTOCOL_V2_FINAL_OOS_START}。`,
  },
  {
    label: '不可篡改防过拟合审计链',
    detail:
      '所有探索、晋升与失败试算均永久记入 SHA-256 哈希链与 FDR 家族分母 M；Web 工作台 100% 纯只读，变更操作仅通过隔离 CLI 授权链路执行。',
  },
]

export function QuantPage() {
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
      next.set('tab', 'strategies')
      next.delete('drawer')
      next.delete('scope')
      setSearchParams(next, { replace: true })
    }
  }, [searchParams, setSearchParams, urlWantsLedger])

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
  const needStrategies = activeTab === 'strategies' || ledgerOpen || (activeTab === 'events' && evQ.isSuccess)
  const stQ = useQuery({ ...strategiesQuery, enabled: needStrategies })
  const stTrialsQ = useQuery({ ...strategyTrialsQuery, enabled: needStrategies })
  const marketQ = useQuery({ ...marketQuery, enabled: activeTab === 'events' })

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

  const loadedTrialsCount =
    (evTrialsQ.isSuccess ? evTrialsQ.data.trials.length : 0) +
    (stTrialsQ.isSuccess ? stTrialsQ.data.trials.length : 0)
  const hasLoadedAnyTrials = evTrialsQ.isSuccess || stTrialsQ.isSuccess

  // Top tab bar strictly has ONLY 2 workbenches: `策略流水线` (NEW DEFAULT!) & `风险预警验证`
  const tabOptions: readonly SegmentedOption<QuantTab>[] = [
    { value: 'strategies', label: stQ.isSuccess ? `策略流水线 (${strategyGroups.length})` : '策略流水线' },
    { value: 'events', label: evQ.isSuccess ? `风险预警验证 (${groups.length})` : '风险预警验证' },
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

  const seriesCount = catalog.filter((c) => c.kind === 'series').length
  const stateCount = catalog.filter((c) => c.kind === 'state').length

  if (activeTab === 'events' && evQ.isPending) return <PageSkeleton />
  if (activeTab === 'events' && evQ.isError) {
    return (
      <main className="min-h-0 flex-1 overflow-y-auto tb-warroom-bg text-primary">
        <div className="mx-auto max-w-[1440px] p-4 sm:p-5">
          <div role="alert" className="rounded-xl border border-rose-500/35 bg-rose-500/10 p-4 text-xs text-neg">
            量化验证数据加载失败：{evQ.error.message}
          </div>
        </div>
      </main>
    )
  }

  return (
    <main className="min-h-0 flex-1 overflow-y-auto tb-warroom-bg text-primary">
      <div className="mx-auto max-w-[1440px] space-y-5 p-4 sm:p-5">
        {/* War-Room Glass Header Bar: 2 Top Tabs + Compact Anti-Overfit Chain Audit Pill */}
        <section
          aria-label="量化验证概览"
          className="tb-plate flex flex-wrap items-center justify-between gap-3 px-4 py-2.5 text-xs"
        >
          <div className="flex flex-wrap items-center gap-3">
            <h1 className="text-heading font-semibold tracking-tight text-primary">量化验证</h1>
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
              onClick={() => openLedgerDrawer(activeTab === 'events' ? 'events' : 'all')}
              aria-expanded={ledgerOpen}
              aria-label="打开不可篡改账本审计抽屉"
              title="查看 SHA-256 防过拟合审计链与 FDR 家族账本"
              className={cn(
                'inline-flex h-7 items-center gap-1.5 rounded-md border px-2.5 text-xs font-medium transition-colors tabular-nums',
                anyChainInvalid
                  ? 'border-rose-500/50 bg-rose-500/18 text-neg hover:bg-rose-500/25'
                  : 'border-emerald-500/35 bg-emerald-500/12 text-pos hover:bg-emerald-500/20',
              )}
            >
              {anyChainInvalid ? (
                <>
                  <ShieldAlert className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  <span>防过拟合链异常</span>
                </>
              ) : (
                <>
                  <ShieldCheck className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  <span>防过拟合链 ✓</span>
                </>
              )}
              {hasLoadedAnyTrials && loadedTrialsCount > 0 && (
                <span className="rounded bg-canvas/70 px-1.5 py-0 font-mono text-xs text-secondary">
                  {loadedTrialsCount}
                </span>
              )}
            </button>
            <MethodologyPopover
              label="口径"
              title="量化验证防过拟合口径与协议边界"
              items={METHODOLOGY_ITEMS}
            />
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

        {activeTab === 'events' && (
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
        )}
      </div>

      {/* Demoted Slide-Over Audit Drawer for Immutable Hash-Chain Ledger */}
      {ledgerOpen && (
        <div
          className="fixed inset-0 z-40 flex justify-end bg-black/65 backdrop-blur-xs"
          onClick={closeLedgerDrawer}
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-label="不可篡改账本审计抽屉"
            className="flex h-full w-full max-w-[920px] flex-col border-l border-border-strong bg-canvas shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <header className="flex items-center justify-between gap-3 border-b border-border bg-surface px-4 py-3">
              <div className="flex items-center gap-2">
                {anyChainInvalid ? (
                  <ShieldAlert className="h-4 w-4 text-neg" aria-hidden="true" />
                ) : (
                  <ShieldCheck className="h-4 w-4 text-pos" aria-hidden="true" />
                )}
                <h2 className="text-heading font-semibold text-primary">防过拟合不可篡改审计账本</h2>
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
