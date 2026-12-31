import type {
  DcfHarnessResultModel,
  EstimatesStatusModel,
  ForwardPeCompressionStressModel,
  MultipleMetricKey,
  ScorecardMetricRole,
  ScorecardWarningCode,
  ShareBasisReportModel,
  ValuationArchetypeKey,
  ValuationBubbleVerdict,
  ValuationHarnessOverrides,
  WaccAndDurationModel,
} from '@/api/queries'
import type { ObsidianBadgeTone } from '@/components/Primitives'
import { CATALYST_LABELS } from '@/lib/urlAndLabels'

export const US_VALUATION_TICKER_RE = /^[A-Za-z]{1,6}([.-][A-Za-z])?$/

export function isValidUsValuationTicker(raw: string | null | undefined): boolean {
  if (!raw) return false
  return US_VALUATION_TICKER_RE.test(raw.trim())
}

export function normalizeValuationTicker(raw: string | null | undefined): string {
  return (raw ?? '').trim().toUpperCase()
}

export const isFinNum = (v: number | null | undefined): v is number =>
  typeof v === 'number' && Number.isFinite(v)

/** Compact USD formatter ($T / $B / $M) supporting negative free cash flow cleanly. */
export function fmtUsdCompact(v: number | null | undefined): string {
  if (!isFinNum(v)) return '—'
  const sign = v < 0 ? '-' : ''
  const abs = Math.abs(v)
  if (abs >= 1e12) return `${sign}$${(abs / 1e12).toFixed(2)}T`
  if (abs >= 1e9) return `${sign}$${(abs / 1e9).toFixed(2)}B`
  if (abs >= 1e6) return `${sign}$${(abs / 1e6).toFixed(1)}M`
  if (abs >= 1e3) return `${sign}$${(abs / 1e3).toFixed(1)}K`
  return `${sign}$${abs.toFixed(2)}`
}

export function fmtMultiple(v: number | null | undefined, digits = 2): string {
  if (!isFinNum(v)) return '—'
  return `${v.toFixed(digits)}×`
}

export function fmtPctVal(v: number | null | undefined, digits = 1): string {
  if (!isFinNum(v)) return '—'
  return `${v.toFixed(digits)}%`
}

export function fmtSignedPctVal(v: number | null | undefined, digits = 1): string {
  if (!isFinNum(v)) return '—'
  const clean = Math.abs(v) < 0.005 ? 0 : v
  return `${clean > 0 ? '+' : ''}${clean.toFixed(digits)}%`
}

export function fmtScorecardValue(
  value: number | null | undefined,
  unit: string,
  role: ScorecardMetricRole,
): string {
  if (!isFinNum(value)) {
    return role === 'suppressed' ? '已抑制' : '—'
  }
  if (unit === 'x' || unit === '×') return `${value.toFixed(2)}×`
  if (unit === '%') return `${value.toFixed(1)}%`
  return value.toFixed(2)
}

// ---------------------------------------------------------------------------
// Financial Chinese Enum Translations (Zero Raw Internal ASCII Codes in UI)
// ---------------------------------------------------------------------------

export const BUBBLE_VERDICT_META: Readonly<
  Record<ValuationBubbleVerdict, { label: string; tone: ObsidianBadgeTone }>
> = {
  normal: { label: '估值常态', tone: 'pos' },
  elevated: { label: '预期偏高', tone: 'warn' },
  frothy: { label: '估值偏热', tone: 'warn' },
  extreme_bubble: { label: '预期极度透支', tone: 'neg' },
  insufficient_data: { label: '数据不足', tone: 'neutral' },
}

