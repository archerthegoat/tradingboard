import { useId, useMemo, useState } from 'react'
import type { MacroChartsResponse, MarketScreen, PlumbingPanel as PlumbingPanelData } from '@/api/queries'
import { WarRoomSvgDefs } from '@/components/charts/warRoomSvg'
import { type ObsidianBadgeTone, StatusBadge } from '@/components/Primitives'
import { TelemetryPlate } from '@/components/TelemetryPlate'
import {
  COLLATERAL_STATE_META,
  fmtSignedBn,
  FUNDING_STATE_STYLE,
  isNum,
  VOL_TERM_STATE_META,
} from './marketFormat'

type NodeTone = 'calm' | 'warn' | 'stress' | 'muted'

type FlowNodeId =
  | 'walcl'
  | 'wresbal'
  | 'tga'
  | 'rrp'
  | 'sofr_iorb'
  | 'srf'
  | 'period_end'
  | 'curve_2s10s'
  | 'hy_oas'
  | 'vix_term'
  | 'spx'
  | 'breadth_ma50'
  | 'collateral'

type FlowNode = {
  id: FlowNodeId
  col: 0 | 1 | 2 | 3
  x: number
  y: number
  w: number
  h: number
  title: string
  reading: string
  subLabel: string
  tone: NodeTone
  meaningZh: string
  fillPct?: number | null
  warnTickPct?: number | null
}

type FlowEdge = {
  from: FlowNodeId
  to: FlowNodeId
}

const FLOW_EDGES: readonly FlowEdge[] = [
  { from: 'walcl', to: 'sofr_iorb' },
  { from: 'wresbal', to: 'sofr_iorb' },
  { from: 'wresbal', to: 'srf' },
  { from: 'tga', to: 'sofr_iorb' },
  { from: 'tga', to: 'period_end' },
  { from: 'rrp', to: 'sofr_iorb' },
  { from: 'rrp', to: 'srf' },
  { from: 'sofr_iorb', to: 'curve_2s10s' },
  { from: 'sofr_iorb', to: 'hy_oas' },
  { from: 'srf', to: 'hy_oas' },
  { from: 'srf', to: 'vix_term' },
  { from: 'period_end', to: 'hy_oas' },
  { from: 'curve_2s10s', to: 'spx' },
  { from: 'curve_2s10s', to: 'collateral' },
  { from: 'hy_oas', to: 'spx' },
  { from: 'hy_oas', to: 'breadth_ma50' },
  { from: 'hy_oas', to: 'collateral' },
  { from: 'vix_term', to: 'spx' },
  { from: 'vix_term', to: 'breadth_ma50' },
  { from: 'vix_term', to: 'collateral' },
]

const PERIOD_END_ZH: Record<string, string> = {
  year_end: '年末窗口',
  quarter_end: '季末窗口',
  month_end: '月末窗口',
  tax_date: '美税日窗口',
}

const PLUMBING_FLOW_EXPLAINER: readonly string[] = [
  '第一列展示美联储 H.4.1 四项独立蓄水池液位（总资产、准备金、TGA、ON RRP），严格独立观测，绝不做加减合成净流动性；ON RRP 附带 $50B 缓冲预警刻度。',
  '第二列监控隔夜货币市场阀门：SOFR−IORB 5 日中位与 SRF 动用共同衡量银行间美元松紧，并由期末/税日窗口滤网区分季节性毛刺。',
  '第三至第四列串联利率曲线形态、高收益债信用利差与 VIX 期限结构，最终映射至 SPX、50MA 市场广度与抵押品三态机；悬停任意节点即可高亮下游传导链路。',
]

function latestFinite(vals: readonly (number | null | undefined)[] | undefined): number | null {
  if (!vals) return null
  for (let i = vals.length - 1; i >= 0; i -= 1) {
    if (isNum(vals[i])) return vals[i]!
  }
  return null
}

function toTrillions(val: number, unit: string): number {
  const u = unit.trim().toLowerCase()
  if (u.includes('tn') || u.includes('trillion') || u === '$t' || u === 't') return val
  if (u.includes('bn') || u.includes('billion') || u === '$b' || u === 'b') return val / 1000
  if (u.includes('mn') || u.includes('million') || u === '$m' || u === 'm') return val / 1_000_000
  if (val > 100_000) return val / 1_000_000
  if (val > 50) return val / 1000
  return val
}

function toBillions(val: number, unit: string): number {
  const u = unit.trim().toLowerCase()
  if (u.includes('bn') || u.includes('billion') || u === '$b' || u === 'b') return val
  if (u.includes('tn') || u.includes('trillion') || u === '$t' || u === 't') return val * 1000
  if (u.includes('mn') || u.includes('million') || u === '$m' || u === 'm') return val / 1000
  return val
}

function findPillarMetric(
  metrics: readonly { key: string; label: string; value?: number | null }[] | undefined,
  re: RegExp,
): number | null {
  if (!metrics) return null
  const hit = metrics.find((m) => re.test(`${m.key} ${m.label}`))
  return isNum(hit?.value) ? hit.value : null
}

