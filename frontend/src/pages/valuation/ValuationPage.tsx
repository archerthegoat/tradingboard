import { useEffect } from 'react'
import { useNavigate, useSearchParams } from 'react-router'
import { useQuickFact } from '@/components/QuickFactContext'

function extractSymbolFromParams(searchParams: URLSearchParams): string | null {
  const direct = searchParams.get('symbol')?.trim().toUpperCase()
  if (direct) return direct
  const multi = searchParams
    .get('symbols')
    ?.split(/[,\s]+/)
    .map((s) => s.trim().toUpperCase())
    .find(Boolean)
  return multi ?? null
}

/**
 * Retired `/valuation` route redirector (v8.0):
 * redirects cleanly to `/radar` and, if `?symbol=SYM` (or `?symbols=SYM`) is present,
 * opens the Global Ticker Inspector Drawer (`QuickFactDrawer`) for that symbol.
 */
export function ValuationPage() {
  const [searchParams] = useSearchParams()
  const navigate = useNavigate()
  const { openQuickFact } = useQuickFact()

  useEffect(() => {
    const sym = extractSymbolFromParams(searchParams)
    if (sym) {
      openQuickFact(sym)
    }
    void navigate('/radar', { replace: true })
  }, [navigate, openQuickFact, searchParams])

  return null
}
