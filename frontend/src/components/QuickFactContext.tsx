import { createContext, type ReactNode, useCallback, useContext, useMemo, useState } from 'react'
import { QuickFactDrawer } from './QuickFactDrawer'

export type QuickFactContextValue = {
  symbol: string | null
  openQuickFact: (symbol: string) => void
  closeQuickFact: () => void
}

const QuickFactContext = createContext<QuickFactContextValue | null>(null)

/**
 * App-level QuickFact context mounting the full Obsidian Dark QuickFactDrawer
 * so clicking any ticker across /market, /radar, /quant, /valuation, or ⌘K
 * slides open an overlay drawer without losing page context.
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
      {renderDrawer ? (
        renderDrawer(symbol, closeQuickFact)
      ) : (
        <QuickFactDrawer symbol={symbol} onSelectSymbol={openQuickFact} onClose={closeQuickFact} />
      )}
    </QuickFactContext.Provider>
  )
}

/**
 * Hook for opening the global QuickFactDrawer from any ticker badge across workbenches.
 * Safe when called outside QuickFactProvider (returns no-op handlers in isolated unit tests).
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
