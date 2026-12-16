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
import { type MethodologyItem, MethodologyPopover, PageSkeleton, Segmented, type SegmentedOption } from '@/components/Primitives'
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

const METHODOLOGY_ITEMS: readonly MethodologyItem[] = [
  {
    label: '事件防过拟合门控',
    detail: `样本内 63 日独立轮次 ≥${PROTOCOL_V2_MIN_DEV_EPISODES} · 同向率 ≥${PROTOCOL_V2_MIN_SAME_SIGN_PCT}% · 超额 ≥${MIN_GATE_SPREAD_PP}pp · 两级多重检验 q ≤ ${PROTOCOL_V2_FDR_ALPHA} · 封存样本外 ≥ ${PROTOCOL_V2_FINAL_OOS_START}。`,
  },
  {
    label: '策略多维门控与压力测试',
    detail: `覆盖 8 项核心样本内检验与 MinTRL 置信长度、因果 4 态波动分期稳定性及蒙特卡洛最大容忍回撤红线，封存样本外 ≥ ${STRATEGY_FINAL_OOS_START}。`,
  },
  {
    label: '纯只读审计边界',
    detail: '本工作台仅展示事实检验与不可篡改审计结果，不构成任何交易建议；策略提交、压测与晋升均由隔离 CLI 授权链路完成。',
  },
]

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
        {/* War-Room Glass Header Bar */}
        <section
          aria-label="量化验证概览"
          className="tb-glass flex flex-wrap items-center justify-between gap-3 rounded-xl px-4 py-2.5 text-xs"
        >
          <div className="flex flex-wrap items-center gap-3">
            <h1 className="text-heading font-semibold tracking-tight text-primary">量化验证</h1>
            <Segmented ariaLabel="量化验证子视图" value={activeTab} options={tabOptions} onChange={setTab} />
          </div>
          <div className="flex flex-wrap items-center gap-3">
            {evQ.isSuccess && (
              <span className="font-mono text-xs text-muted tabular-nums">
                读数目录 {seriesCount} 序列 / {stateCount} 状态
              </span>
            )}
            <MethodologyPopover
              label="口径"
              title="量化验证防过拟合口径与协议边界"
              items={METHODOLOGY_ITEMS}
            />
          </div>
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
    </main>
  )
}
