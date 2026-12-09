/**
 * Frontend-only display abbreviations for the 9 custom sector baskets.
 *
 * Canonical API / CLI / URL / SQLite symbols (`QUANTUM`, `CYBERSEC`, `AIPOWER`, `ORBITAL`,
 * `RETAIL`, `SERV`, `OPTX`, `MEM`, `AIDC`) remain unchanged everywhere in data contracts,
 * URL parameters, hover tooltips, and drawer headers. Real tradable ETFs (`SMH`, `IGV`,
 * `XLK`, ...) always render their ticker code.
 */
export const BASKET_SHORT_NAME: Readonly<Record<string, string>> = {
  QUANTUM: '量子',
  CYBERSEC: '网安',
  AIPOWER: 'AI电力',
  ORBITAL: '航天',
  RETAIL: '零售',
  SERV: '服务器',
  OPTX: '光通信',
  MEM: '存储',
  AIDC: 'AI云',
}

export function basketShortName(symbol: string): string | null {
  return BASKET_SHORT_NAME[symbol.toUpperCase()] ?? null
}

/** Compact label for RRG trail heads: 2-3 char Chinese short name for custom baskets, ticker for real ETFs. */
export function formatRrgLabel(symbol: string): string {
  return basketShortName(symbol) ?? symbol
}

/** Full canonical tooltip text preserving both symbol and full label. */
export function formatBasketTooltip(symbol: string, label: string): string {
  return `${symbol} · ${label}（自建篮子）`
}
