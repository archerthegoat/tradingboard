import { ArrowUpRight, X } from 'lucide-react'
import { createContext, type ReactNode, useCallback, useContext, useMemo, useState } from 'react'
import { Link } from 'react-router'
import { ESC_PRIORITY, useEscHandler } from '@/lib/hotkeysStore'

export type QuickFactContextValue = {
  symbol: string | null
  openQuickFact: (symbol: string) => void
  closeQuickFact: () => void
}

const QuickFactContext = createContext<QuickFactContextValue | null>(null)

/**
 * Lightweight app-level QuickFact context + stub drawer slot wired in Wave B2 so
 * Wave C2 (/market) and Wave C3 (full QuickFactDrawer) can branch in parallel
 * with zero merge conflicts on App.tsx.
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
      {renderDrawer ? renderDrawer(symbol, closeQuickFact) : <QuickFactStubDrawer symbol={symbol} onClose={closeQuickFact} />}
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

function QuickFactStubDrawer({ symbol, onClose }: { symbol: string | null; onClose: () => void }) {
  useEscHandler(ESC_PRIORITY.INSPECTOR, symbol != null, onClose)

  if (!symbol) return null

  return (
    <>
      <div
        aria-hidden="true"
        onClick={onClose}
        className="fixed inset-0 z-30 bg-black/65 backdrop-blur-[2px]"
      />
      <aside
        aria-label={`标的速览 ${symbol}`}
        className="fixed inset-y-0 right-0 z-40 flex w-[460px] max-w-[94vw] flex-col border-l border-border-strong bg-elevated text-foreground shadow-2xl"
      >
        <header className="flex items-center justify-between gap-2 border-b border-border px-4 py-3">
          <div className="flex min-w-0 items-baseline gap-2">
            <span className="font-mono text-base font-semibold tracking-tight text-foreground">{symbol}</span>
            <span className="rounded border border-border-strong bg-inset px-1.5 py-0.5 text-[10px] text-muted-foreground">
              标的速览
            </span>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="关闭标的速览"
            className="inline-flex h-7 w-7 items-center justify-center rounded border border-transparent text-muted-foreground transition-colors hover:border-border-strong hover:bg-hover hover:text-foreground"
          >
            <X className="h-3.5 w-3.5" aria-hidden="true" />
          </button>
        </header>
        <div className="flex flex-1 flex-col gap-3 overflow-y-auto p-4 text-xs text-muted-foreground">
          <div className="rounded-md border border-border bg-surface p-3 leading-relaxed">
            <p className="font-medium text-foreground">只读上下文标的速览槽位</p>
            <p className="mt-1">
              当前处于保持上下文的只读预览抽屉，可直接跳转至估值事实工作台查看 <code className="font-mono text-foreground">{symbol}</code> 的完整财务质量、5 年历史估值分位带与 Reverse DCF 敏感性矩阵。
            </p>
          </div>
          <div className="mt-auto flex flex-wrap items-center gap-2 border-t border-border pt-3">
            <Link
              to={`/valuation?symbols=${encodeURIComponent(symbol)}&symbol=${encodeURIComponent(symbol)}`}
              onClick={onClose}
              className="inline-flex h-8 items-center gap-1.5 rounded-md bg-sky-500 px-3 text-xs font-medium text-canvas transition-colors hover:bg-sky-400"
            >
              <span>打开完整估值事实</span>
              <ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" />
            </Link>
            <Link
              to={`/market?tab=sectors&symbol=${encodeURIComponent(symbol)}`}
              onClick={onClose}
              className="inline-flex h-8 items-center gap-1 rounded-md border border-border-strong bg-surface px-3 text-xs text-foreground transition-colors hover:bg-hover"
            >
              <span>查看板块轮动</span>
            </Link>
          </div>
        </div>
      </aside>
    </>
  )
}
