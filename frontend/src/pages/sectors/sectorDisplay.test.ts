// @vitest-environment node
import { describe, expect, test } from 'vitest'
import {
  BASKET_SHORT_NAME,
  basketShortName,
  describeHoldingsHeader,
  formatBasketTooltip,
  formatRrgLabel,
  formatSectorIdentity,
  isQuickFactEligible,
  resolveAssetClass,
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

describe('v11 dual identity, 2-class helpers & holdings header', () => {
  test('formatSectorIdentity produces consistent dual identity for baskets and ETFs', () => {
    expect(formatSectorIdentity('SERV', '服务器与液冷')).toEqual({
      name: '服务器',
      fullLabel: '服务器与液冷',
      code: 'SERV',
      dual: '服务器 · SERV',
      extraSubtitle: '服务器与液冷',
    })
    expect(formatSectorIdentity('SMH', '半导体')).toEqual({
      name: '半导体',
      fullLabel: '半导体',
      code: 'SMH',
      dual: '半导体 · SMH',
      extraSubtitle: null,
    })
    expect(formatSectorIdentity('AIDC', 'NeoCloud')).toEqual({
      name: 'AI云',
      fullLabel: 'NeoCloud',
      code: 'AIDC',
      dual: 'AI云 · AIDC',
      extraSubtitle: 'NeoCloud',
    })
    expect(formatSectorIdentity('XLK', '科技')).toEqual({
      name: '科技',
      fullLabel: '科技',
      code: 'XLK',
      dual: '科技 · XLK',
      extraSubtitle: null,
    })
  })

  test('resolveAssetClass & isQuickFactEligible enforce 2-class + index boundaries', () => {
    expect(resolveAssetClass({ symbol: 'SMH', asset_class: 'etf', weighting_mode: 'etf' })).toBe('etf')
    expect(resolveAssetClass({ symbol: 'SERV', asset_class: 'basket', weighting_mode: 'capped_cw' })).toBe('basket')
    expect(resolveAssetClass({ symbol: 'AIDC', weighting_mode: 'equal_weight_fallback' })).toBe('basket')

    expect(isQuickFactEligible('SMH', 'etf')).toBe(true)
    expect(isQuickFactEligible('XLK', 'etf')).toBe(true)
    expect(isQuickFactEligible('AIDC', 'basket')).toBe(false)
    expect(isQuickFactEligible('SERV', 'basket')).toBe(false)
    expect(isQuickFactEligible('DJI', 'etf')).toBe(false)
    expect(isQuickFactEligible('SPX', 'etf')).toBe(false)
  })

  test('describeHoldingsHeader formats official ETF N-PORT vs custom basket and incomplete coverage', () => {
    const etfSummary = describeHoldingsHeader({
      asset_class: 'etf',
      holdings: [],
      holdings_source: 'sec_nport',
      holdings_mode: 'issuer_official',
      holdings_total_count: 25,
      holdings_weight_sum_pct: 99.8,
      holdings_as_of: '2026-09-30',
      weighting_mode: 'etf',
      coverage_status: 'complete',
      data_incomplete: false,
      bar_coverage_pct: 100,
    })
    expect(etfSummary.primaryText).toBe('官方持仓 · 25只 · SEC N-PORT 2026-09-30 · 覆盖 99.8%')
    expect(etfSummary.incompleteBadge).toBeNull()

    const basketSummary = describeHoldingsHeader({
      asset_class: 'basket',
      holdings: [],
      holdings_source: 'custom_basket',
      holdings_mode: 'custom_basket',
      holdings_total_count: 6,
      holdings_weight_sum_pct: 100,
      holdings_as_of: '2026-11-06',
      weighting_mode: 'capped_cw',
      coverage_status: 'data_incomplete',
      data_incomplete: true,
      bar_coverage_pct: 50,
    })
    expect(basketSummary.primaryText).toBe('自建篮子 · 6只 · Capped-CW · K线覆盖 50%')
    expect(basketSummary.incompleteBadge).toBe('数据未就绪 · 覆盖 50%')
  })
})