export function resolveBubbleVerdictBadge(
  verdict: ValuationBubbleVerdict,
  activeFlags?: readonly string[] | null,
  self5yPercentile?: number | null,
): { label: string; tone: ObsidianBadgeTone } {
  if (verdict === 'insufficient_data' || verdict === 'normal') {
    return BUBBLE_VERDICT_META[verdict] ?? BUBBLE_VERDICT_META.insufficient_data
  }
  const flags = new Set(activeFlags ?? [])
  const hasMultFroth = flags.has('MULTIPLE_LED_FROTH')
  const hasStretched = flags.has('STRETCHED')
  const hasBaseExtreme = flags.has('BASE_RATE_EXTREME')
  const hasDilution = flags.has('DILUTION_DRAG')
  const isLow5y = isFinNum(self5yPercentile) && self5yPercentile < 50

  if (verdict === 'extreme_bubble') {
    if ((hasMultFroth || hasStretched) && hasBaseExtreme) {
      return { label: '估值与预期双透支', tone: 'neg' }
    }
    return BUBBLE_VERDICT_META.extreme_bubble
  }

  if (verdict === 'frothy') {
    if (hasMultFroth || hasStretched) {
      return { label: '拔估值过热', tone: 'warn' }
    }
    if (hasBaseExtreme) {
      return { label: isLow5y ? '低位高预期' : '高隐含增长', tone: 'warn' }
    }
    if (hasDilution) {
      return { label: '股权摊薄偏高', tone: 'warn' }
    }
    return BUBBLE_VERDICT_META.frothy
  }

  if (hasBaseExtreme && !hasStretched && !hasMultFroth) {
    if (hasDilution) {
      return { label: isLow5y ? '低位高预期与摊薄' : '高隐含增长与摊薄', tone: 'warn' }
    }
    return { label: isLow5y ? '低位高预期' : '高隐含增长', tone: 'warn' }
  }
  if (hasMultFroth) {
    return { label: '拔估值过热', tone: 'warn' }
  }
  if (hasStretched) {
    return { label: '5年分位偏高', tone: 'warn' }
  }
  if (hasDilution) {
    return { label: '股权摊薄偏高', tone: 'warn' }
  }
  return BUBBLE_VERDICT_META.elevated
}

export function formatTsrOffsettingTakeaway(
  fundamentalChangePct: number | null | undefined,
  multipleChangePct: number | null | undefined,
  totalReturnPct?: number | null,
): string | null {
  if (!isFinNum(fundamentalChangePct) || !isFinNum(multipleChangePct)) return null
  const fundTxt = fmtSignedPctVal(fundamentalChangePct, 1)
  const multTxt = fmtSignedPctVal(multipleChangePct, 1)
  if (isFinNum(totalReturnPct) && Math.abs(totalReturnPct) < 0.05) {
    if (Math.abs(fundamentalChangePct) < 0.05 && Math.abs(multipleChangePct) < 0.05) {
      return '基本面与估值倍数变动均接近 0%（区间接近平盘）'
    }
    return `基本面 ${fundTxt} 与估值倍数变动 ${multTxt} 相抵接近平盘`
  }
  if (Math.abs(fundamentalChangePct) < 0.05 || Math.abs(multipleChangePct) < 0.05) {
    return `基本面 ${fundTxt} · 估值倍数变动 ${multTxt}（单边变动接近 0%，不拆分同向占比）`
  }
  if (fundamentalChangePct > 0 && multipleChangePct < 0) {
    return `基本面 ${fundTxt} 被估值倍数变动 ${multTxt} 抵消`
  }
  if (multipleChangePct > 0 && fundamentalChangePct < 0) {
    return `估值倍数变动 ${multTxt} 抵消了基本面 ${fundTxt} 回落`
  }
  return `基本面 ${fundTxt} 与估值倍数变动 ${multTxt} 反向抵消（不拆分同向占比）`
}

export const BUBBLE_FLAG_LABELS_ZH: Readonly<Record<string, string>> = {
  STRETCHED: '5年分位拉伸',
  MULTIPLE_LED_FROTH: '拔估值驱动过热',
  BASE_RATE_EXTREME: '隐含增速透支',
  DILUTION_DRAG: '股权激励稀释拖累',
}

export function humanizeBubbleFlag(code: string): string {
  return BUBBLE_FLAG_LABELS_ZH[code] ?? '预期风险提示'
}

export function cleanBubbleHeadlineZh(raw: string | null | undefined): string {
  if (!raw) return ''
  return raw
    .replace(/（Elevated）/gi, '')
    .replace(/（Frothy）/gi, '')
    .replace(/（Extreme Bubble）/gi, '')
    .trim()
}

export const ARCHETYPE_LABELS_ZH: Readonly<Record<ValuationArchetypeKey, string>> = {
  FINANCIAL: '金融机构（银行/保险/资管）',
  REIT_UTILITY: '地产信托与高分红公用事业',
  CYCLICAL_CAPEX: '强周期与资本密集制造',
  HYPER_GROWTH_UNPROFITABLE: '高成长未盈利 / 微利期',
  INFLECTION_COMPOUNDER: '盈利拐点复利成长',
  MATURE_COMPOUNDER: '成熟现金流复利白马',
  INSUFFICIENT_DATA: '财报数据不足（暂停分型）',
}

