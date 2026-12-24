import { lazy, type ReactNode, Suspense, useCallback, useMemo, useState } from 'react'
import { QuickFactContext, type QuickFactContextValue } from './quickFactStore'

const QuickFactDrawer = lazy(() =>
  import('./QuickFactDrawer').then((m) => ({ default: m.QuickFactDrawer })),
)

/**
 * App-level QuickFact context lazily mounting QuickFactDrawer only when opened.
 */
export function QuickFactProvider({
  children,
  renderDrawer,
}: {
  children: ReactNode
  renderDrawer?: (symbol: string | null, onClose: () => void) => ReactNode
}) {
  const [symbol, setSymbol] = useState<string | null>(null)
  const [selectionSeq, setSelectionSeq] = useState(0)

  const openQuickFact = useCallback((rawSymbol: string) => {
    const cleaned = rawSymbol.trim().toUpperCase()
    if (!cleaned) return
    setSymbol(cleaned)
    setSelectionSeq((seq) => seq + 1)
  }, [])

  const closeQuickFact = useCallback(() => {
    setSymbol(null)
  }, [])

  const value = useMemo<QuickFactContextValue>(
    () => ({ symbol, selectionSeq, openQuickFact, closeQuickFact }),
    [symbol, selectionSeq, openQuickFact, closeQuickFact],
  )

  return (
    <QuickFactContext.Provider value={value}>
      {children}
      {renderDrawer
        ? renderDrawer(symbol, closeQuickFact)
        : symbol != null && (
            <Suspense
              fallback={
                <aside
                  role="status"
                  aria-busy="true"
                  aria-label="加载标的速览"
                  className="tb-quartz-rail fixed inset-y-0 right-0 z-[45] flex w-[500px] max-w-[95vw] flex-col gap-3 p-5"
                >
                  <div className="h-7 w-40 animate-pulse rounded bg-slate-900/[0.08]" />
                  <div className="h-24 animate-pulse rounded-lg bg-slate-900/[0.06]" />
                  <div className="h-32 animate-pulse rounded-lg bg-slate-900/[0.06]" />
                </aside>
              }
            >
              <QuickFactDrawer symbol={symbol} onSelectSymbol={openQuickFact} onClose={closeQuickFact} />
            </Suspense>
          )}
    </QuickFactContext.Provider>
  )
}