function toneVisual(tone: NodeTone): { border: string; stroke: string; fill: string; text: string; bar: string } {
  if (tone === 'stress') {
    return {
      border: 'rgba(251, 113, 133, 0.72)',
      stroke: '#FB7185',
      fill: 'rgba(251, 113, 133, 0.11)',
      text: '#FB7185',
      bar: '#FB7185',
    }
  }
  if (tone === 'warn') {
    return {
      border: 'rgba(251, 191, 36, 0.65)',
      stroke: '#FBBF24',
      fill: 'rgba(251, 191, 36, 0.10)',
      text: '#FBBF24',
      bar: '#FBBF24',
    }
  }
  if (tone === 'calm') {
    return {
      border: 'rgba(56, 189, 248, 0.34)',
      stroke: '#38BDF8',
      fill: 'rgba(10, 13, 22, 0.92)',
      text: '#34D399',
      bar: '#38BDF8',
    }
  }
  return {
    border: 'rgba(148, 163, 184, 0.22)',
    stroke: '#64748B',
    fill: 'rgba(10, 13, 22, 0.78)',
    text: '#8492AA',
    bar: '#64748B',
  }
}

function collectDownstream(startId: FlowNodeId): { nodes: Set<FlowNodeId>; edges: Set<string> } {
  const nodes = new Set<FlowNodeId>([startId])
  const edges = new Set<string>()
  const queue: FlowNodeId[] = [startId]
  while (queue.length > 0) {
    const cur = queue.shift()!
    for (const edge of FLOW_EDGES) {
      if (edge.from === cur) {
        edges.add(`${edge.from}->${edge.to}`)
        if (!nodes.has(edge.to)) {
          nodes.add(edge.to)
          queue.push(edge.to)
        }
      }
    }
  }
  return { nodes, edges }
}

function bezierPath(from: FlowNode, to: FlowNode): string {
  const x1 = from.x + from.w
  const y1 = from.y + from.h / 2
  const x2 = to.x
  const y2 = to.y + to.h / 2
  const dx = Math.max(32, (x2 - x1) * 0.5)
  return `M ${x1.toFixed(1)} ${y1.toFixed(1)} C ${(x1 + dx).toFixed(1)} ${y1.toFixed(1)}, ${(x2 - dx).toFixed(1)} ${y2.toFixed(1)}, ${x2.toFixed(1)} ${y2.toFixed(1)}`
}

