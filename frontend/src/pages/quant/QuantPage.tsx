import { useQuery } from '@tanstack/react-query'
import { useMemo } from 'react'
import { useReportAiContext } from '@/components/AiWorkspaceContext'
import { CrossSectionRadar } from './CrossSectionRadar'
import { FactorReport } from './FactorReport'
import {
  productionSignalsV2Query,
  strategiesRegistryQuery,
} from './quantHelpers'
import { SignalDesk } from './SignalDesk'
import { StrategyRegistry } from './StrategyRegistry'

/**
 * `/quant` — Clean-Slate 4-Card Quant Desk (v23 PR 4).
 * Single flat page (zero sub-tabs, zero Events, zero Monte Carlo, zero mutations):
 * 1. `SignalDesk`: promoted live strategies + Tier A F1+F2 leading sectors + descriptive P1/P2 badges
 * 2. `CrossSectionRadar`: Tier A (`clean`) vs Tier B (`live_rank_only`) live ranks & deciles
 * 3. `FactorReport`: `factor-proto-v1` Dev scorecard
 * 4. `StrategyRegistry`: active `strategy-proto-v1.6` candidates + collapsed legacy count (honest DSR M)
 */
export function QuantPage() {
  useReportAiContext({ page: 'quant', subTab: 'desk' })

  const signalsQ = useQuery(productionSignalsV2Query)
  const registryQ = useQuery(strategiesRegistryQuery)

  const promotedStrategies = useMemo(
    () => (registryQ.data?.items ?? []).filter((it) => it.status === 'promoted'),
    [registryQ.data?.items],
  )

  return (
    <div
      className="mx-auto max-w-[1440px] space-y-5 px-4 py-4 md:px-6"
      data-testid="quant-page"
    >
      <header className="flex flex-wrap items-center justify-between gap-3">
        <div className="space-y-0.5">
          <h1 className="text-lg font-semibold tracking-tight text-primary">量化工作台</h1>
          <p className="text-xs text-muted">
            信号台 · 截面雷达 · 因子报告 · 策略注册表（纯只读 · 零偷看 OOS）
          </p>
        </div>
      </header>

      <div className="grid gap-5 xl:grid-cols-2">
        <SignalDesk
          signals={signalsQ.data}
          promotedStrategies={promotedStrategies}
          isPending={signalsQ.isPending}
        />
        <CrossSectionRadar />
      </div>

      <FactorReport />

      <StrategyRegistry data={registryQ.data} isPending={registryQ.isPending} />
    </div>
  )
}