export const ARCHETYPE_TONE: Readonly<Record<ValuationArchetypeKey, ObsidianBadgeTone>> = {
  FINANCIAL: 'info',
  REIT_UTILITY: 'info',
  CYCLICAL_CAPEX: 'warn',
  HYPER_GROWTH_UNPROFITABLE: 'violet',
  INFLECTION_COMPOUNDER: 'violet',
  MATURE_COMPOUNDER: 'pos',
  INSUFFICIENT_DATA: 'neutral',
}

export const CAPEX_PROFILE_LABELS_ZH: Readonly<Record<string, string>> = {
  fabless: '轻晶圆厂设计',
  balanced: '均衡资本开支',
  foundry_idm: '重资本晶圆与制造',
}

export const MODEL_FAMILY_LABELS_ZH: Readonly<
  Record<DcfHarnessResultModel['model_family'], string>
> = {
  excess_return_10y: '10年期股权超额收益模型',
  payout_ocf_2stage: '两阶段经营现金流/派息折现模型',
  normalized_fcff_10y: '中周期正常化利润率 10年自由现金流模型',
  fade_fcff_10y: '10年期营收与利润率收敛自由现金流模型',
  unavailable: '缺少关键财务输入（暂停估值模型）',
}

export const ROLE_META_ZH: Readonly<
  Record<ScorecardMetricRole, { label: string; subtitle: string; tone: ObsidianBadgeTone }>
> = {
  primary: {
    label: '核心主锚',
    subtitle: '最契合当前商业模式与盈利阶段的一阶定价锚点',
    tone: 'pos',
  },
  secondary: {
    label: '辅助参考',
    subtitle: '用于交叉验证毛利效率、历史分位与账面回报的次级指标',
    tone: 'info',
  },
  suppressed: {
    label: '当前阶段失真 / 禁用警示',
    subtitle: '在此阶段因会计口径、周期错位或分母奇点会产生严重误导，已自动降级抑制',
    tone: 'warn',
  },
}

export const WARNING_META_ZH: Readonly<
  Record<ScorecardWarningCode, { badge: string; warningText: string }>
> = {
  BREAKEVEN_SINGULARITY: {
    badge: '盈亏临界奇点',
    warningText:
      '企业刚跨过盈亏平衡线时净利润分母极小，微小的利润波动会导致静态市盈率双曲线发散失真，绝不可按静态高市盈率机械判贵或判便宜。',
  },
  PEAK_CYCLE_TRAP: {
    badge: '周期顶点低 P/E 陷阱',
    warningText:
      '强周期与重资本行业在景气顶峰利润暴增、表面市盈率反而处于历史最低区间；若按顶峰盈利给常态倍数极易在景气高点接盘。',
  },
  SBC_ILLUSION: {
    badge: '高 SBC 假盈利幻觉',
    warningText:
      '高额股权激励将真实人力成本转化为股本持续摊薄，加回股权激励的调整后指标会严重高估可归属股东的真实自由现金流。',
  },
  BANK_EV_DISTORTION: {
    badge: '银行与金融 EV 失真',
    warningText:
      '银行与金融机构的存款及计息负债属于日常经营原材料而非工商企业融资杠杆，企业价值倍数与自由现金流在此阶段无经济学意义。',
  },
  PEG_OUT_OF_REGIME: {
    badge: '超出 PEG 有效体制',
    warningText:
      'PEG 仅适用于增速处于 10%–30% 且低股权激励的成熟盈利企业；在亏损、拐点高增速、强周期或高摊薄阶段会产生严重定价偏差。',
  },
}

export function resolveMetricWarningText(
  role: ScorecardMetricRole,
  warningCode: ScorecardMetricRole extends never ? never : ScorecardWarningCode | null | undefined,
  usageNote: string,
): { badge: string; text: string } | null {
  if (warningCode && WARNING_META_ZH[warningCode]) {
    return {
      badge: WARNING_META_ZH[warningCode].badge,
      text: WARNING_META_ZH[warningCode].warningText,
    }
  }
  if (role === 'suppressed') {
    return {
      badge: '当前阶段已抑制',
      text: `该指标在当前商业分型下易受会计折旧、持续回购或资本结构扭曲（${usageNote}）。`,
    }
  }
  return null
}

