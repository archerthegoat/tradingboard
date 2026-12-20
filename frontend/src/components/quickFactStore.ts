import { createContext, useContext } from 'react'

export type QuickFactContextValue = {
  symbol: string | null
  selectionSeq: number
  openQuickFact: (symbol: string) => void
  closeQuickFact: () => void
}

export const QuickFactContext = createContext<QuickFactContextValue | null>(null)

/**
 * Hook for opening the global QuickFactDrawer from any ticker badge across workbenches.
 * Safe outside QuickFactProvider (no-op handlers in isolated unit tests).
 */
export function useQuickFact(): QuickFactContextValue {
  const ctx = useContext(QuickFactContext)
  if (ctx) return ctx
  return {
    symbol: null,
    selectionSeq: 0,
    openQuickFact: () => {},
    closeQuickFact: () => {},
  }
}
