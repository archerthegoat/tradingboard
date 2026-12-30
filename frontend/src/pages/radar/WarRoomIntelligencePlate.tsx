import type { ReactNode } from 'react'
import type { BreadthScreen, MarketScreen, ProductionSignalsResponse, RotationPullbacksScreen } from '@/api/queries'
import type { components } from '@/api/schema'
import { useQuickFact } from '@/components/QuickFactContext'
import { RadarBreadthCard } from './RadarBreadthCard'
import type {
  PinnedCombinerPresetModel,
  QuickFactPendingDossierReviewModel,
  RadarMacroCatalyst,
  RadarResolvedMarketVerdict,
  RadarWatchlistAlert,
  RadarWatchlistOverviewItemModel,
} from './radarContracts'
import { RadarExpectedRangesSection } from './RadarExpectedRangesSection'
import { RadarMacroCatalystsPanel } from './RadarMacroCatalystsPanel'
import { RadarSectorMomentumSection } from './RadarSectorMomentumSection'

type SectorsScreenModel = components['schemas']['SectorsScreen']
type VolatilityScreenModel = components['schemas']['VolatilityScreen']

/**
 * Daylight Layered Cockpit Grid for Tab 1 (`/radar`, v24):
 * - Optional `aiBrief` slot (if rendered standalone outside the Hero)
 * - Row 1 (`6/6`): `SPX 5D 概率路径 & Volume PCR` | `板块与细分主题动量`
 * - Row 2 (`7/5`): `72h 宏观催化电报流` | `市场广度与内部健康` (`RadarBreadthCard`)
 */
export function WarRoomIntelligencePlate({
  marketVerdict = null,
  market = null,
  breadth = null,
  sectors = null,
  volatility = null,
  rotationPullbacks = null,
  macroCatalysts = [],
  aiBrief = null,
}: {
  marketVerdict?: RadarResolvedMarketVerdict | null
  market?: MarketScreen | null
  breadth?: BreadthScreen | null
  sectors?: SectorsScreenModel | null
  volatility?: VolatilityScreenModel | null
  rotationPullbacks?: RotationPullbacksScreen | null
  macroCatalysts?: readonly RadarMacroCatalyst[]
  watchlistAlerts?: readonly RadarWatchlistAlert[]
  watchlistOverview?: readonly RadarWatchlistOverviewItemModel[]
  pendingDossierReviews?: readonly QuickFactPendingDossierReviewModel[]
  pinnedCombinerPreset?: PinnedCombinerPresetModel | null
  promotedCount?: number
  activeEventCount?: number
  unreviewedDevReadyCount?: number
  productionSignals?: ProductionSignalsResponse | null
  chainValid?: boolean
  aiBrief?: ReactNode
}) {
  const { openQuickFact } = useQuickFact()

  return (
    <section
      aria-label="盘面总览与催化"
      data-testid="war-room-intelligence-plate"
      className="flex flex-col gap-5"
    >
      {aiBrief}

      {/* Row 1 (6/6): SPX 5D Cone & Volume PCR | Sector & Theme Momentum */}
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-12 lg:items-stretch">
        <div className="tb-plate flex min-w-0 flex-col p-5 sm:p-6 lg:col-span-6">
          <RadarExpectedRangesSection
            volatility={volatility}
            market={market}
            onSelectSymbol={openQuickFact}
          />
        </div>

        <div className="tb-plate flex min-w-0 flex-col p-5 sm:p-6 lg:col-span-6">
          <RadarSectorMomentumSection sectors={sectors} onSelectEtf={openQuickFact} />
        </div>
      </div>

      {/* Row 2 (7/5): 72h Macro Catalysts Wire | Market Breadth & Internal Health */}
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-12 lg:items-start">
        <div className="flex min-w-0 flex-col text-xs lg:col-span-7">
          <RadarMacroCatalystsPanel
            marketVerdict={marketVerdict}
            market={market}
            breadth={breadth}
            rotationPullbacks={rotationPullbacks}
            macroCatalysts={macroCatalysts}
          />
        </div>

        <div className="flex min-w-0 flex-col lg:col-span-5">
          <RadarBreadthCard breadth={breadth} />
        </div>
      </div>
    </section>
  )
}
