import { useQuery } from '@tanstack/react-query'
import { lazy, Suspense, useMemo } from 'react'
import { useSearchParams } from 'react-router'
import {
  type CatalogItem,
  type EventPrompt,
  type EventRecordModel,
  eventsQuery,
  eventTrialsQuery,
  marketQuery,
  type StrategyRecordModel,
  strategiesQuery,
  strategyTrialsQuery,
} from '@/api/queries'
import { MethodNote, PageSkeleton, Segmented, type SegmentedOption } from '@/components/Primitives'
import { EventsVerificationView } from './EventsVerificationView'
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

type QuantTab = 'events' | 'strategies' | 'ledger'
const EMPTY_EVENTS: EventRecordModel[] = []
const EMPTY_CATALOG: CatalogItem[] = []
const EMPTY_STRATEGIES: StrategyRecordModel[] = []

function parseTab(raw: string | null): QuantTab {
  return raw === 'strategies' || raw === 'ledger' ? raw : 'events'
}

function parseScope(raw: string | null): LedgerScope {
  return raw === 'events' || raw === 'strategies' ? raw : 'all'
}

export function QuantPage() {
  const [searchParams, setSearchParams] = useSearchParams()
  const activeTab = parseTab(searchParams.get('tab'))
  const urlKey = searchParams.get('key')
  const urlVerRaw = searchParams.get('v')
  const urlVer = urlVerRaw != null && /^\d+$/.test(urlVerRaw) ? Number(urlVerRaw) : null
  const urlEtab = searchParams.get('etab')
  const urlSub = searchParams.get('sub')
  const urlScope = parseScope(searchParams.get('scope'))

  // Lazy query guards (B3+B4): fetch only what the active tab requires
  const needEvents = activeTab === 'events' || activeTab === 'ledger'
  const evQ = useQuery({ ...eventsQuery, enabled: needEvents })
  const evTrialsQ = useQuery({ ...eventTrialsQuery, enabled: needEvents })
  const needStrategies = activeTab === 'strategies' || activeTab === 'ledger' || (activeTab === 'events' && evQ.isSuccess)
  const stQ = useQuery({ ...strategiesQuery, enabled: needStrategies })
  const stTrialsQ = useQuery({ ...strategyTrialsQuery, enabled: needStrategies })
  const marketQ = useQuery({ ...marketQuery, enabled: activeTab === 'events' })

  const events = evQ.data?.events ?? EMPTY_EVENTS
  const catalog = evQ.data?.catalog ?? EMPTY_CATALOG
  const strategies = stQ.data?.items ?? EMPTY_STRATEGIES
  const groups = useMemo(() => groupEventsByKey(events), [events])
  const strategyGroups = useMemo(() => groupStrategiesByKey(strategies), [strategies])
  const latestVersionByKey = useMemo(() => buildLatestVersionMap(events), [events])
  const livePromptByKey = useMemo(() => new Map((marketQ.data?.event_prompts ?? []).map((p: EventPrompt) => [p.key, p])), [marketQ.data])

  const ledgerCountReady = evTrialsQ.isSuccess && (stTrialsQ.isSuccess || stTrialsQ.isError)
  const ledgerTotal = (evTrialsQ.data?.trials.length ?? 0) + (stTrialsQ.data?.trials.length ?? 0)

  const tabOptions: readonly SegmentedOption<QuantTab>[] = [
    { value: 'events', label: evQ.isSuccess ? `事件验证 (${groups.length})` : '事件验证' },
    { value: 'strategies', label: stQ.isSuccess ? `策略验证 (${strategyGroups.length})` : '策略验证' },
    { value: 'ledger', label: ledgerCountReady ? `不可篡改账本 (${ledgerTotal})` : '不可篡改账本' },
  ]

  const setTab = (tab: QuantTab) => {
    const next = new URLSearchParams()
    next.set('tab', tab)
    setSearchParams(next)
  }

  const selectEvent = (key: string, version?: number, etab?: string) => {
    const next = new URLSearchParams()
    next.set('tab', 'events')
    next.set('key', key)
    if (version != null) next.set('v', String(version))
    if (etab && etab !== 'scorecard') next.set('etab', etab)
    setSearchParams(next)
  }

  const inspectStrategy = (key: string, version?: number) => {
    const next = new URLSearchParams()
    next.set('tab', 'strategies')
    next.set('skey', key)
    if (version != null) next.set('sv', String(version))
    setSearchParams(next)
  }

  const seriesCount = catalog.filter((c) => c.kind === 'series').length
  const stateCount = catalog.filter((c) => c.kind === 'state').length

  if (activeTab === 'events' && evQ.isPending) return <PageSkeleton />
  if (activeTab === 'events' && evQ.isError) {
    return <div role="alert" className="rounded-lg border border-rose-500/35 bg-rose-500/10 p-4 text-xs text-neg">量化验证数据加载失败：{evQ.error.message}</div>
  }

  return (
    <div className="flex flex-col gap-3">
      {/* Compact Top Header Bar */}
      <section aria-label="量化验证概览" className="flex flex-wrap items-center justify-between gap-2.5 rounded-lg border border-border bg-surface px-4 py-2.5 text-xs">
        <div className="flex flex-wrap items-center gap-3">
          <Segmented ariaLabel="量化验证子视图" value={activeTab} options={tabOptions} onChange={setTab} />
          <MethodNote label="协议口径" title="Protocol v2.1 事件与 strategy-proto-v1.2 策略防过拟合门控">
            <div className="space-y-1.5">
              <p>事件 Protocol v2：Dev 63日独立轮次 ≥{PROTOCOL_V2_MIN_DEV_EPISODES} · 同向 ≥{PROTOCOL_V2_MIN_SAME_SIGN_PCT}% · 超额 ≥{MIN_GATE_SPREAD_PP}pp · 两级 FDR q≤{PROTOCOL_V2_FDR_ALPHA} · 封存 OOS ≥ {PROTOCOL_V2_FINAL_OOS_START}。</p>
              <p>策略 Protocol v1.2：Dev 8 项核心门控 + MinTRL / 波动分期稳定性 / 蒙特卡洛最大容忍回撤红线，封存 OOS ≥ {STRATEGY_FINAL_OOS_START}。</p>
              <p>本看板为纯只读审计视图，任何写操作与晋升由隔离 CLI / 双 Token 授权链路完成。</p>
            </div>
          </MethodNote>
        </div>
        {evQ.isSuccess && (
          <span className="font-mono text-xs text-muted tabular-nums">
            读数目录 {seriesCount} 序列 / {stateCount} 状态
          </span>
        )}
      </section>

      {activeTab === 'events' && (
        <EventsVerificationView
          events={events}
          groups={groups}
          catalog={catalog}
          latestVersionByKey={latestVersionByKey}
          livePromptByKey={livePromptByKey}
          chainValid={evTrialsQ.data?.chain_valid ?? true}
          urlKey={urlKey}
          urlVersion={urlVer}
          urlEtab={urlEtab}
          initialGroupByStage={urlSub === 'review'}
          onSelectEvent={selectEvent}
        />
      )}

      {activeTab === 'strategies' && (
        <Suspense fallback={<PageSkeleton />}>
          <StrategiesWorkbenchPanel urlTabParam={{ key: 'tab', value: 'strategies' }} />
        </Suspense>
      )}

      {activeTab === 'ledger' && (
        <UnifiedLedgerPanel
          key={`ledger-${urlScope}`}
          events={events}
          initialScope={urlScope}
          onInspectEvent={(key, version) => selectEvent(key, version)}
          onInspectStrategy={inspectStrategy}
        />
      )}
    </div>
  )
}
