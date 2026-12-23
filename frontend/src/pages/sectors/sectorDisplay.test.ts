// @vitest-environment node
import { describe, expect, test } from 'vitest'
import {
  describeHoldingsHeader,
  formatBasketTooltip,
  formatRrgLabel,
  formatSectorIdentity,
  isCoverageIncomplete,
  isQuickFactEligible,
  isSignificantOutflow,
  resolveAssetClass,
  resolveShortLabel,
} from './sectorDisplay'

describe('resolveShortLabel & formatRrgLabel (backend short_label driven)', () => {
  test('derives short label from short_label ?? label ?? symbol with safe fallbacks', () => {
    expect(resolveShortLabel({ symbol: 'SYNTH_A', label: '合成篮子全称', short_label: '合成简称' })).toBe('合成简称')
    expect(resolveShortLabel({ symbol: 'SYNTH_B', label: '合成篮子全称', short_label: null })).toBe('合成篮子全称')
    expect(resolveShortLabel({ symbol: 'SMH', label: '', short_label: '   ' })).toBe('SMH')
  })

  test('formatRrgLabel uses short_label for baskets and preserves ticker for ETFs', () => {
    expect(formatRrgLabel('SYNTH_A', { short_label: '合成简称', label: '合成全称', asset_class: 'basket' })).toBe('合成简称')
    expect(formatRrgLabel('SYNTH_B', { short_label: null, label: '合成全称', asset_class: 'basket' })).toBe('合成全称')
    expect(formatRrgLabel('SMH', { short_label: null, label: '半导体', asset_class: 'etf' })).toBe('SMH')
    expect(formatRrgLabel('XLK')).toBe('XLK')
  })
})

describe('formatBasketTooltip', () => {
  test('formats canonical symbol, label, and custom basket suffix', () => {
    expect(formatBasketTooltip('SYNTH_A', '合成赛道A')).toBe('SYNTH_A · 合成赛道A（自建篮子）')
    expect(formatBasketTooltip('SYNTH_B', '合成赛道B')).toBe('SYNTH_B · 合成赛道B（自建篮子）')
  })
})

describe('v14 dual identity, 2-class helpers, warning predicates & holdings header', () => {
  test('formatSectorIdentity uses backend short_label with clean fallback to label or code', () => {
    expect(formatSectorIdentity('SYNTH_A', '合成服务器与液冷', '合成服')).toEqual({
      name: '合成服',
      fullLabel: '合成服务器与液冷',
      code: 'SYNTH_A',
      dual: '合成服 · SYNTH_A',
      extraSubtitle: '合成服务器与液冷',
    })
    expect(formatSectorIdentity('SMH', '半导体', null)).toEqual({
      name: '半导体',
      fullLabel: '半导体',
      code: 'SMH',
      dual: '半导体 · SMH',
      extraSubtitle: null,
    })
    expect(formatSectorIdentity('XLK', '科技')).toEqual({
      name: '科技',
      fullLabel: '科技',
      code: 'XLK',
      dual: '科技 · XLK',
      extraSubtitle: null,
    })
  })

  test('resolveAssetClass & isQuickFactEligible enforce 2-class + index boundaries without hardcoded symbols', () => {
    expect(resolveAssetClass({ symbol: 'SMH', asset_class: 'etf', weighting_mode: 'etf' })).toBe('etf')
    expect(resolveAssetClass({ symbol: 'SYNTH_A', asset_class: 'basket', weighting_mode: 'capped_cw' })).toBe('basket')
    expect(resolveAssetClass({ symbol: 'SYNTH_B', weighting_mode: 'equal_weight_fallback' })).toBe('basket')
    expect(resolveAssetClass({ symbol: 'SYNTH_C', short_label: '合成C' })).toBe('basket')

    expect(isQuickFactEligible('SMH', 'etf')).toBe(true)
    expect(isQuickFactEligible('XLK', 'etf')).toBe(true)
    expect(isQuickFactEligible('SYNTH_A', 'basket')).toBe(false)
    expect(isQuickFactEligible('DJI', 'etf')).toBe(false)
    expect(isQuickFactEligible('SPX', 'etf')).toBe(false)
  })

  test('warning predicates evaluate coverage < 70% and large_net_pct_dv <= -1.0%', () => {
    expect(isCoverageIncomplete({ data_incomplete: true, bar_coverage_pct: 90 })).toBe(true)
    expect(isCoverageIncomplete({ data_incomplete: false, bar_coverage_pct: 69.9 })).toBe(true)
    expect(isCoverageIncomplete({ data_incomplete: false, bar_coverage_pct: 70 })).toBe(false)
    expect(isCoverageIncomplete({ data_incomplete: false, bar_coverage_pct: null })).toBe(false)

    expect(isSignificantOutflow(-1.0)).toBe(true)
    expect(isSignificantOutflow(-2.4)).toBe(true)
    expect(isSignificantOutflow(-0.99)).toBe(false)
    expect(isSignificantOutflow(null)).toBe(false)
  })

  test('describeHoldingsHeader formats official ETF N-PORT vs custom basket and muted coverage badge', () => {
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
    expect(basketSummary.incompleteBadge).toBe('覆盖 50%')
  })
})
