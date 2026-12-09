import { X } from 'lucide-react'
import type { BusinessModel, DossierViewResponse, ValuationFactsRow } from '@/api/queries'
import { Segmented, type SegmentedOption } from '@/components/Primitives'
import { ESC_PRIORITY, useEscHandler } from '@/lib/hotkeysStore'
import type { BandCalcPrefill, DrawerTab } from './helpers'
import { PeersPanel } from './PeersPanel'
import { StatelessCalcPanel } from './StatelessCalcPanel'
import { SymbolDetailPanel } from './SymbolDetailPanel'

const DRAWER_ESC_PRIORITY = ESC_PRIORITY.POPOVER - 10

export function ResearchDrawer({
  openTab,
  row,
  dossierView,
  dossierLoading,
  calcPrefill,
  calcPrefillSeq = 0,
  watchlistSymbols,
  pendingAddSymbols,
  onChangeTab,
  onClose,
  onSwitchModel,
  onAddPeer,
  onInspectPeer,
}: {
  openTab: DrawerTab | null
  row: ValuationFactsRow
  dossierView: DossierViewResponse | null
  dossierLoading: boolean
  calcPrefill?: BandCalcPrefill | null
  calcPrefillSeq?: number
  watchlistSymbols: Set<string>
  pendingAddSymbols: Record<string, true>
  onChangeTab: (tab: DrawerTab) => void
  onClose: () => void
  onSwitchModel: (m: BusinessModel) => void
  onAddPeer: (symbol: string) => void
  onInspectPeer: (symbol: string) => void
}) {
  useEscHandler(DRAWER_ESC_PRIORITY, openTab != null, onClose)

  if (openTab == null) return null

  const peerCount = dossierView?.live.peers.length ?? 0
  const tabOptions: readonly SegmentedOption<DrawerTab>[] = [
    { value: 'facts', label: '财务事实' },
    { value: 'peers', label: peerCount > 0 ? `同业对标 (${peerCount})` : '同业对标' },
    { value: 'calc', label: '情景计算器' },
  ]

  return (
    <div className="fixed inset-0 z-40 flex justify-end">
      <div
        aria-hidden="true"
        onClick={onClose}
        className="fixed inset-0 bg-neutral-950/20 backdrop-blur-[1px]"
      />
      <aside
        role="dialog"
        aria-modal="false"
        aria-label="财务事实与情景抽屉"
        className="relative z-10 flex h-full w-full max-w-[860px] flex-col border-l bg-neutral-50 shadow-xl"
      >
        <div className="flex flex-wrap items-center justify-between gap-2 border-b bg-background px-4 py-2.5 text-xs">
          <div className="flex flex-wrap items-center gap-2.5">
            <span className="font-semibold text-foreground">{row.symbol} · 财务与情景抽屉</span>
            <Segmented<DrawerTab>
              ariaLabel="抽屉视图切换"
              size="xs"
              value={openTab}
              options={tabOptions}
              onChange={onChangeTab}
            />
          </div>
          <button
            type="button"
            aria-label="关闭抽屉"
            onClick={onClose}
            className="inline-flex items-center gap-1 rounded border border-neutral-200 bg-background px-2 py-1 text-[11px] text-muted-foreground hover:bg-neutral-100 hover:text-foreground"
          >
            <X className="h-3.5 w-3.5" aria-hidden="true" />
            <span>关闭 (Esc)</span>
          </button>
        </div>

        <div className="min-h-0 flex-1 overflow-y-auto p-3.5">
          {openTab === 'facts' && (
            <SymbolDetailPanel row={row} onSwitchModel={onSwitchModel} />
          )}
          {openTab === 'peers' && (
            <PeersPanel
              row={row}
              view={dossierView}
              isLoading={dossierLoading}
              watchlistSymbols={watchlistSymbols}
              onAddPeer={onAddPeer}
              onInspectPeer={onInspectPeer}
              pendingAddSymbols={pendingAddSymbols}
            />
          )}
          {openTab === 'calc' && (
            <StatelessCalcPanel
              key={`${row.symbol}-${row.active_model}-${row.as_of ?? ''}-${row.price ?? ''}-${calcPrefillSeq}`}
              row={row}
              dossierView={dossierView}
              prefill={calcPrefill}
            />
          )}
        </div>
      </aside>
    </div>
  )
}