export const BETA_SOURCE_LABELS_ZH: Readonly<Record<WaccAndDurationModel['beta_source'], string>> = {
  ols_blume_2y: '2年日频回归 Blume 收缩',
  ols_blume_1y: '1年日频回归 Blume 收缩',
  'default_1.0': '历史样本不足默认 1.00',
}

export const RF_SOURCE_LABELS_ZH: Readonly<Record<WaccAndDurationModel['rf_source'], string>> = {
  us10y_pit: '10年期美债实盘收益率',
  'fallback_4.25': '默认无风险利率 4.25%',
}

export const ESTIMATES_STATUS_META_ZH: Readonly<
  Record<EstimatesStatusModel['status'], { label: string; tone: ObsidianBadgeTone }>
> = {
  consensus_available: { label: '含市场预期快照', tone: 'info' },
  user_override: { label: '无状态调参假设生效', tone: 'violet' },
  missing_consensus: { label: '仅锚定法定财报事实', tone: 'neutral' },
}

export const SHARE_BASIS_STATUS_META_ZH: Readonly<
  Record<ShareBasisReportModel['status'], { label: string; tone: ObsidianBadgeTone }>
> = {
  verified: { label: '拆股与股本口径已核验', tone: 'pos' },
  unverified_after_filing: { label: '季报后存在待核验股本变动', tone: 'warn' },
  conflict: { label: '拆股股本口径冲突（已拦截）', tone: 'neg' },
  no_edgar_facts: { label: '无 SEC 法定股本记录', tone: 'neutral' },
}

export const MISSING_INPUT_LABELS_ZH: Readonly<Record<string, string>> = {
  fundamentals: '法定财报基础数据',
  revenue_ttm: '过去12个月营收',
  op_margin_ttm: '过去12个月营业利润率',
  net_debt: '净负债 / 现金及有息债务明细',
  ocf_or_dividends: '正经营现金流或现金分红记录',
  book_value_per_share: '每股净资产',
  roe_ttm: '过去12个月净资产收益率',
  book_value_or_roe: '每股净资产或净资产收益率',
  shares: '稀释总股本',
  price: '最新收盘价',
}

export const SCALE_BUCKET_LABELS_ZH: Readonly<Record<string, string>> = {
  '<$0.5B': '营收规模 < $5亿',
  '$0.5B-$2B': '营收规模 $5亿–$20亿',
  '$2B-$10B': '营收规模 $20亿–$100亿',
  '$10B-$50B': '营收规模 $100亿–$500亿',
  '>=$50B': '巨型体量 >= $500亿',
}

export const MULTIPLE_KEY_LABELS_ZH: Readonly<Record<string, string>> = {
  ps: '市销率 (P/S)',
  ev_sales: '企业价值/营收 (EV/Sales)',
  pe: '市盈率 (P/E)',
  pb: '市净率 (P/B)',
}

const EXTRA_CATALYST_LABELS_ZH: Readonly<Record<string, string>> = {
  ...CATALYST_LABELS,
  filing: '法定公告',
  sec_8k: '法定公告',
  mna: '并购重组',
  product: '产品与合作',
  management: '治理与高管',
  capital: '资本运作',
  legal: '合规与诉讼',
}

export function humanizeCatalystType(raw: string | null | undefined): string {
  if (!raw) return '个股催化'
  const key = raw.trim().toLowerCase()
  return EXTRA_CATALYST_LABELS_ZH[key] ?? '个股催化'
}

export function humanizeFactsSource(raw: string | null | undefined): string {
  if (!raw || !raw.trim()) return '暂无 SEC 财报源'
  return raw.trim()
}

export function selectDefaultHistoryTab(archetype: ValuationArchetypeKey): MultipleMetricKey {
  if (archetype === 'FINANCIAL' || archetype === 'REIT_UTILITY') return 'pb'
  if (archetype === 'MATURE_COMPOUNDER') return 'pe'
  return 'ev_sales'
}

// ---------------------------------------------------------------------------
// Forward P/E >= 40x -> 25x Exit Multiple Compression Stress (5Y & 10Y)
// ---------------------------------------------------------------------------

