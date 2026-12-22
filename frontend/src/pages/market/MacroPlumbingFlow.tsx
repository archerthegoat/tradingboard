import { ChevronRight } from 'lucide-react'
import { useMemo, useState } from 'react'
import type { MacroChartsResponse, MarketScreen, PlumbingPanel as PlumbingPanelData } from '@/api/queries'
import { type ObsidianBadgeTone, StatusBadge } from '@/components/Primitives'
import { TelemetryPlate } from '@/components/TelemetryPlate'
import { cn } from '@/lib/utils'
import { COLLATERAL_STATE_META, fmtSignedBn, FUNDING_STATE_STYLE, isNum } from './marketFormat'

type NodeTone = 'calm' | 'warn' | 'stress' | 'muted'
type FlowNodeId =
  | 'walcl' | 'rrp' | 'tga' | 'wresbal'
  | 'sofr_iorb' | 'srf' | 'effr'
  | 'curve_2s10s' | 'hy_oas' | 'baa10y' | 'nfci'
  | 'spx' | 'vix' | 'dxy' | 'collateral'

type FlowNode = {
  id: FlowNodeId
  title: string
  reading: string
  causalTag: string
  subLabel?: string
  tone: NodeTone
  meaningZh: string
  fillPct?: number | null
  warnTickPct?: number | null
}

type PipelineStage = {
  id: 'reservoirs' | 'funding' | 'amplifiers' | 'absorption'
  heading: string
  subtitle: string
  nodes: FlowNode[]
}

const PERIOD_END_ZH: Record<string, string> = {
  year_end: '年末窗口',
  quarter_end: '季末窗口',
  month_end: '月末窗口',
  tax_date: '美税日窗口',
}

const PLUMBING_FLOW_EXPLAINER: readonly string[] = [
  '① 联储 4 蓄水池独立展示总资产、ON RRP、TGA 与准备金，标注因果方向（TGA ↑ = 抽水、RRP < $50B = 缓冲见底），严禁加减合成净流动性。',
  '② 隔夜融资阀门监控 SOFR−IORB、SRF 动用与有效联邦基金利率，结合期末/税日窗口识别真实银行间吃紧。',
  '③–④ 串联 2s10s、HY OAS、BAA10Y、NFCI 至 SPX、VIX、DXY 与抵押品三态；仅高亮实际承压/警戒瓶颈节点，不将单一缓冲提醒泛洪至下游全链路。',
]

function latestNum(vals: readonly (number | null | undefined)[] | undefined): number | null {
  if (!vals) return null
  for (let i = vals.length - 1; i >= 0; i -= 1) if (isNum(vals[i])) return vals[i]!
  return null
}

function toUnit(val: number, unit: string, target: 'tn' | 'bn'): number {
  const u = unit.trim().toLowerCase()
  const tn = u.includes('tn') || u.includes('trillion') || u === '$t' || u === 't'
  const bn = u.includes('bn') || u.includes('billion') || u === '$b' || u === 'b'
  const mn = u.includes('mn') || u.includes('million') || u === '$m' || u === 'm'
  if (target === 'tn') return tn ? val : bn ? val / 1000 : mn ? val / 1_000_000 : val > 100_000 ? val / 1_000_000 : val > 50 ? val / 1000 : val
  return bn ? val : tn ? val * 1000 : mn ? val / 1000 : val
}

function findMetric(metrics: readonly { key: string; label: string; value?: number | null }[] | undefined, re: RegExp): number | null {
  const hit = metrics?.find((m) => re.test(`${m.key} ${m.label}`))
  return isNum(hit?.value) ? hit.value : null
}

