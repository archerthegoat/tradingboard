import { Check, Copy, ExternalLink } from 'lucide-react'
import { type MouseEvent, useEffect, useMemo, useRef, useState } from 'react'
import { cn } from '@/lib/utils'

export type TradingViewKeyLevel = {
  label: string
  value: number | string | null | undefined
}

export type TradingViewKeyLevelsMap = {
  close?: number | null
  price?: number | null
  sma20?: number | null
  ema20?: number | null
  sma50?: number | null
  ma50?: number | null
  sma200?: number | null
  ma200?: number | null
  high_52w?: number | null
  low_52w?: number | null
  p20?: number | null
  p50?: number | null
  p80?: number | null
  [key: string]: number | string | null | undefined
}

export type TradingViewKeyLevelsInput = readonly TradingViewKeyLevel[] | TradingViewKeyLevelsMap | null | undefined

export type TradingViewLinkProps = {
  symbol: string
  keyLevels?: TradingViewKeyLevelsInput
  compact?: boolean
  stopPropagation?: boolean
  className?: string
}

const INDEX_ALIASES: Record<string, string> = {
  '^GSPC': 'SPX',
  '^NDX': 'NDX',
  '^VIX': 'VIX',
  '^TNX': 'TNX',
  '^RUT': 'RUT',
}

const CANONICAL_LEVEL_KEYS: ReadonlyArray<readonly [string, string]> = [
  ['close', '现价'],
  ['price', '现价'],
  ['sma20', '20DMA'],
  ['ema20', '20EMA'],
  ['sma50', '50DMA'],
  ['ma50', '50DMA'],
  ['sma200', '200DMA'],
  ['ma200', '200DMA'],
  ['high_52w', '52W高'],
  ['low_52w', '52W低'],
  ['p20', 'P20'],
  ['p50', 'P50'],
  ['p80', 'P80'],
]

function normalizeSymbol(raw: string): string {
  const cleaned = raw.trim().toUpperCase()
  if (!cleaned) return ''
  return INDEX_ALIASES[cleaned] ?? cleaned.replace(/^\^/, '')
}

function formatLevelValue(val: number | string | null | undefined): string | null {
  if (val == null) return null
  if (typeof val === 'number') {
    if (!Number.isFinite(val)) return null
    return val.toFixed(2)
  }
  const trimmed = val.trim()
  return trimmed ? trimmed : null
}

function formatKeyLevelsText(symbol: string, keyLevels: TradingViewKeyLevelsInput): string {
  if (!symbol || !keyLevels) return ''
  const segments: string[] = []

  if (Array.isArray(keyLevels)) {
    for (const item of keyLevels) {
      const label = item.label.trim()
      const formatted = formatLevelValue(item.value)
      if (!label || !formatted) continue
      segments.push(`${label} ${formatted}`)
    }
  } else {
    const levelMap = keyLevels as TradingViewKeyLevelsMap
    const consumed = new Set<string>()
    const usedLabels = new Set<string>()

    for (const [key, label] of CANONICAL_LEVEL_KEYS) {
      if (!(key in levelMap)) continue
      consumed.add(key)
      if (usedLabels.has(label)) continue
      const formatted = formatLevelValue(levelMap[key])
      if (!formatted) continue
      usedLabels.add(label)
      segments.push(`${label} ${formatted}`)
    }

    for (const [key, rawVal] of Object.entries(levelMap)) {
      if (consumed.has(key)) continue
      const formatted = formatLevelValue(rawVal)
      if (!formatted) continue
      segments.push(`${key} ${formatted}`)
    }
  }

  return segments.length > 0 ? `${symbol} | ${segments.join(' | ')}` : ''
}

async function copyTextToClipboard(text: string): Promise<boolean> {
  if (typeof navigator !== 'undefined' && navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
    try {
      await navigator.clipboard.writeText(text)
      return true
    } catch {
      // Fall through to legacy execCommand fallback.
    }
  }
  if (typeof document === 'undefined') return false
  try {
    const area = document.createElement('textarea')
    area.value = text
    area.setAttribute('readonly', '')
    area.style.position = 'fixed'
    area.style.opacity = '0'
    area.style.pointerEvents = 'none'
    document.body.appendChild(area)
    area.select()
    const ok = document.execCommand('copy')
    document.body.removeChild(area)
    return ok
  } catch {
    return false
  }
}

/**
 * Compact external handoff link to TradingView plus optional 1-click key-level clipboard copy.
 */
export function TradingViewLink({
  symbol,
  keyLevels,
  compact = false,
  stopPropagation = false,
  className,
}: TradingViewLinkProps) {
  const normalized = useMemo(() => normalizeSymbol(symbol), [symbol])
  const formattedLevels = useMemo(() => formatKeyLevelsText(normalized, keyLevels), [normalized, keyLevels])
  const [copied, setCopied] = useState(false)
  const resetTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)

  useEffect(
    () => () => {
      if (resetTimerRef.current !== null) clearTimeout(resetTimerRef.current)
    },
    [],
  )

  if (!normalized) return null

  const tvUrl = `https://www.tradingview.com/chart/?symbol=${encodeURIComponent(normalized)}`
  const pillBase = compact
    ? 'inline-flex h-7 items-center gap-1 rounded border px-2 text-xs font-medium whitespace-nowrap transition-colors'
    : 'inline-flex h-8 items-center gap-1.5 rounded-md border px-2.5 text-xs font-medium whitespace-nowrap transition-colors'

  const handleLinkClick = (e: MouseEvent<HTMLAnchorElement>) => {
    if (stopPropagation) e.stopPropagation()
  }

  const handleCopy = async (e: MouseEvent<HTMLButtonElement>) => {
    if (stopPropagation) e.stopPropagation()
    if (!formattedLevels) return
    const ok = await copyTextToClipboard(formattedLevels)
    if (!ok) return
    setCopied(true)
    if (resetTimerRef.current !== null) clearTimeout(resetTimerRef.current)
    resetTimerRef.current = setTimeout(() => {
      resetTimerRef.current = null
      setCopied(false)
    }, 1800)
  }

  return (
    <span className={cn('inline-flex flex-wrap items-center gap-1.5', className)}>
      <a
        href={tvUrl}
        target="_blank"
        rel="noopener noreferrer"
        onClick={handleLinkClick}
        aria-label={`在 TradingView 打开 ${normalized}`}
        title={`在 TradingView 查看 ${normalized} 图表`}
        className={cn(
          pillBase,
          'border-border-strong bg-canvas text-info hover:border-sky-400/50 hover:bg-hover hover:text-primary',
        )}
      >
        <span>在 TradingView 打开 ↗</span>
        <ExternalLink className="h-3 w-3 shrink-0 opacity-80" aria-hidden="true" />
      </a>
      {formattedLevels && (
        <button
          type="button"
          onClick={(e) => void handleCopy(e)}
          aria-label={`复制 ${normalized} 关键位`}
          title={formattedLevels}
          className={cn(
            pillBase,
            copied
              ? 'border-emerald-500/40 bg-emerald-500/15 text-pos'
              : 'border-border-strong bg-surface text-secondary hover:bg-hover hover:text-primary',
          )}
        >
          {copied ? (
            <>
              <Check className="h-3 w-3 shrink-0" aria-hidden="true" />
              <span>已复制</span>
            </>
          ) : (
            <>
              <Copy className="h-3 w-3 shrink-0" aria-hidden="true" />
              <span>复制关键位</span>
            </>
          )}
        </button>
      )}
    </span>
  )
}