export function MacroPlumbingFlow({
  macroData,
  marketData,
  plumbingPanel,
}: {
  macroData?: MacroChartsResponse | null
  marketData?: MarketScreen | null
  plumbingPanel?: PlumbingPanelData | null
}) {
  const uid = useId().replace(/:/g, '')
  const [hoveredNodeId, setHoveredNodeId] = useState<FlowNodeId | null>(null)
  const [pinnedNodeId, setPinnedNodeId] = useState<FlowNodeId | null>(null)
  const activeNodeId = hoveredNodeId ?? pinnedNodeId

  const summary = plumbingPanel?.summary ?? marketData?.plumbing ?? null
  const fedBs = macroData?.fed_balance_sheet
  const fedDelta = macroData?.fed_balance_sheet_delta_13w
  const ycRegime = macroData?.yield_curve_regime ?? marketData?.fed_pivots_and_carry?.yield_curve_regime ?? null
  const volTerm = marketData?.vol_term_hysteresis ?? null
  const collateral = marketData?.collateral_state ?? null

  const cardByKey = useMemo(() => {
    const map = new Map<string, { value: number | null; unit: string }>()
    for (const g of marketData?.groups ?? []) {
      for (const c of g.cards) {
        map.set(c.key.toUpperCase(), { value: isNum(c.value) ? c.value : null, unit: c.unit ?? '' })
      }
    }
    return map
  }, [marketData?.groups])

  const bsCompByKey = useMemo(() => {
    const map = new Map<string, number>()
    for (const comp of plumbingPanel?.balance_sheet_components ?? []) {
      const val = isNum(comp.value) ? comp.value : latestFinite(comp.history?.map((h) => h.value))
      if (isNum(val)) map.set(comp.key.toUpperCase(), val)
    }
    return map
  }, [plumbingPanel?.balance_sheet_components])

  const plumbingSeriesByKey = useMemo(() => {
    const map = new Map<string, { value: number; unit: string }>()
    for (const s of plumbingPanel?.series ?? []) {
      const val = isNum(s.value) ? s.value : latestFinite(s.history?.map((h) => h.value))
      if (isNum(val)) map.set(s.key.toUpperCase(), { value: val, unit: s.unit ?? '' })
    }
    return map
  }, [plumbingPanel?.series])

  const octantRawByKey = useMemo(() => {
    const map = new Map<string, number>()
    for (const ax of marketData?.octant_telemetry?.axes ?? []) {
      if (isNum(ax.raw_value)) map.set(ax.key, ax.raw_value)
    }
    return map
  }, [marketData?.octant_telemetry?.axes])

  const timelinePoints = marketData?.narrative_timeline?.points

  const walclT = (() => {
    const fromMacro = latestFinite(fedBs?.walcl_t)
    if (isNum(fromMacro)) return fromMacro
    const fromBs = bsCompByKey.get('WALCL')
    if (isNum(fromBs)) return fromBs
    const fromSeries = plumbingSeriesByKey.get('WALCL')
    if (fromSeries) return toTrillions(fromSeries.value, fromSeries.unit)
    const fromCard = cardByKey.get('WALCL')
    if (fromCard && isNum(fromCard.value)) return toTrillions(fromCard.value, fromCard.unit)
    return null
  })()

  const wresbalT = (() => {
    if (isNum(summary?.reserves_tn)) return summary.reserves_tn
    const fromMacro = latestFinite(fedBs?.wresbal_t)
    if (isNum(fromMacro)) return fromMacro
    const fromBs = bsCompByKey.get('WRESBAL')
    if (isNum(fromBs)) return fromBs
    const fromSeries = plumbingSeriesByKey.get('WRESBAL')
    if (fromSeries) return toTrillions(fromSeries.value, fromSeries.unit)
    return null
  })()

  const tgaT = (() => {
    const fromMacro = latestFinite(fedBs?.wdtgal_t)
    if (isNum(fromMacro)) return fromMacro
    const fromBs = bsCompByKey.get('WDTGAL') ?? bsCompByKey.get('TGA')
    if (isNum(fromBs)) return fromBs
    const fromSeries = plumbingSeriesByKey.get('WDTGAL') ?? plumbingSeriesByKey.get('TGA')
    if (fromSeries) return toTrillions(fromSeries.value, fromSeries.unit)
    const fromCard = cardByKey.get('WDTGAL') ?? cardByKey.get('TGA')
    if (fromCard && isNum(fromCard.value)) return toTrillions(fromCard.value, fromCard.unit)
    return null
  })()

  const rrpBn = (() => {
    if (isNum(summary?.rrp_buffer_bn)) return summary.rrp_buffer_bn
    const t = latestFinite(fedBs?.rrpontsyd_t)
    if (isNum(t)) return t * 1000
    const fromSeries = plumbingSeriesByKey.get('RRPONTSYD')
    if (fromSeries) return toBillions(fromSeries.value, fromSeries.unit)
    return null
  })()

  const sofrBp = (() => {
    if (isNum(summary?.sofr_iorb_5d_median_bp)) return summary.sofr_iorb_5d_median_bp
    const fromHist = latestFinite(plumbingPanel?.sofr_iorb_5d_median_history?.map((p) => p.value))
    if (isNum(fromHist)) return fromHist
    const fromOct = octantRawByKey.get('sofr_iorb')
    if (isNum(fromOct)) return fromOct
    return latestFinite(timelinePoints?.map((p) => p.sofr_iorb_bp))
  })()

  const srfBn = (() => {
    if (isNum(summary?.srf_takeup_bn)) return summary.srf_takeup_bn
    const fromSeries = plumbingSeriesByKey.get('RPONTSYD')
    if (fromSeries) return toBillions(fromSeries.value, fromSeries.unit)
    return null
  })()

  const isPeriodEnd = Boolean(summary?.is_period_end_window)
  const periodEndLabel = isPeriodEnd
    ? (PERIOD_END_ZH[summary?.period_end_reason ?? ''] ?? '期末/税日窗口')
    : '常态交易窗口'

  const spread2s10sBp = (() => {
    if (isNum(ycRegime?.spread_2s10s_bp)) return ycRegime.spread_2s10s_bp
    const pct = latestFinite(macroData?.yield_curve?.spread_2s10s)
    if (isNum(pct)) return pct * 100
    const fromCard = cardByKey.get('CURVE_2Y') ?? cardByKey.get('SPREAD_2S10S')
    if (fromCard && isNum(fromCard.value)) {
      return /bp/i.test(fromCard.unit) ? fromCard.value : fromCard.value * 100
    }
    return null
  })()

  const hyOas = (() => {
    const fromMacro = latestFinite(macroData?.credit_spreads?.hy_oas)
    if (isNum(fromMacro)) return fromMacro
    const fromOct = octantRawByKey.get('hy_oas')
    if (isNum(fromOct)) return fromOct
    const fromPillar = findPillarMetric(marketData?.four_pillars?.credit_funding?.metrics, /HY_OAS|HY OAS/i)
    if (isNum(fromPillar)) return fromPillar
    const fromCard = cardByKey.get('HY_OAS')
    if (fromCard && isNum(fromCard.value)) return fromCard.value
    const fromTl = latestFinite(timelinePoints?.map((p) => p.hy_oas))
    if (isNum(fromTl)) return fromTl
    const fromSeries = plumbingSeriesByKey.get('HY_OAS')
    return fromSeries ? fromSeries.value : null
  })()

  const vixRatio = (() => {
    if (isNum(volTerm?.ratio)) return volTerm.ratio
    const fromOct = octantRawByKey.get('vix_term')
    if (isNum(fromOct)) return fromOct
    const fromPillar = findPillarMetric(marketData?.four_pillars?.vol_tail?.metrics, /VIX_RATIO|期限/i)
    if (isNum(fromPillar)) return fromPillar
    const fromCard = cardByKey.get('VIX_RATIO')
    if (fromCard && isNum(fromCard.value)) return fromCard.value
    return latestFinite(timelinePoints?.map((p) => p.vix_ratio))
  })()

  const spxLatest = (() => {
    const fromMacro = latestFinite(macroData?.spx_regime?.spx_close)
    if (isNum(fromMacro)) return fromMacro
    const fromFed = latestFinite(macroData?.fed_balance_sheet?.spx_close)
    if (isNum(fromFed)) return fromFed
    const fromCard = cardByKey.get('SPX')
    if (fromCard && isNum(fromCard.value)) return fromCard.value
    return latestFinite(timelinePoints?.map((p) => p.spx_close))
  })()

  const breadthMa50 = useMemo(() => {
    const fromOct = octantRawByKey.get('breadth_ma50')
    if (isNum(fromOct)) return fromOct
    const fromPillar = findPillarMetric(marketData?.four_pillars?.trend_breadth?.metrics, /MA50|50MA|50DMA/i)
    if (isNum(fromPillar)) return fromPillar
    const fromTl = latestFinite(timelinePoints?.map((p) => p.breadth_ma50_pct))
    if (isNum(fromTl)) return fromTl
    for (const [key, card] of cardByKey.entries()) {
      if (/MA50|50MA|50DMA|ABOVE_50/i.test(key) && isNum(card.value)) return card.value
    }
    return null
  }, [cardByKey, marketData?.four_pillars?.trend_breadth?.metrics, octantRawByKey, timelinePoints])

  const nodes = useMemo<FlowNode[]>(() => {
    const rrpLow = isNum(rrpBn) && rrpBn < 50
    const resFalling13w =
      (isNum(plumbingPanel?.reserves_13w_change_tn) && plumbingPanel.reserves_13w_change_tn < 0) ||
      (isNum(fedDelta?.latest_wresbal_delta_13w_b) && fedDelta.latest_wresbal_delta_13w_b < 0)

    const sofrTone: NodeTone = !isNum(sofrBp) ? 'muted' : sofrBp > 5 ? 'stress' : sofrBp > 0 ? 'warn' : 'calm'
    const srfTone: NodeTone = !isNum(srfBn)
      ? 'muted'
      : !isPeriodEnd && srfBn > 0.5
        ? 'stress'
        : srfBn > 0
          ? 'warn'
          : 'calm'
    const curveTone: NodeTone =
      ycRegime?.tone === 'neg' || (isNum(spread2s10sBp) && spread2s10sBp < 0)
        ? 'stress'
        : ycRegime?.tone === 'warn'
          ? 'warn'
          : isNum(spread2s10sBp)
            ? 'calm'
            : 'muted'
    const hyTone: NodeTone = !isNum(hyOas) ? 'muted' : hyOas >= 5 ? 'stress' : hyOas >= 3.5 ? 'warn' : 'calm'
    const vixTermTone: NodeTone =
      volTerm?.term_state === 'backwardation' || volTerm?.throttle_active
        ? 'stress'
        : volTerm?.term_state === 'flat'
          ? 'warn'
          : isNum(vixRatio)
            ? 'calm'
            : 'muted'
    const spxLevel = marketData?.summary?.conclusion?.level
    const spxTone: NodeTone =
      spxLevel === 'high' ? 'stress' : spxLevel === 'alert' ? 'warn' : isNum(spxLatest) ? 'calm' : 'muted'
    const breadthTone: NodeTone = !isNum(breadthMa50)
      ? 'muted'
      : breadthMa50 < 25
        ? 'stress'
        : breadthMa50 < 40
          ? 'warn'
          : 'calm'
    const collateralTone: NodeTone =
      collateral?.state_code === 'state_2_centripetal'
        ? 'stress'
        : collateral?.state_code === 'state_3_macro_washout'
          ? 'warn'
          : collateral?.state_code === 'state_1_normal_hedge'
            ? 'calm'
            : 'muted'

    const col1W = 218
    const col2W = 212
    const col3W = 212
    const col4W = 218

    return [
      // Column 1: 4 Independent Fed Reservoirs
      {
        id: 'walcl',
        col: 0,
        x: 16,
        y: 38,
        w: col1W,
        h: 68,
        title: 'WALCL 联储总资产',
        reading: isNum(walclT) ? `$${walclT.toFixed(2)}T` : '—',
        subLabel: isNum(fedDelta?.latest_walcl_delta_13w_b) ? `Δ13W ${fmtSignedBn(fedDelta.latest_walcl_delta_13w_b, 0)}` : 'H.4.1 独立存量',
        tone: isNum(walclT) ? 'calm' : 'muted',
        fillPct: isNum(walclT) ? Math.min(100, Math.max(8, (walclT / 9.0) * 100)) : null,
        meaningZh: '美联储资产负债表总规模（周三存量，周五因果对齐），与准备金/TGA/ON RRP 严格分项观测。',
      },
      {
        id: 'wresbal',
        col: 0,
        x: 16,
        y: 118,
        w: col1W,
        h: 68,
        title: 'WRESBAL 银行准备金',
        reading: isNum(wresbalT) ? `$${wresbalT.toFixed(2)}T` : '—',
        subLabel: isNum(fedDelta?.latest_wresbal_delta_13w_b)
          ? `Δ13W ${fmtSignedBn(fedDelta.latest_wresbal_delta_13w_b, 0)}`
          : isNum(plumbingPanel?.reserves_13w_change_tn)
            ? `13W ${plumbingPanel.reserves_13w_change_tn >= 0 ? '+' : ''}${plumbingPanel.reserves_13w_change_tn.toFixed(2)}T`
            : '商业银行储备',
        tone: !isNum(wresbalT) ? 'muted' : rrpLow && resFalling13w ? 'warn' : 'calm',
        fillPct: isNum(wresbalT) ? Math.min(100, Math.max(8, (wresbalT / 4.2) * 100)) : null,
        meaningZh: '商业银行体系核心现金准备金缓冲；当 ON RRP 跌破 $50B 且准备金 13 周下行时，流动性转入边际收紧。',
      },
      {
        id: 'tga',
        col: 0,
        x: 16,
        y: 198,
        w: col1W,
        h: 68,
        title: 'WDTGAL 财政部 TGA',
        reading: isNum(tgaT) ? `$${tgaT.toFixed(2)}T` : '—',
        subLabel: isNum(fedDelta?.latest_wdtgal_delta_13w_b) ? `Δ13W ${fmtSignedBn(fedDelta.latest_wdtgal_delta_13w_b, 0)}` : '财政现金账户',
        tone: isNum(tgaT) ? (tgaT >= 0.9 ? 'warn' : 'calm') : 'muted',
        fillPct: isNum(tgaT) ? Math.min(100, Math.max(8, (tgaT / 1.2) * 100)) : null,
        meaningZh: '美国财政部一般账户余额；发债回笼或税期抽水时 TGA 上升，可能阶段性吸收银行体系准备金。',
      },
      {
        id: 'rrp',
        col: 0,
        x: 16,
        y: 278,
        w: col1W,
        h: 68,
        title: 'ON RRP 逆回购缓冲',
        reading: isNum(rrpBn) ? `$${rrpBn.toFixed(1)}B` : '—',
        subLabel: rrpLow ? '低于 $50B 预警线' : '$50B 预警刻度',
        tone: !isNum(rrpBn) ? 'muted' : rrpLow ? 'warn' : 'calm',
        fillPct: isNum(rrpBn) ? Math.min(100, Math.max(3, (rrpBn / 250) * 100)) : null,
        warnTickPct: (50 / 250) * 100, // Explicit $50B warning tick at 20% of 0-$250B bar
        meaningZh: '隔夜逆回购蓄水池（刻度标示 $50B 预警线）：跌破 $50B 后财政发债与 QT 将更直接冲击银行准备金与隔夜融资。',
      },

      // Column 2: Overnight Funding Valves
      {
        id: 'sofr_iorb',
        col: 1,
        x: 312,
        y: 48,
        w: col2W,
        h: 84,
        title: 'SOFR − IORB (5d)',
        reading: isNum(sofrBp) ? `${sofrBp > 0 ? '+' : ''}${sofrBp.toFixed(1)} bp` : '—',
        subLabel: summary ? FUNDING_STATE_STYLE[summary.funding_state].label : '隔夜融资利差',
        tone: sofrTone,
        meaningZh: '担保隔夜融资利率相对准备金利率的 5 日中位利差：≤0bp 充裕，0–5bp 边际收紧，>5bp 为银行间融资承压。',
      },
      {
        id: 'srf',
        col: 1,
        x: 312,
        y: 152,
        w: col2W,
        h: 84,
        title: 'SRF 常备回购动用',
        reading: isNum(srfBn) ? `$${srfBn.toFixed(3)}B` : '—',
        subLabel: isNum(plumbingPanel?.srf_takeup_days_252) ? `近 252 日动用 ${plumbingPanel.srf_takeup_days_252} 天` : 'RPONTSYD',
        tone: srfTone,
        meaningZh: '常备回购便利动用规模；非期末窗口出现 >$0.5B 动用说明一级交易商常规回购市场承压。',
      },
      {
        id: 'period_end',
        col: 1,
        x: 312,
        y: 256,
        w: col2W,
        h: 84,
        title: '期末 / 税日滤网',
        reading: isPeriodEnd ? '窗口激活' : '常态窗口',
        subLabel: periodEndLabel,
        tone: isPeriodEnd ? 'warn' : 'calm',
        meaningZh: '月末/季末/年末及美税日银行资产负债表窗口修饰易引发单日回购毛刺，滤网自动排除伪信号。',
      },

      // Column 3: Rates Curve & Credit Amplifiers
      {
        id: 'curve_2s10s',
        col: 2,
        x: 600,
        y: 48,
        w: col3W,
        h: 84,
        title: '2s10s 期限曲线',
        reading: ycRegime?.label_zh ?? (isNum(spread2s10sBp) ? (spread2s10sBp < 0 ? '倒挂' : '正向') : '—'),
        subLabel: isNum(spread2s10sBp) ? `利差 ${spread2s10sBp > 0 ? '+' : ''}${spread2s10sBp.toFixed(0)} bp` : '美债斜率形态',
        tone: curveTone,
        meaningZh: ycRegime?.explainer_zh ?? '区分牛陡（降息预期）、熊陡（长端通胀/期限溢价抬升）与倒挂，识别利率端真实驱动。',
      },
      {
        id: 'hy_oas',
        col: 2,
        x: 600,
        y: 152,
        w: col3W,
        h: 84,
        title: 'HY_OAS 信用利差',
        reading: isNum(hyOas) ? `${hyOas.toFixed(2)}%` : '—',
        subLabel: !isNum(hyOas) ? '高收益企业债' : hyOas >= 5 ? '≥5.0% 高压' : hyOas >= 3.5 ? '3.5–5.0% 警戒' : '<3.5% 平稳',
        tone: hyTone,
        meaningZh: '美国高收益企业债期权调整利差：3.5% 为警戒线，5.0% 为高压信用收缩线，直接放大权益估值回撤。',
      },
      {
        id: 'vix_term',
        col: 2,
        x: 600,
        y: 256,
        w: col3W,
        h: 84,
        title: 'VIX 期限结构',
        reading: isNum(vixRatio) ? `${vixRatio.toFixed(3)}×` : '—',
        subLabel: volTerm
          ? `${VOL_TERM_STATE_META[volTerm.term_state].zh} · 解锁 ${volTerm.streak_label}`
          : 'VIX ÷ VIX3M',
        tone: vixTermTone,
        meaningZh: volTerm?.summary_zh ?? 'VIX/VIX3M 衡量近端恐慌溢价；倒挂 (>1.00) 触发节流，需连续 2 日回落至 <0.95 升水才解锁。',
      },

      // Column 4: Risk Asset Absorption
      {
        id: 'spx',
        col: 3,
        x: 888,
        y: 48,
        w: col4W,
        h: 84,
        title: 'SPX 风险承载',
        reading: isNum(spxLatest) ? spxLatest.toLocaleString('en-US', { maximumFractionDigits: 1 }) : '—',
        subLabel: marketData?.summary?.conclusion?.name ?? '标普 500 指数',
        tone: spxTone,
        meaningZh: '大盘指数对流动性、信用利差与利率变化的综合定价结果。',
      },
      {
        id: 'breadth_ma50',
        col: 3,
        x: 888,
        y: 152,
        w: col4W,
        h: 84,
        title: '50MA 市场广度',
        reading: isNum(breadthMa50) ? `${breadthMa50.toFixed(1)}%` : '—',
        subLabel: !isNum(breadthMa50) ? 'SP500 成分股' : breadthMa50 < 25 ? '低位出清区' : breadthMa50 < 40 ? '内部转弱' : '参与度平稳',
        tone: breadthTone,
        meaningZh: '标普 500 站上 50 日均线成分股占比：区分指数由少数权重硬拉还是广谱资金参与。',
      },
      {
        id: 'collateral',
        col: 3,
        x: 888,
        y: 256,
        w: col4W,
        h: 84,
        title: '抵押品三态机',
        reading: collateral ? COLLATERAL_STATE_META[collateral.state_code].shortBadge : '—',
        subLabel: collateral?.state_code === 'state_2_centripetal' ? '股债金同步承压' : collateral ? '跨资产相关性体检' : '抵押品遥测',
        tone: collateralTone,
        meaningZh: collateral?.summary_zh ?? '区分 State 1 常规避险、State 2 四杀向心清算与 State 3 宏观出清，识别传统分散对冲是否失灵。',
      },
    ]
  }, [
    breadthMa50,
    collateral,
    fedDelta,
    hyOas,
    isPeriodEnd,
    marketData,
    periodEndLabel,
    plumbingPanel,
    rrpBn,
    sofrBp,
    spread2s10sBp,
    spxLatest,
    srfBn,
    summary,
    tgaT,
    vixRatio,
    volTerm,
    walclT,
    wresbalT,
    ycRegime,
  ])

  const nodeById = useMemo(() => new Map<FlowNodeId, FlowNode>(nodes.map((n) => [n.id, n])), [nodes])

  const highlighted = useMemo(() => {
    if (activeNodeId) return collectDownstream(activeNodeId)
    // When idle, subtly illuminate downstream edges originating from stressed/warn nodes.
    const stressNodes = new Set<FlowNodeId>()
    const stressEdges = new Set<string>()
    for (const n of nodes) {
      if (n.tone === 'stress' || n.tone === 'warn') {
        const sub = collectDownstream(n.id)
        for (const id of sub.nodes) stressNodes.add(id)
        for (const ek of sub.edges) stressEdges.add(ek)
      }
    }
    return { nodes: stressNodes, edges: stressEdges }
  }, [activeNodeId, nodes])

  const stressedCount = nodes.filter((n) => n.tone === 'stress').length
  const warnCount = nodes.filter((n) => n.tone === 'warn').length
  const activeNode = activeNodeId ? (nodeById.get(activeNodeId) ?? null) : null

  const verdictTone: ObsidianBadgeTone = stressedCount > 0 ? 'neg' : warnCount > 0 ? 'warn' : 'pos'
  const verdictHeadline = useMemo(() => {
    const fLabel = summary ? FUNDING_STATE_STYLE[summary.funding_state].label : '隔夜融资待同步'
    const rrpWarn = isNum(rrpBn) && rrpBn < 50 ? `ON RRP $${rrpBn.toFixed(1)}B 已低于 $50B 预警线` : null
    const curveNote = ycRegime?.label_zh ? `曲线呈「${ycRegime.label_zh}」` : null
    const colNote = collateral ? COLLATERAL_STATE_META[collateral.state_code].badge : null
    const parts = [`管道状态：${fLabel}`, rrpWarn, curveNote, colNote].filter(Boolean)
    return parts.join(' · ')
  }, [collateral, rrpBn, summary, ycRegime?.label_zh])

  return (
    <TelemetryPlate
      title="宏观流动性管道与传导拓扑"
      ariaLabel="宏观流动性管道与传导拓扑"
      subtitle="4 级实测因果传导 · 四项蓄水池独立观测（严禁合成净流动性）"
      verdictHeadline={verdictHeadline}
      verdictTone={verdictTone}
      stressed={stressedCount > 0}
      explainerTitle="宏观流动性传导拓扑 · 怎么看"
      explainerSteps={PLUMBING_FLOW_EXPLAINER}
      chartFocus={{
        chartId: 'macro-plumbing-flow',
        title: '宏观流动性管道与传导拓扑',
        summaryMetrics: {
          walcl_t: walclT,
          wresbal_t: wresbalT,
          tga_t: tgaT,
          rrp_bn: rrpBn,
          sofr_iorb_5d_bp: sofrBp,
          hy_oas: hyOas,
          vix_ratio: vixRatio,
        },
      }}
      actions={
        <div className="flex flex-wrap items-center gap-2">
          <StatusBadge tone="neutral">4 蓄水池独立观测</StatusBadge>
          {stressedCount > 0 && <StatusBadge tone="neg">{stressedCount} 节点高压</StatusBadge>}
          {stressedCount === 0 && warnCount > 0 && <StatusBadge tone="warn">{warnCount} 节点警戒</StatusBadge>}
        </div>
      }
    >
      <div data-testid="macro-plumbing-flow" className="flex flex-col gap-3">
        <div className="overflow-x-auto rounded-lg border border-border bg-canvas/85 p-2">
          <svg
            role="img"
            aria-label="宏观流动性四级传导拓扑图"
            viewBox="0 0 1120 364"
            className="block h-auto w-full min-w-[840px] select-none"
          >
            <WarRoomSvgDefs prefix={uid} />
            <style>{`
              @keyframes tb-plumbing-flow-${uid} {
                from { stroke-dashoffset: 0; }
                to { stroke-dashoffset: -48; }
              }
              .tb-plumbing-pulse-${uid} {
                animation: tb-plumbing-flow-${uid} 2.2s linear infinite;
              }
              @media (prefers-reduced-motion: reduce) {
                .tb-plumbing-pulse-${uid} {
                  animation: none;
                }
              }
            `}</style>

            {/* 4 Stage Column Headers (>=12px) */}
            {(
              [
                [16, '① 联储 4 独立蓄水池液位'],
                [312, '② 隔夜融资阀门'],
                [600, '③ 利率曲线与信用放大器'],
                [888, '④ 风险资产承载'],
              ] as const
            ).map(([x, label]) => (
              <text
                key={label}
                x={x + 2}
                y={22}
                fontSize={12}
                fontWeight="600"
                fill="#9CA9BE"
              >
                {label}
              </text>
            ))}

            {/* Cubic Bezier Pipes + 60fps CSS stroke-dashoffset flow pulses */}
            {FLOW_EDGES.map((edge) => {
              const fromNode = nodeById.get(edge.from)
              const toNode = nodeById.get(edge.to)
              if (!fromNode || !toNode) return null
              const edgeKey = `${edge.from}->${edge.to}`
              const d = bezierPath(fromNode, toNode)
              const isDownstream = highlighted.edges.has(edgeKey)
              const isDimmed = activeNodeId != null && !isDownstream
              const edgeTone: NodeTone =
                fromNode.tone === 'stress' || toNode.tone === 'stress'
                  ? 'stress'
                  : fromNode.tone === 'warn' || toNode.tone === 'warn'
                    ? 'warn'
                    : 'calm'
              const pulseColor =
                edgeTone === 'stress' ? '#FB7185' : edgeTone === 'warn' ? '#FBBF24' : '#38BDF8'

              return (
                <g key={edgeKey} data-edge={edgeKey} data-highlighted={isDownstream ? 'true' : 'false'}>
                  <path
                    d={d}
                    fill="none"
                    stroke={isDownstream ? pulseColor : 'rgba(148, 163, 184, 0.16)'}
                    strokeOpacity={isDimmed ? 0.12 : isDownstream ? 0.42 : 0.7}
                    strokeWidth={isDownstream ? 2.2 : 1.3}
                  />
                  <path
                    d={d}
                    fill="none"
                    stroke={pulseColor}
                    strokeOpacity={isDimmed ? 0.08 : isDownstream ? 0.92 : 0.34}
                    strokeWidth={isDownstream ? 2.2 : 1.4}
                    strokeDasharray="6 18"
                    strokeLinecap="round"
                    className={`tb-plumbing-pulse-${uid}`}
                  />
                </g>
              )
            })}

            {/* Causal Stage Nodes */}
            {nodes.map((node) => {
              const vis = toneVisual(node.tone)
              const isActive = activeNodeId === node.id
              const isRelated = activeNodeId == null || highlighted.nodes.has(node.id)
              const showGlow = node.tone === 'stress' || isActive

              return (
                <g
                  key={node.id}
                  role="button"
                  tabIndex={0}
                  data-node-id={node.id}
                  data-stress={node.tone}
                  aria-label={`${node.title} ${node.reading}`}
                  opacity={isRelated ? 1 : 0.42}
                  onMouseEnter={() => setHoveredNodeId(node.id)}
                  onMouseLeave={() => setHoveredNodeId(null)}
                  onFocus={() => setHoveredNodeId(node.id)}
                  onBlur={() => setHoveredNodeId(null)}
                  onClick={() => setPinnedNodeId((prev) => (prev === node.id ? null : node.id))}
                  className="cursor-pointer outline-none"
                >
                  <rect
                    x={node.x}
                    y={node.y}
                    width={node.w}
                    height={node.h}
                    rx={8}
                    fill={vis.fill}
                    stroke={isActive ? '#38BDF8' : vis.border}
                    strokeWidth={isActive || node.tone === 'stress' ? 1.6 : 1}
                    filter={
                      showGlow
                        ? node.tone === 'stress'
                          ? `url(#${uid}-glow-rose)`
                          : node.tone === 'warn'
                            ? `url(#${uid}-glow-amber)`
                            : `url(#${uid}-glow-cyan)`
                        : undefined
                    }
                  />

                  {/* Status dot */}
                  <circle
                    cx={node.x + node.w - 14}
                    cy={node.y + 16}
                    r={3.5}
                    fill={vis.stroke}
                    className={node.tone === 'stress' ? 'tb-pulse-redline' : undefined}
                  />

                  {/* Title (12px) */}
                  <text x={node.x + 12} y={node.y + 20} fontSize={12} fontWeight="500" fill="#9CA9BE">
                    {node.title}
                  </text>

                  {/* Primary Reading (15px mono) */}
                  <text
                    x={node.x + 12}
                    y={node.y + (node.col === 0 ? 41 : 47)}
                    fontSize={15}
                    fontWeight="700"
                    fill="#EEF2FF"
                    fontFamily="var(--font-mono)"
                  >
                    {node.reading}
                  </text>

                  {/* Reservoir liquid-level bar on Column 1 (with $50B warning tick on ON RRP) */}
                  {node.col === 0 ? (
                    <g aria-hidden="true">
                      <rect
                        x={node.x + 12}
                        y={node.y + 50}
                        width={node.w - 24}
                        height={6}
                        rx={3}
                        fill="#121726"
                      />
                      {isNum(node.fillPct) && (
                        <rect
                          x={node.x + 12}
                          y={node.y + 50}
                          width={((node.w - 24) * node.fillPct) / 100}
                          height={6}
                          rx={3}
                          fill={vis.bar}
                          fillOpacity={0.85}
                        />
                      )}
                      {isNum(node.warnTickPct) && (
                        <line
                          data-testid="rrp-50b-warning-tick"
                          x1={node.x + 12 + ((node.w - 24) * node.warnTickPct) / 100}
                          y1={node.y + 47}
                          x2={node.x + 12 + ((node.w - 24) * node.warnTickPct) / 100}
                          y2={node.y + 59}
                          stroke="#FBBF24"
                          strokeWidth="2"
                        />
                      )}
                      <text
                        x={node.x + node.w - 12}
                        y={node.y + 41}
                        textAnchor="end"
                        fontSize={12}
                        fontFamily="var(--font-mono)"
                        fill={node.tone === 'warn' ? '#FBBF24' : '#8492AA'}
                      >
                        {node.subLabel}
                      </text>
                    </g>
                  ) : (
                    <text
                      x={node.x + 12}
                      y={node.y + 70}
                      fontSize={12}
                      fill={node.tone === 'stress' ? '#FB7185' : node.tone === 'warn' ? '#FBBF24' : '#8492AA'}
                    >
                      {node.subLabel}
                    </text>
                  )}
                </g>
              )
            })}
          </svg>
        </div>

        {/* Interactive Hover Detail Strip */}
        <div
          role="status"
          aria-live="polite"
          data-testid="plumbing-flow-readout"
          className="tb-plate-hairline flex flex-wrap items-center justify-between gap-2 px-3.5 py-2 text-xs tabular-nums"
        >
          {activeNode ? (
            <>
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-semibold text-primary">{activeNode.title}</span>
                <span className="font-mono font-semibold text-info">{activeNode.reading}</span>
                <span className="text-secondary">— {activeNode.meaningZh}</span>
              </div>
              <span className="font-mono text-muted">下游关联节点 {Math.max(0, highlighted.nodes.size - 1)} 项</span>
            </>
          ) : (
            <>
              <span className="text-secondary">
                悬停或点击任意拓扑节点，查看原始读数、白话因果含义与下游传导链路（压力节点自动高亮）。
              </span>
              <span className="font-mono text-muted">ON RRP 标示 $50B 缓冲预警刻度 · 严禁加减合成净流动性</span>
            </>
          )}
        </div>
      </div>
    </TelemetryPlate>
  )
}