function buildPipelineData(
  macroData: MacroChartsResponse | null | undefined,
  marketData: MarketScreen | null | undefined,
  plumbingPanel: PlumbingPanelData | null | undefined,
) {
  const summary = plumbingPanel?.summary ?? marketData?.plumbing ?? null
  const fedBs = macroData?.fed_balance_sheet
  const fedDelta = macroData?.fed_balance_sheet_delta_13w
  const ycRegime = macroData?.yield_curve_regime ?? marketData?.fed_pivots_and_carry?.yield_curve_regime ?? null
  const volTerm = marketData?.vol_term_hysteresis ?? null
  const collateral = marketData?.collateral_state ?? null
  const timeline = marketData?.narrative_timeline?.points

  const cards = new Map<string, { value: number | null; unit: string }>()
  for (const g of marketData?.groups ?? []) {
    for (const c of g.cards) cards.set(c.key.toUpperCase(), { value: isNum(c.value) ? c.value : null, unit: c.unit ?? '' })
  }
  const bsComp = new Map<string, number>()
  for (const c of plumbingPanel?.balance_sheet_components ?? []) {
    const v = isNum(c.value) ? c.value : latestNum(c.history?.map((h) => h.value))
    if (isNum(v)) bsComp.set(c.key.toUpperCase(), v)
  }
  const pSeries = new Map<string, { value: number; unit: string }>()
  for (const s of plumbingPanel?.series ?? []) {
    const v = isNum(s.value) ? s.value : latestNum(s.history?.map((h) => h.value))
    if (isNum(v)) pSeries.set(s.key.toUpperCase(), { value: v, unit: s.unit ?? '' })
  }
  const octRaw = new Map<string, number>()
  for (const ax of marketData?.octant_telemetry?.axes ?? []) if (isNum(ax.raw_value)) octRaw.set(ax.key, ax.raw_value)

  const readTn = (vals: readonly (number | null | undefined)[] | undefined, keys: readonly string[]) => {
    const m = latestNum(vals)
    if (isNum(m)) return m
    for (const k of keys) {
      if (isNum(bsComp.get(k))) return bsComp.get(k)!
      const ps = pSeries.get(k)
      if (ps) return toUnit(ps.value, ps.unit, 'tn')
      const cd = cards.get(k)
      if (cd && isNum(cd.value)) return toUnit(cd.value, cd.unit, 'tn')
    }
    return null
  }

  const walclT = readTn(fedBs?.walcl_t, ['WALCL'])
  const wresbalT = isNum(summary?.reserves_tn) ? summary.reserves_tn : readTn(fedBs?.wresbal_t, ['WRESBAL'])
  const tgaT = readTn(fedBs?.wdtgal_t, ['WDTGAL', 'TGA'])
  const rrpFromBs = latestNum(fedBs?.rrpontsyd_t)
  const rrpFromPs = pSeries.get('RRPONTSYD')
  const rrpBn = isNum(summary?.rrp_buffer_bn)
    ? summary.rrp_buffer_bn
    : isNum(rrpFromBs)
      ? rrpFromBs * 1000
      : rrpFromPs
        ? toUnit(rrpFromPs.value, rrpFromPs.unit, 'bn')
        : null
  const sofrBp =
    (isNum(summary?.sofr_iorb_5d_median_bp) ? summary.sofr_iorb_5d_median_bp : null) ??
    latestNum(plumbingPanel?.sofr_iorb_5d_median_history?.map((p) => p.value)) ??
    octRaw.get('sofr_iorb') ??
    latestNum(timeline?.map((p) => p.sofr_iorb_bp))
  const srfPs = pSeries.get('RPONTSYD')
  const srfBn = (isNum(summary?.srf_takeup_bn) ? summary.srf_takeup_bn : null) ?? (srfPs ? toUnit(srfPs.value, srfPs.unit, 'bn') : null)
  const effrPct = cards.get('EFFR')?.value ?? cards.get('DFF')?.value ?? pSeries.get('EFFR')?.value ?? pSeries.get('DFF')?.value ?? null

  const spreadCard = cards.get('CURVE_2Y') ?? cards.get('SPREAD_2S10S')
  const spreadPct = latestNum(macroData?.yield_curve?.spread_2s10s)
  const spread2s10sBp = isNum(ycRegime?.spread_2s10s_bp)
    ? ycRegime.spread_2s10s_bp
    : isNum(spreadPct)
      ? spreadPct * 100
      : spreadCard && isNum(spreadCard.value)
        ? /bp/i.test(spreadCard.unit) ? spreadCard.value : spreadCard.value * 100
        : null

  const hyOas =
    latestNum(macroData?.credit_spreads?.hy_oas) ??
    octRaw.get('hy_oas') ??
    findMetric(marketData?.four_pillars?.credit_funding?.metrics, /HY_OAS|HY OAS/i) ??
    cards.get('HY_OAS')?.value ??
    latestNum(timeline?.map((p) => p.hy_oas)) ??
    pSeries.get('HY_OAS')?.value ??
    null
  const baa10y =
    latestNum(macroData?.credit_spreads?.baa10y) ??
    (isNum(summary?.baa10y_pct) ? summary.baa10y_pct : null) ??
    pSeries.get('BAA10Y')?.value ??
    (isNum(macroData?.baa10y_percentiles?.latest) ? macroData.baa10y_percentiles.latest : null)
  const nfci = cards.get('NFCI')?.value ?? (isNum(summary?.anfci) ? summary.anfci : null) ?? pSeries.get('ANFCI')?.value ?? pSeries.get('NFCI')?.value ?? null
  const spxLatest = latestNum(macroData?.spx_regime?.spx_close) ?? latestNum(macroData?.fed_balance_sheet?.spx_close) ?? cards.get('SPX')?.value ?? latestNum(timeline?.map((p) => p.spx_close))
  const vixLatest = cards.get('VIX')?.value ?? octRaw.get('vix_level') ?? findMetric(marketData?.four_pillars?.vol_tail?.metrics, /^VIX\b/i) ?? latestNum(timeline?.map((p) => p.vix))
  const vixRatio = (isNum(volTerm?.ratio) ? volTerm.ratio : null) ?? octRaw.get('vix_term') ?? cards.get('VIX_RATIO')?.value ?? latestNum(timeline?.map((p) => p.vix_ratio))
  const dxyLatest = cards.get('DXY')?.value ?? findMetric(marketData?.four_pillars?.rates_carry?.metrics, /\bDXY\b/i) ?? null

  const isPeriodEnd = Boolean(summary?.is_period_end_window)
  const periodLabel = isPeriodEnd ? (PERIOD_END_ZH[summary?.period_end_reason ?? ''] ?? '期末/税日窗口') : '常态交易窗口'
  const rrpLow = isNum(rrpBn) && rrpBn < 50
  const resFalling = (isNum(plumbingPanel?.reserves_13w_change_tn) && plumbingPanel.reserves_13w_change_tn < 0) || (isNum(fedDelta?.latest_wresbal_delta_13w_b) && fedDelta.latest_wresbal_delta_13w_b < 0)
  const spxLevel = marketData?.summary?.conclusion?.level

  const stages: PipelineStage[] = [
    {
      id: 'reservoirs',
      heading: '① 联储 4 蓄水池',
      subtitle: '独立存量 · 严禁合成净流动性',
      nodes: [
        {
          id: 'walcl', title: 'WALCL 总资产', reading: isNum(walclT) ? `$${walclT.toFixed(2)}T` : '—',
          causalTag: 'WALCL ↑ = 扩表放水',
          subLabel: isNum(fedDelta?.latest_walcl_delta_13w_b) ? `Δ13W ${fmtSignedBn(fedDelta.latest_walcl_delta_13w_b, 0)}` : undefined,
          tone: isNum(walclT) ? 'calm' : 'muted', fillPct: isNum(walclT) ? Math.min(100, Math.max(8, (walclT / 9) * 100)) : null,
          meaningZh: '美联储资产负债表总规模（周三存量，周五因果对齐），与准备金/TGA/ON RRP 严格分项观测。',
        },
        {
          id: 'rrp', title: 'ON RRP 逆回购', reading: isNum(rrpBn) ? `$${rrpBn.toFixed(1)}B` : '—',
          causalTag: rrpLow ? 'RRP < $50B = 缓冲见底' : 'RRP ↓ = 释放缓冲',
          subLabel: rrpLow ? '低于 $50B 预警线' : '$50B 预警刻度',
          tone: !isNum(rrpBn) ? 'muted' : rrpLow ? 'warn' : 'calm', fillPct: isNum(rrpBn) ? Math.min(100, Math.max(3, (rrpBn / 250) * 100)) : null, warnTickPct: 20,
          meaningZh: '隔夜逆回购蓄水池（标示 $50B 预警线）：跌破 $50B 说明额外缓冲见底，但不直接等同下游融资承压，需交叉观察 SOFR−IORB 与准备金。',
        },
        {
          id: 'tga', title: '财政部 TGA', reading: isNum(tgaT) ? `$${tgaT.toFixed(2)}T` : '—',
          causalTag: 'TGA ↑ = 抽水',
          subLabel: isNum(fedDelta?.latest_wdtgal_delta_13w_b) ? `Δ13W ${fmtSignedBn(fedDelta.latest_wdtgal_delta_13w_b, 0)}` : undefined,
          tone: !isNum(tgaT) ? 'muted' : tgaT >= 0.9 ? 'warn' : 'calm', fillPct: isNum(tgaT) ? Math.min(100, Math.max(8, (tgaT / 1.2) * 100)) : null,
          meaningZh: '美国财政部一般账户余额；发债回笼或税期抽水时 TGA 上升，可能阶段性吸收银行体系准备金。',
        },
        {
          id: 'wresbal', title: '准备金 WRESBAL', reading: isNum(wresbalT) ? `$${wresbalT.toFixed(2)}T` : '—',
          causalTag: '准备金 ↓ = 缓冲收窄',
          subLabel: isNum(fedDelta?.latest_wresbal_delta_13w_b) ? `Δ13W ${fmtSignedBn(fedDelta.latest_wresbal_delta_13w_b, 0)}` : isNum(plumbingPanel?.reserves_13w_change_tn) ? `13W ${plumbingPanel.reserves_13w_change_tn >= 0 ? '+' : ''}${plumbingPanel.reserves_13w_change_tn.toFixed(2)}T` : undefined,
          tone: !isNum(wresbalT) ? 'muted' : rrpLow && resFalling ? 'warn' : 'calm', fillPct: isNum(wresbalT) ? Math.min(100, Math.max(8, (wresbalT / 4.2) * 100)) : null,
          meaningZh: '商业银行核心现金准备金缓冲；当 ON RRP 跌破 $50B 且准备金 13 周下行时，流动性转入边际收紧。',
        },
      ],
    },
    {
      id: 'funding',
      heading: '② 隔夜融资阀门',
      subtitle: periodLabel,
      nodes: [
        {
          id: 'sofr_iorb', title: 'SOFR − IORB (5d)', reading: isNum(sofrBp) ? `${sofrBp > 0 ? '+' : ''}${sofrBp.toFixed(1)} bp` : '—',
          causalTag: '> +5bp = 银行间吃紧', subLabel: summary ? FUNDING_STATE_STYLE[summary.funding_state].label : undefined,
          tone: !isNum(sofrBp) ? 'muted' : sofrBp > 5 ? 'stress' : sofrBp > 0 ? 'warn' : 'calm',
          meaningZh: '担保隔夜融资利率相对准备金利率的 5 日中位利差：≤0bp 充裕，0–5bp 边际收紧，>5bp 为银行间融资承压。',
        },
        {
          id: 'srf', title: 'SRF 常备回购', reading: isNum(srfBn) ? `$${srfBn.toFixed(3)}B` : '—',
          causalTag: '非期末动用 = 回购承压', subLabel: isNum(plumbingPanel?.srf_takeup_days_252) ? `近 252 日动用 ${plumbingPanel.srf_takeup_days_252} 天` : undefined,
          tone: !isNum(srfBn) ? 'muted' : !isPeriodEnd && srfBn > 0.5 ? 'stress' : srfBn > 0 ? 'warn' : 'calm',
          meaningZh: '常备回购便利动用规模；非期末窗口出现 >$0.5B 动用说明一级交易商常规回购市场承压。',
        },
        {
          id: 'effr', title: '有效联邦基金', reading: isNum(effrPct) ? `${effrPct.toFixed(2)}%` : '—',
          causalTag: isPeriodEnd ? `${periodLabel} · 过滤毛刺` : '政策利率锚 · 窗口正常',
          subLabel: summary?.admin_rate_source ? `管理利率 ${summary.admin_rate_source}` : periodLabel,
          tone: isPeriodEnd ? 'warn' : isNum(effrPct) ? 'calm' : 'muted',
          meaningZh: '有效联邦基金利率与期末/税日窗口滤网配合观察，区分真实货币市场收紧与月末/季末窗口修饰毛刺。',
        },
      ],
    },
    {
      id: 'amplifiers',
      heading: '③ 曲线与信用放大器',
      subtitle: '久期斜率与信用利差',
      nodes: [
        {
          id: 'curve_2s10s', title: '2s10s 利差',
          reading: ycRegime?.label_zh ?? (isNum(spread2s10sBp) ? `${spread2s10sBp > 0 ? '+' : ''}${spread2s10sBp.toFixed(0)} bp` : '—'),
          causalTag: '< 0bp = 曲线倒挂', subLabel: isNum(spread2s10sBp) ? `${spread2s10sBp > 0 ? '+' : ''}${spread2s10sBp.toFixed(0)} bp` : undefined,
          tone: ycRegime?.tone === 'neg' || (isNum(spread2s10sBp) && spread2s10sBp < 0) ? 'stress' : ycRegime?.tone === 'warn' ? 'warn' : isNum(spread2s10sBp) ? 'calm' : 'muted',
          meaningZh: ycRegime?.explainer_zh ?? '区分牛陡（降息预期）、熊陡（长端通胀/期限溢价抬升）与倒挂，识别利率端真实驱动。',
        },
        {
          id: 'hy_oas', title: 'HY OAS 高收益利差', reading: isNum(hyOas) ? `${hyOas.toFixed(2)}%` : '—',
          causalTag: '≥ 5.0% = 信用收缩高压', subLabel: !isNum(hyOas) ? undefined : hyOas >= 5 ? '高压区' : hyOas >= 3.5 ? '警戒区' : '平稳区',
          tone: !isNum(hyOas) ? 'muted' : hyOas >= 5 ? 'stress' : hyOas >= 3.5 ? 'warn' : 'calm',
          meaningZh: '美国高收益企业债期权调整利差：3.5% 为警戒线，5.0% 为高压信用收缩线，直接放大权益估值回撤。',
        },
        {
          id: 'baa10y', title: 'BAA10Y 投资级', reading: isNum(baa10y) ? `${baa10y.toFixed(2)}%` : '—',
          causalTag: '40Y 跨周期信用锚', subLabel: isNum(macroData?.baa10y_percentiles?.p50) ? `40Y P50 ${macroData.baa10y_percentiles.p50.toFixed(2)}%` : undefined,
          tone: !isNum(baa10y) ? 'muted' : baa10y >= 3 ? 'stress' : baa10y >= 2.3 ? 'warn' : 'calm',
          meaningZh: '穆迪 Baa 投资级企业债相对 10 年美债利差，覆盖 1986 年以来跨年代周期对照。',
        },
        {
          id: 'nfci', title: 'NFCI 金融条件', reading: isNum(nfci) ? `${nfci > 0 ? '+' : ''}${nfci.toFixed(2)}` : '—',
          causalTag: '> 0 = 金融条件收紧', subLabel: !isNum(nfci) ? undefined : nfci > 0 ? '偏紧' : '宽松',
          tone: !isNum(nfci) ? 'muted' : nfci >= 0.5 ? 'stress' : nfci > 0 ? 'warn' : 'calm',
          meaningZh: '芝加哥联储金融条件指数：0 轴为历史均值，高于 0 代表整体信用与杠杆条件偏紧。',
        },
      ],
    },
    {
      id: 'absorption',
      heading: '④ 风险资产承载',
      subtitle: '终端定价与对冲体检',
      nodes: [
        {
          id: 'spx', title: 'SPX 标普500', reading: isNum(spxLatest) ? spxLatest.toLocaleString('en-US', { maximumFractionDigits: 1 }) : '—',
          causalTag: '流动性终端定价', subLabel: marketData?.summary?.conclusion?.name,
          tone: spxLevel === 'high' ? 'stress' : spxLevel === 'alert' ? 'warn' : isNum(spxLatest) ? 'calm' : 'muted',
          meaningZh: '大盘指数对流动性、信用利差与利率变化的综合定价结果。',
        },
        {
          id: 'vix', title: 'VIX 隐含波动', reading: isNum(vixLatest) ? vixLatest.toFixed(2) : '—',
          causalTag: '倒挂 (>1.0×) = 近端恐慌', subLabel: isNum(vixRatio) ? `期限比 ${vixRatio.toFixed(3)}×` : undefined,
          tone: volTerm?.term_state === 'backwardation' || (isNum(vixLatest) && vixLatest >= 28) ? 'stress' : volTerm?.term_state === 'flat' || (isNum(vixLatest) && vixLatest >= 20) ? 'warn' : isNum(vixLatest) ? 'calm' : 'muted',
          meaningZh: volTerm?.summary_zh ?? 'VIX 水平与 VIX/VIX3M 期限比共同刻画期权市场尾部溢价。',
        },
        {
          id: 'dxy', title: 'DXY 美元指数', reading: isNum(dxyLatest) ? dxyLatest.toFixed(2) : '—',
          causalTag: 'DXY ↑ = 全球美元抽紧', tone: !isNum(dxyLatest) ? 'muted' : dxyLatest >= 108 ? 'warn' : 'calm',
          meaningZh: '美元指数急升往往伴随全球离岸美元融资收紧与跨资产现金化压力。',
        },
        {
          id: 'collateral', title: '抵押品状态', reading: collateral ? COLLATERAL_STATE_META[collateral.state_code].shortBadge : '—',
          causalTag: '股债金对冲有效性',
          tone: collateral?.state_code === 'state_2_centripetal' ? 'stress' : collateral?.state_code === 'state_3_macro_washout' ? 'warn' : collateral?.state_code === 'state_1_normal_hedge' ? 'calm' : 'muted',
          meaningZh: collateral?.summary_zh ?? '区分常规对冲有效、跨资产同步抛售（美元现金化）与宏观出清三态。',
        },
      ],
    },
  ]

  const verdictHeadline = [
    `管道状态：${summary ? FUNDING_STATE_STYLE[summary.funding_state].label : '隔夜融资待同步'}`,
    rrpLow && isNum(rrpBn) ? `ON RRP $${rrpBn.toFixed(1)}B 缓冲见底` : null,
    ycRegime?.label_zh ? `曲线呈「${ycRegime.label_zh}」` : null,
    collateral ? COLLATERAL_STATE_META[collateral.state_code].badge : null,
  ].filter(Boolean).join(' · ')

  return {
    stages,
    verdictHeadline,
    summaryMetrics: { walcl_t: walclT, wresbal_t: wresbalT, tga_t: tgaT, rrp_bn: rrpBn, sofr_iorb_5d_bp: sofrBp, hy_oas: hyOas, vix_ratio: vixRatio },
  }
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
  const [selectedNodeId, setSelectedNodeId] = useState<FlowNodeId | null>(null)
  const { stages, verdictHeadline, summaryMetrics } = useMemo(
    () => buildPipelineData(macroData, marketData, plumbingPanel),
    [macroData, marketData, plumbingPanel],
  )
  const allNodes = stages.flatMap((s) => s.nodes)
  const selectedNode = selectedNodeId ? (allNodes.find((n) => n.id === selectedNodeId) ?? null) : null
  const stressedCount = allNodes.filter((n) => n.tone === 'stress').length
  const warnCount = allNodes.filter((n) => n.tone === 'warn').length
  const verdictTone: ObsidianBadgeTone = stressedCount > 0 ? 'neg' : warnCount > 0 ? 'warn' : 'pos'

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
      chartFocus={{ chartId: 'macro-plumbing-flow', title: '宏观流动性管道与传导拓扑', summaryMetrics }}
      actions={
        <div className="flex flex-wrap items-center gap-2">
          <StatusBadge tone="neutral">4 蓄水池独立观测</StatusBadge>
          {stressedCount > 0 && <StatusBadge tone="neg">{stressedCount} 节点高压</StatusBadge>}
          {stressedCount === 0 && warnCount > 0 && <StatusBadge tone="warn">{warnCount} 节点警戒</StatusBadge>}
        </div>
      }
    >
      <div data-testid="macro-plumbing-flow" className="flex flex-col gap-3">
        <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-4 xl:gap-5">
          {stages.map((stage, stageIdx) => (
            <section
              key={stage.id}
              aria-label={stage.heading}
              data-stage-id={stage.id}
              className="tb-plate-hairline relative flex flex-col gap-2 p-3 text-xs tabular-nums"
            >
              <header className="flex items-baseline justify-between gap-2 border-b border-white/[0.06] pb-1.5">
                <h3 className="font-semibold text-primary">{stage.heading}</h3>
                <span className="truncate text-muted">{stage.subtitle}</span>
              </header>
              <div className="flex flex-col gap-2">
                {stage.nodes.map((node) => {
                  const isSelected = selectedNodeId === node.id
                  const isBottleneck = node.tone === 'stress' || node.tone === 'warn'
                  const toneText = node.tone === 'stress' ? 'text-neg' : node.tone === 'warn' ? 'text-warn' : 'text-muted'
                  return (
                    <button
                      key={node.id}
                      type="button"
                      data-node-id={node.id}
                      data-stress={node.tone}
                      data-highlighted={isSelected || isBottleneck ? 'true' : 'false'}
                      aria-pressed={isSelected}
                      onClick={() => setSelectedNodeId((prev) => (prev === node.id ? null : node.id))}
                      className={cn(
                        'flex w-full flex-col gap-1 rounded-lg border px-2.5 py-2 text-left transition-colors focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-info/60',
                        isSelected
                          ? 'border-info/55 bg-info/[0.07]'
                          : node.tone === 'stress'
                            ? 'border-neg/55 bg-neg/[0.08]'
                            : node.tone === 'warn'
                              ? 'border-warn/45 bg-warn/[0.07]'
                              : 'border-white/[0.07] bg-white/[0.02] hover:border-white/[0.14]',
                      )}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="truncate font-medium text-secondary">{node.title}</span>
                        <span
                          aria-hidden="true"
                          className={cn(
                            'h-2 w-2 shrink-0 rounded-full',
                            node.tone === 'stress' ? 'bg-neg tb-pulse-redline' : node.tone === 'warn' ? 'bg-warn' : node.tone === 'calm' ? 'bg-pos/80' : 'bg-slate-500',
                          )}
                        />
                      </div>
                      <div className="flex items-baseline justify-between gap-2">
                        <span className="font-mono text-table font-semibold text-primary">{node.reading}</span>
                        {node.subLabel && <span className={cn('truncate font-mono text-xs', toneText)}>{node.subLabel}</span>}
                      </div>
                      {node.fillPct !== undefined && (
                        <div className="relative h-1.5 w-full overflow-visible rounded-full bg-canvas">
                          {isNum(node.fillPct) && (
                            <div
                              className={cn('h-full rounded-full', node.tone === 'stress' ? 'bg-neg/80' : node.tone === 'warn' ? 'bg-warn/85' : 'bg-info/60')}
                              style={{ width: `${node.fillPct.toFixed(1)}%` }}
                            />
                          )}
                          {isNum(node.warnTickPct) && (
                            <span
                              data-testid="rrp-50b-warning-tick"
                              aria-hidden="true"
                              className="absolute -top-0.5 h-2.5 w-0.5 rounded-full bg-warn"
                              style={{ left: `${node.warnTickPct.toFixed(1)}%` }}
                            />
                          )}
                        </div>
                      )}
                      <span className={cn('truncate text-xs', toneText)}>{node.causalTag}</span>
                    </button>
                  )
                })}
              </div>
              {stageIdx < stages.length - 1 && (
                <span
                  aria-hidden="true"
                  className="pointer-events-none absolute top-1/2 -right-4 z-10 hidden h-6 w-6 -translate-y-1/2 items-center justify-center rounded-full border border-white/[0.10] bg-surface text-muted xl:flex"
                >
                  <ChevronRight className="h-3.5 w-3.5" />
                </span>
              )}
            </section>
          ))}
        </div>
        <div
          role="status"
          aria-live="polite"
          data-testid="plumbing-flow-readout"
          className="tb-plate-hairline flex flex-wrap items-center justify-between gap-2 px-3.5 py-2 text-xs tabular-nums"
        >
          {selectedNode ? (
            <>
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-semibold text-primary">{selectedNode.title}</span>
                <span className="font-mono font-semibold text-info">{selectedNode.reading}</span>
                <span className="text-secondary">— {selectedNode.meaningZh}</span>
              </div>
              <span className="font-mono text-muted">{selectedNode.causalTag}</span>
            </>
          ) : (
            <>
              <span className="text-secondary">点击任意节点查看因果传导说明与原始读数（仅高亮真实承压/警戒瓶颈，绝不误报级联）。</span>
              <span className="font-mono text-muted">ON RRP 标示 $50B 缓冲预警刻度 · 严禁加减合成净流动性</span>
            </>
          )}
        </div>
      </div>
    </TelemetryPlate>
  )
}
