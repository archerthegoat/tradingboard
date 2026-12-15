import { X } from 'lucide-react'
import type { DossierViewResponse, ValuationFactsRow } from '@/api/queries'
import { Segmented, type SegmentedOption } from '@/components/Primitives'
import { ESC_PRIORITY, useEscHandler } from '@/lib/hotkeysStore'
import type { DrawerTab } from './helpers'
import { PeersPanel } from './PeersPanel'
import { SymbolDetailPanel } from './SymbolDetailPanel'

const DRAWER_ESC_PRIORITY = ESC_PRIORITY.POPOVER - 10

export function ResearchDrawer({
  openTab,
  row,
  dossierView,
  dossierLoading,
  onChangeTab,
  onClose,
  onInspectPeer,
}: {
  openTab: DrawerTab | null
  row: ValuationFactsRow
  dossierView: DossierViewResponse | null
  dossierLoading: boolean
  onChangeTab: (tab: DrawerTab) => void
  onClose: () => void
  onInspectPeer: (symbol: string) => void
}) {
  useEscHandler(DRAWER_ESC_PRIORITY, openTab != null, onClose)

  if (openTab == null) return null

  const peerCount = dossierView?.live.peers.length ?? 0
  const tabOptions: readonly SegmentedOption<DrawerTab>[] = [
    { value: 'facts', label: '财务事实' },
    { value: 'peers', label: peerCount > 0 ? `同业对标 (${peerCount})` : '同业对标' },
  ]

  return (
    <div className="fixed inset-0 z-40 flex justify-end">
      <div
        aria-hidden="true"
        onClick={onClose}
        className="fixed inset-0 bg-black/65 backdrop-blur-[2px]"
      />
      <aside
        role="dialog"
        aria-modal="false"
        aria-label="财务事实与同业抽屉"
        className="relative z-10 flex h-full w-full max-w-[860px] flex-col border-l border-border-strong bg-canvas text-foreground shadow-2xl"
      >
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border bg-elevated px-4 py-2.5 text-xs">
          <div className="flex flex-wrap items-center gap-2.5">
            <span className="font-mono font-semibold text-foreground">{row.symbol} · 财务事实与同业抽屉</span>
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
            className="inline-flex items-center gap-1 rounded border border-border-strong bg-surface px-2 py-1 text-[11px] text-muted-foreground transition-colors hover:bg-hover hover:text-foreground"
          >
            <X className="h-3.5 w-3.5" aria-hidden="true" />
            <span>关闭 (Esc)</span>
          </button>
        </div>

        <div className="min-h-0 flex-1 overflow-y-auto p-3.5">
          {openTab === 'facts' && <SymbolDetailPanel row={row} />}
          {openTab === 'peers' && (
            <PeersPanel
              row={row}
              view={dossierView}
              isLoading={dossierLoading}
              onInspectPeer={onInspectPeer}
            />
          )}
        </div>
      </aside>
    </div>
  )
}
