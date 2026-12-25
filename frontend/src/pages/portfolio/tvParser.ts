/**
 * Pure TradingView watchlist export parser mirroring backend `tv_parser.py`.
 * Strips UTF-8 BOM, `###` section headers, CSV headers, and `EXCHANGE:TICKER` prefixes,
 * filters known non-US / crypto / FX / index / futures exchanges, validates US equity/ETF
 * ticker syntax, and deduplicates while preserving insertion order.
 */

export const NON_US_EXCHANGES: ReadonlySet<string> = new Set([
  'TSE',
  'HKEX',
  'SSE',
  'SZSE',
  'LSE',
  'XETR',
  'EPA',
  'BIT',
  'TSX',
  'ASX',
  'KRX',
  'TWSE',
  'NSE',
  'BSE',
  'BINANCE',
  'COINBASE',
  'KRAKEN',
  'CRYPTO',
  'FX',
  'OANDA',
  'FOREXCOM',
  'INDEX',
  'TVC',
  'ECONOMICS',
  'FRED',
  'CBOE',
  'CME',
  'CBOT',
  'COMEX',
  'NYMEX',
])

const CSV_SYMBOL_HEADER_NAMES: ReadonlySet<string> = new Set([
  'SYMBOL',
  'TICKER',
  'CODE',
  'INSTRUMENT',
  'SYMBOLS',
  'TICKERS',
])

/** US stock/ETF ticker: 1-5 uppercase letters, optional single-letter share class (e.g. BRK.B / BRK-B). */
export const US_TICKER_RE = /^[A-Z]{1,5}(?:[.-][A-Z])?$/

export type WatchlistBucketKey = 'portfolio' | 'plan' | 'watch'

export type WatchlistDiffMovedEntry = {
  symbol: string
  from: WatchlistBucketKey
  to: WatchlistBucketKey
}

export type WatchlistSyncDiff = {
  added: Array<{ symbol: string; bucket: WatchlistBucketKey }>
  removed: Array<{ symbol: string; bucket: WatchlistBucketKey }>
  moved: WatchlistDiffMovedEntry[]
  hasChanges: boolean
}

/**
 * Validates a single manually typed ticker symbol (strictly symbol string only; rejects weights/shares/amounts).
 */
export function validateManualTickerInput(raw: string): { symbol: string | null; error: string | null } {
  const trimmed = raw.trim()
  if (!trimmed) {
    return { symbol: null, error: '请输入标的代码（如 NVDA、SPY）' }
  }
  const stripped = trimmed.includes(':') ? trimmed.split(':').pop()!.trim() : trimmed
  const upper = stripped.toUpperCase()
  if (/[%$€£¥=,]/.test(trimmed) || /\s/.test(trimmed) || /\d/.test(stripped)) {
    return { symbol: null, error: '仅支持输入单一美股代码，禁止包含权重、股数、金额或多余符号' }
  }
  if (!US_TICKER_RE.test(upper)) {
    return { symbol: null, error: '代码格式无效（仅支持 1-5 位字母及可选类别后缀，如 BRK.B）' }
  }
  return { symbol: upper, error: null }
}

/**
 * Computes explicit added / removed / bucket-moved diff between current buckets and target buckets.
 */
export function computeWatchlistSyncDiff(
  current: { portfolio: readonly string[]; plan: readonly string[]; watch?: readonly string[] },
  next: { portfolio: readonly string[]; plan: readonly string[]; watch?: readonly string[]; pruneWatch?: boolean },
): WatchlistSyncDiff {
  const curMap = new Map<string, WatchlistBucketKey>()
  for (const s of current.watch ?? []) {
    const up = s.trim().toUpperCase()
    if (up) curMap.set(up, 'watch')
  }
  for (const s of current.plan) {
    const up = s.trim().toUpperCase()
    if (up) curMap.set(up, 'plan')
  }
  for (const s of current.portfolio) {
    const up = s.trim().toUpperCase()
    if (up) curMap.set(up, 'portfolio')
  }

  const nextMap = new Map<string, WatchlistBucketKey>()
  for (const s of next.watch ?? []) {
    const up = s.trim().toUpperCase()
    if (up) nextMap.set(up, 'watch')
  }
  for (const s of next.plan) {
    const up = s.trim().toUpperCase()
    if (up) nextMap.set(up, 'plan')
  }
  for (const s of next.portfolio) {
    const up = s.trim().toUpperCase()
    if (up) nextMap.set(up, 'portfolio')
  }

  const added: Array<{ symbol: string; bucket: WatchlistBucketKey }> = []
  const removed: Array<{ symbol: string; bucket: WatchlistBucketKey }> = []
  const moved: WatchlistDiffMovedEntry[] = []

  for (const [sym, toBucket] of nextMap.entries()) {
    const fromBucket = curMap.get(sym)
    if (!fromBucket) {
      added.push({ symbol: sym, bucket: toBucket })
    } else if (fromBucket !== toBucket) {
      moved.push({ symbol: sym, from: fromBucket, to: toBucket })
    }
  }

  for (const [sym, fromBucket] of curMap.entries()) {
    if (nextMap.has(sym)) continue
    if (fromBucket === 'watch' && !next.pruneWatch) continue
    removed.push({ symbol: sym, bucket: fromBucket })
  }

  added.sort((a, b) => a.bucket.localeCompare(b.bucket) || a.symbol.localeCompare(b.symbol))
  removed.sort((a, b) => a.bucket.localeCompare(b.bucket) || a.symbol.localeCompare(b.symbol))
  moved.sort((a, b) => a.symbol.localeCompare(b.symbol))

  return {
    added,
    removed,
    moved,
    hasChanges: added.length > 0 || removed.length > 0 || moved.length > 0,
  }
}

