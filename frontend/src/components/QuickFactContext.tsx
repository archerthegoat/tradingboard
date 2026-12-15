import { createContext, lazy, type ReactNode, Suspense, useCallback, useContext, useMemo, useState } from 'react'

const QuickFactDrawer = lazy(() =>
  import('./QuickFactDrawer').then((m) => ({ default: m.QuickFactDrawer })),
)

export type QuickFactContextValue = {
  symbol: string | null
  openQuickFact: (symbol: string) => void
  closeQuickFact: () => void
}

const QuickFactContext = createContext<QuickFactContextValue | null>(null)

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

/**
 * Hook for opening the global QuickFactDrawer from any ticker badge across workbenches.
 * Safe outside QuickFactProvider (no-op handlers in isolated unit tests).
 */
export function useQuickFact(): QuickFactContextValue {
  const ctx = useContext(QuickFactContext)
  if (ctx) return ctx
  return {
    symbol: null,
    openQuickFact: () => {},
    closeQuickFact: () => {},
  }
}
