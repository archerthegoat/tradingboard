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

  const openQuickFact = useCallback((rawSymbol: string) => {
    const cleaned = rawSymbol.trim().toUpperCase()
    if (!cleaned) return
    setSymbol(cleaned)
  }, [])

  const closeQuickFact = useCallback(() => {
    setSymbol(null)
  }, [])

  const value = useMemo<QuickFactContextValue>(
    () => ({ symbol, openQuickFact, closeQuickFact }),
    [symbol, openQuickFact, closeQuickFact],
  )

  return (
    <QuickFactContext.Provider value={value}>
      {children}
      {renderDrawer
        ? renderDrawer(symbol, closeQuickFact)
        : symbol != null && (
            <Suspense fallback={null}>
              <QuickFactDrawer symbol={symbol} onSelectSymbol={openQuickFact} onClose={closeQuickFact} />
            </Suspense>
          )}
    </QuickFactContext.Provider>
  )
}