export type ResolvedPeCompressionStress = {
  forwardPe: number
  targetExitPe: number
  req5yFlatPct: number
  req5y10TsrPct: number
  req10yFlatPct: number
  req10y10TsrPct: number
}

export function resolveForwardPeCompression(
  backendStress: ForwardPeCompressionStressModel | null | undefined,
  scorecardFwdPe: number | null | undefined,
  currentPrice: number | null | undefined,
  effectiveFwdEps: number | null | undefined,
): ResolvedPeCompressionStress | null {
  const derivedPe =
    isFinNum(scorecardFwdPe) && scorecardFwdPe > 0
      ? scorecardFwdPe
      : isFinNum(currentPrice) && currentPrice > 0 && isFinNum(effectiveFwdEps) && effectiveFwdEps > 0
        ? currentPrice / effectiveFwdEps
        : null

  const fwdPe = isFinNum(backendStress?.forward_pe) ? backendStress.forward_pe : derivedPe
  if (!isFinNum(fwdPe) || fwdPe < 40) return null

  const exitPe =
    isFinNum(backendStress?.target_exit_pe) && backendStress.target_exit_pe > 0
      ? backendStress.target_exit_pe
      : 25
  const ratio = fwdPe / exitPe
  const req5yFlat = isFinNum(backendStress?.required_5y_eps_cagr_flat_at_25x_pct)
    ? backendStress.required_5y_eps_cagr_flat_at_25x_pct
    : (ratio ** (1 / 5) - 1) * 100
  const req5y10Tsr = isFinNum(backendStress?.required_5y_eps_cagr_10pct_tsr_at_25x_pct)
    ? backendStress.required_5y_eps_cagr_10pct_tsr_at_25x_pct
    : (1.1 * ratio ** (1 / 5) - 1) * 100
  const req10yFlat = isFinNum(backendStress?.required_10y_eps_cagr_flat_at_25x_pct)
    ? backendStress.required_10y_eps_cagr_flat_at_25x_pct
    : (ratio ** (1 / 10) - 1) * 100
  const req10y10Tsr = (1.1 * ratio ** (1 / 10) - 1) * 100

  return {
    forwardPe: Number(fwdPe.toFixed(2)),
    targetExitPe: Number(exitPe.toFixed(1)),
    req5yFlatPct: Number(req5yFlat.toFixed(1)),
    req5y10TsrPct: Number(req5y10Tsr.toFixed(1)),
    req10yFlatPct: Number(req10yFlat.toFixed(1)),
    req10y10TsrPct: Number(req10y10Tsr.toFixed(1)),
  }
}

// ---------------------------------------------------------------------------
// Stateless Pure-GET URL Search Param Parsing & Fwd P/E <-> Fwd EPS Helpers
// ---------------------------------------------------------------------------

export function formatTrimmedNumber(val: number, maxDecimals = 4): string {
  if (!Number.isFinite(val)) return ''
  return Number(val.toFixed(maxDecimals)).toString()
}

export function convertFwdPeToEps(
  priceVal: number | null | undefined,
  fwdPeRaw: string,
): number | null {
  if (!isFinNum(priceVal) || priceVal <= 0) return null
  const parsed = Number(fwdPeRaw.trim())
  if (!Number.isFinite(parsed) || parsed <= 0) return null
  return Number((priceVal / parsed).toFixed(4))
}

export function convertEpsToFwdPe(
  priceVal: number | null | undefined,
  fwdEpsVal: number | null | undefined,
): string {
  if (!isFinNum(priceVal) || priceVal <= 0 || !isFinNum(fwdEpsVal) || fwdEpsVal <= 0) return ''
  return formatTrimmedNumber(priceVal / fwdEpsVal, 1)
}

const OVERRIDE_PARAM_KEYS = [
  'fwd_eps',
  'fwd_rev',
  'rev_g_base',
  'margin_term',
  'wacc',
  'g_term',
] as const

export function parseOverridesFromSearchParams(params: URLSearchParams): ValuationHarnessOverrides {
  const out: ValuationHarnessOverrides = {}
  const asOf = params.get('as_of')?.trim()
  if (asOf) out.as_of = asOf
  for (const key of OVERRIDE_PARAM_KEYS) {
    const raw = params.get(key)
    if (raw !== null && raw.trim() !== '') {
      const num = Number(raw.trim())
      if (Number.isFinite(num)) {
        out[key] = num
      }
    }
  }
  return out
}