export type TradingViewParseResult = {
  symbols: string[]
  filteredNonUsCount: number
  filteredHeaderCount: number
  filteredInvalidCount: number
}

function stripQuotes(raw: string): string {
  const trimmed = raw.trim()
  if (
    (trimmed.startsWith('"') && trimmed.endsWith('"')) ||
    (trimmed.startsWith("'") && trimmed.endsWith("'"))
  ) {
    return trimmed.slice(1, -1).trim()
  }
  return trimmed
}

function splitCsvRow(line: string): string[] {
  const cols: string[] = []
  let current = ''
  let inQuotes = false
  for (let i = 0; i < line.length; i += 1) {
    const ch = line[i]!
    if (ch === '"') {
      if (inQuotes && line[i + 1] === '"') {
        current += '"'
        i += 1
      } else {
        inQuotes = !inQuotes
      }
    } else if (ch === ',' && !inQuotes) {
      cols.push(current)
      current = ''
    } else {
      current += ch
    }
  }
  cols.push(current)
  return cols
}

function splitDelimitedLine(line: string): string[] {
  const cols: string[] = []
  let current = ''
  let inQuotes = false
  for (let i = 0; i < line.length; i += 1) {
    const ch = line[i]!
    if (ch === '"') {
      if (inQuotes && line[i + 1] === '"') {
        current += '"'
        i += 1
      } else {
        inQuotes = !inQuotes
      }
    } else if ((ch === ',' || ch === ';' || ch === '\t') && !inQuotes) {
      cols.push(current)
      current = ''
    } else {
      current += ch
    }
  }
  cols.push(current)
  return cols
}

function detectCsvHeaderColumn(line: string): number | null {
  const cols = splitCsvRow(line).map((c) => stripQuotes(c).toUpperCase())
  if (cols.length === 0) return null
  const symbolColIdx = cols.findIndex((c) => CSV_SYMBOL_HEADER_NAMES.has(c))
  if (symbolColIdx >= 0) {
    if (cols.length === 1) return 0
    return symbolColIdx
  }
  return null
}

/**
 * Parses a raw TradingView `.txt` / `.csv` export or pasted symbol list into deduplicated US symbols
 * along with filtered-item diagnostics for live UI previews.
 */
export function parseTradingViewDetails(rawText: string): TradingViewParseResult {
  const symbols: string[] = []
  const seen = new Set<string>()
  let filteredNonUsCount = 0
  let filteredHeaderCount = 0
  let filteredInvalidCount = 0

  if (!rawText || typeof rawText !== 'string') {
    return { symbols, filteredNonUsCount, filteredHeaderCount, filteredInvalidCount }
  }

  const cleaned = rawText.replace(/^\uFEFF/, '')
  const lines = cleaned.split(/\r?\n/)

  let csvSymbolCol: number | null = null
  let checkedFirstNonEmpty = false

  const consumeToken = (rawToken: string) => {
    const token = stripQuotes(rawToken)
    if (!token) return
    if (token.startsWith('###') || token.startsWith('#')) {
      filteredHeaderCount += 1
      return
    }

    let candidate = token
    if (token.includes(':')) {
      const parts = token.split(':')
      if (parts.length !== 2) {
        filteredInvalidCount += 1
        return
      }
      const exchange = parts[0]!.trim().toUpperCase()
      if (NON_US_EXCHANGES.has(exchange)) {
        filteredNonUsCount += 1
        return
      }
      candidate = parts[1]!.trim()
    }

    const upper = candidate.toUpperCase()
    if (!US_TICKER_RE.test(upper)) {
      filteredInvalidCount += 1
      return
    }
    if (!seen.has(upper)) {
      seen.add(upper)
      symbols.push(upper)
    }
  }

  for (const rawLine of lines) {
    const line = rawLine.trim()
    if (!line) continue

    if (!checkedFirstNonEmpty) {
      if ((line.startsWith('###') || line.startsWith('#')) && !/[,;\t]/.test(line)) {
        filteredHeaderCount += 1
        continue
      }
      checkedFirstNonEmpty = true
      const headerCol = detectCsvHeaderColumn(line)
      if (headerCol !== null) {
        filteredHeaderCount += 1
        // Multi-column CSV: extract only the detected Symbol/Ticker column on subsequent rows.
        if (splitCsvRow(line).length > 1) {
          csvSymbolCol = headerCol
        }
        continue
      }
    }

    if (csvSymbolCol !== null) {
      if (line.startsWith('###') || line.startsWith('#')) {
        filteredHeaderCount += 1
        continue
      }
      const cols = splitCsvRow(line)
      const cell = cols[csvSymbolCol] ?? ''
      if (!cell.trim()) continue
      consumeToken(cell)
      continue
    }

    // Quote-aware split on commas/semicolons/tabs so `"### Core, Tech",NASDAQ:NVDA` stays intact.
    const chunks = splitDelimitedLine(line)
    for (const rawChunk of chunks) {
      const chunk = stripQuotes(rawChunk)
      if (!chunk) continue
      if (chunk.startsWith('###') || chunk.startsWith('#')) {
        filteredHeaderCount += 1
        continue
      }
      if (/\s/.test(chunk)) {
        for (const sub of chunk.split(/\s+/)) {
          consumeToken(sub)
        }
      } else {
        consumeToken(chunk)
      }
    }
  }

  return {
    symbols,
    filteredNonUsCount,
    filteredHeaderCount,
    filteredInvalidCount,
  }
}

/**
 * Parses TradingView export text into a deduplicated, order-preserving array of valid US ticker symbols.
 */
export function parseTradingViewSymbols(rawText: string): string[] {
  return parseTradingViewDetails(rawText).symbols
}
