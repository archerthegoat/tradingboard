import { useEffect } from 'react'
import { useNavigate, useParams, useSearchParams } from 'react-router'
import { useQuickFact } from '@/components/QuickFactContext'

function normalizeSymbol(raw: string | null | undefined): string | null {
  const cleaned = raw?.trim().toUpperCase()
  return cleaned ? cleaned : null
}

function extractSymbolFromParams(pathSymbol: string | undefined, searchParams: URLSearchParams): string | null {
  const fromPath = normalizeSymbol(pathSymbol)
  if (fromPath) return fromPath
  const direct = normalizeSymbol(searchParams.get('symbol'))
  if (direct) return direct
  const multi = searchParams
    .get('symbols')
    ?.split(/[,\s]+/)
    .map((s) => s.trim().toUpperCase())
    .find(Boolean)
  return multi ?? null
}

/**
 * Retired `/valuation` and `/valuation/:symbol` route redirector (v8.0 / v11.0):
 * redirects cleanly to `/radar` and, if `:symbol`, `?symbol=SYM`, or `?symbols=SYM` is present,
 * opens the Global Ticker Inspector Drawer (`QuickFactDrawer`) for that symbol.
 */
export function ValuationPage() {
  const { symbol: pathSymbol } = useParams<{ symbol?: string }>()
  const [searchParams] = useSearchParams()
  const navigate = useNavigate()
  const { openQuickFact } = useQuickFact()

  useEffect(() => {
    const sym = extractSymbolFromParams(pathSymbol, searchParams)
    if (sym) {
      openQuickFact(sym)
    }
    void navigate('/radar', { replace: true })
  }, [navigate, openQuickFact, pathSymbol, searchParams])

  return null
}