export function hasActiveNumericOverrides(ovr: ValuationHarnessOverrides): boolean {
  return OVERRIDE_PARAM_KEYS.some((k) => isFinNum(ovr[k]))
}

export type OverrideDraftFormState = {
  fwdPeHelper: string
  fwdEps: string
  fwdRevBillions: string
  revGBase: string
  marginTerm: string
  wacc: string
  gTerm: string
}

export function buildDraftFromOverrides(
  ovr: ValuationHarnessOverrides,
  priceVal: number | null | undefined,
): OverrideDraftFormState {
  return {
    fwdPeHelper: convertEpsToFwdPe(priceVal, ovr.fwd_eps),
    fwdEps: isFinNum(ovr.fwd_eps) ? formatTrimmedNumber(ovr.fwd_eps, 4) : '',
    fwdRevBillions: isFinNum(ovr.fwd_rev) ? formatTrimmedNumber(ovr.fwd_rev / 1e9, 4) : '',
    revGBase: isFinNum(ovr.rev_g_base) ? formatTrimmedNumber(ovr.rev_g_base, 2) : '',
    marginTerm: isFinNum(ovr.margin_term) ? formatTrimmedNumber(ovr.margin_term, 2) : '',
    wacc: isFinNum(ovr.wacc) ? formatTrimmedNumber(ovr.wacc, 2) : '',
    gTerm: isFinNum(ovr.g_term) ? formatTrimmedNumber(ovr.g_term, 2) : '',
  }
}

export function parseDraftToSearchParams(
  draft: OverrideDraftFormState,
  currentParams: URLSearchParams,
  priceVal: number | null | undefined,
): { nextParams: URLSearchParams; error: string | null } {
  const next = new URLSearchParams(currentParams)
  for (const key of OVERRIDE_PARAM_KEYS) {
    next.delete(key)
  }

  // Resolve fwd_eps directly, or via fwdPeHelper if fwdEps was left empty while fwdPeHelper was typed
  const epsTrim = draft.fwdEps.trim()
  const peTrim = draft.fwdPeHelper.trim()
  if (epsTrim !== '') {
    const val = Number(epsTrim)
    if (!Number.isFinite(val) || val <= 0) {
      return { nextParams: next, error: '远期 EPS 必须为大于 0 的有效数值' }
    }
    next.set('fwd_eps', formatTrimmedNumber(val, 4))
  } else if (peTrim !== '') {
    const peVal = Number(peTrim)
    if (!Number.isFinite(peVal) || peVal <= 0) {
      return { nextParams: next, error: '市场远期 P/E 必须为大于 0 的有效倍数' }
    }
    const converted = convertFwdPeToEps(priceVal, peTrim)
    if (converted === null) {
      return { nextParams: next, error: '当前缺少有效股价，暂无法由远期 P/E 自动换算远期 EPS' }
    }
    next.set('fwd_eps', formatTrimmedNumber(converted, 4))
  }

  if (draft.fwdRevBillions.trim() !== '') {
    const revB = Number(draft.fwdRevBillions.trim())
    if (!Number.isFinite(revB) || revB <= 0) {
      return { nextParams: next, error: '远期营收 ($B) 必须为大于 0 的有效数值' }
    }
    next.set('fwd_rev', String(Math.round(revB * 1e9)))
  }

  const pctFields: ReadonlyArray<[string, 'rev_g_base' | 'margin_term' | 'wacc' | 'g_term', string]> = [
    [draft.revGBase, 'rev_g_base', '首年增速 (%)'],
    [draft.marginTerm, 'margin_term', '稳态利润率 (%)'],
    [draft.wacc, 'wacc', '折现率 WACC (%)'],
    [draft.gTerm, 'g_term', '永续增速 (%)'],
  ]
  for (const [raw, key, label] of pctFields) {
    if (raw.trim() !== '') {
      const num = Number(raw.trim())
      if (!Number.isFinite(num)) {
        return { nextParams: next, error: `${label} 输入格式无效，请输入数字` }
      }
      next.set(key, formatTrimmedNumber(num, 4))
    }
  }

  return { nextParams: next, error: null }
}
