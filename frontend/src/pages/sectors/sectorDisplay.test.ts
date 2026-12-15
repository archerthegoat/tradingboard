// @vitest-environment node
import { describe, expect, test } from 'vitest'
import {
  BASKET_SHORT_NAME,
  basketShortName,
  formatBasketTooltip,
  formatRrgLabel,
} from './sectorDisplay'

const EXPECTED_BASKETS: ReadonlyArray<readonly [string, string]> = [
  ['QUANTUM', '量子'],
  ['CYBERSEC', '网安'],
  ['AIPOWER', 'AI电力'],
  ['ORBITAL', '航天'],
  ['RETAIL', '零售'],
  ['SERV', '服务器'],
  ['OPTX', '光通信'],
  ['MEM', '存储'],
  ['AIDC', 'AI云'],
]

describe('BASKET_SHORT_NAME & basketShortName', () => {
  test('maps all 9 custom baskets to their Chinese short names', () => {
    expect(Object.keys(BASKET_SHORT_NAME)).toHaveLength(9)
    expect(BASKET_SHORT_NAME).toEqual(Object.fromEntries(EXPECTED_BASKETS))
    for (const [symbol, shortName] of EXPECTED_BASKETS) {
      expect(basketShortName(symbol)).toBe(shortName)
    }
  })

  test('performs case-insensitive lookup for custom baskets', () => {
    expect(basketShortName('aidc')).toBe('AI云')
    expect(basketShortName('CyberSec')).toBe('网安')
    expect(basketShortName('aiPower')).toBe('AI电力')
  })

  test('returns null for real ETFs, unknown symbols, and empty strings', () => {
    for (const symbol of ['SMH', 'XLK', 'IGV', 'UNKNOWN', '']) {
      expect(basketShortName(symbol)).toBeNull()
    }
  })
})

describe('formatRrgLabel', () => {
  test('returns compact Chinese short name for custom baskets', () => {
    for (const [symbol, shortName] of EXPECTED_BASKETS) {
      expect(formatRrgLabel(symbol)).toBe(shortName)
    }
    expect(formatRrgLabel('aidc')).toBe('AI云')
  })

  test('preserves original ticker for real ETFs and unknown symbols', () => {
    for (const symbol of ['SMH', 'XLK', 'smh', 'UNKNOWN', '']) {
      expect(formatRrgLabel(symbol)).toBe(symbol)
    }
  })
})

describe('formatBasketTooltip', () => {
  test('formats canonical symbol, label, and custom basket suffix', () => {
    expect(formatBasketTooltip('AIDC', 'NeoCloud')).toBe('AIDC · NeoCloud（自建篮子）')
    expect(formatBasketTooltip('CYBERSEC', '网络安全')).toBe('CYBERSEC · 网络安全（自建篮子）')
    expect(formatBasketTooltip('OPTX', '光通信')).toBe('OPTX · 光通信（自建篮子）')
  })
})
