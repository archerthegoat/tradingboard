import { useQuery } from '@tanstack/react-query'
import { ArrowRight, ChevronDown, ChevronRight, ShieldAlert, TrendingUp } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router'
import {
  type P1EpisodeModel,
  type P1TailOverlayModel,
  type P2AnnotationModel,
  type P2IndexCtaItemModel,
  type P2IndexCtaModel,
  type P3SectorItemModel,
  type P3SectorRotationModel,
  type ProductionAlertLogItemModel,
  productionSignalsQuery,
  type StrategyRecordModel,
  strategiesQuery,
} from '@/api/queries'
import { DraggableContextBlock, ModuleCard } from '@/components/ModuleCard'
import { PageSkeleton, Segmented, type SegmentedOption, StatusBadge, type StatusBadgeTone } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { cn } from '@/lib/utils'
import { normalizeP3OverlayStatus, P3_STATUS_META } from '@/pages/sectors/sectorDisplay'
import { resolveStrategyVerdict } from './quantHelpers'
import {
  type P2AnchorSchedulePoint,
  type P2FlipPoint,
  type P2PricePoint,
  P2TrendChart,
} from './P2TrendChart'

const DEFAULT_ALERT_BUDGET = 3.0

const RUNG_SLOTS = [
  { rung: 0, label: '减', frac: '0' },
  { rung: 1, label: '观望', frac: '1/3' },
  { rung: 2, label: '持', frac: '2/3' },
  { rung: 3, label: '加', frac: '1' },
] as const

const INDEX_LABEL_ZH: Record<string, string> = {
  SPX: '标普 500',
  QQQ: '纳指 100',
}

const SPDR_LABEL_ZH: Record<string, string> = {
  XLK: '科技',
  XLF: '金融',
  XLV: '医疗',
  XLI: '工业',
  XLY: '可选消费',
  XLP: '必选消费',
  XLE: '能源',
  XLU: '公用事业',
  XLB: '材料',
  XLRE: '房地产',
  XLC: '通信服务',
  IEF: '7–10Y 美债',
  SHY: '1–3Y 美债',
}

const ALERT_SOURCE_META: Record<string, { label: string; tone: StatusBadgeTone }> = {
  p1_macro: { label: 'P1 尾部', tone: 'neg' },
  p2_cta: { label: 'P2 择时', tone: 'info' },
  p3_sector: { label: 'P3 轮动', tone: 'pos' },
  event_washout: { label: '事件注释', tone: 'warn' },
}

function isNum(v: unknown): v is number {
  return typeof v === 'number' && Number.isFinite(v)
}

function fmtPct(v: number | null | undefined, digits = 1, signed = false): string {
  if (!isNum(v)) return '—'
  const sign = signed && v > 0 ? '+' : ''
  return `${sign}${v.toFixed(digits)}%`
}

function fmtRatioPct(v: number | null | undefined, digits = 0): string {
  if (!isNum(v)) return '—'
  return `${(v * 100).toFixed(digits)}%`
}

function fmtPrice(v: number | null | undefined): string {
  if (!isNum(v)) return '—'
  return v.toLocaleString('en-US', {
    minimumFractionDigits: v >= 1000 ? 0 : 2,
    maximumFractionDigits: v >= 1000 ? 0 : 2,
  })
}

function fmtHaircut(v: number | null | undefined): string {
  if (!isNum(v)) return '数据不足'
  if (v <= 0) return '0×'
  if (Math.abs(v - 0.5) < 0.05) return '0.5×'
  return `${v.toFixed(1)}×`
}

function haircutTone(v: number | null | undefined): StatusBadgeTone {
  if (!isNum(v)) return 'neutral'
  if (v <= 0) return 'neg'
  if (v < 0.95) return 'warn'
  return 'pos'
}

function p1StateTone(state: string | null | undefined): StatusBadgeTone {
  if (state === 'red') return 'neg'
  if (state === 'caution') return 'warn'
  if (state === 'normal') return 'pos'
  return 'neutral'
}

function deriveRungSlot(item: P2IndexCtaItemModel): number | null {
  if (isNum(item.votes_on)) return Math.max(0, Math.min(3, Math.round(item.votes_on)))
  if (isNum(item.rung)) {
    if (item.rung > 1.01) return Math.max(0, Math.min(3, Math.round(item.rung)))
    return Math.max(0, Math.min(3, Math.round(item.rung * 3)))
  }
  return null
}

function severityTone(severity: string | null | undefined): StatusBadgeTone {
  if (severity === 'red') return 'neg'
  if (severity === 'caution') return 'warn'
  if (severity === 'info') return 'info'
  return 'neutral'
}

function readEvidenceMeta(
  pillar: unknown,
  fallback: { label: string; tone: StatusBadgeTone },
): { label: string; tone: StatusBadgeTone } {
  if (pillar && typeof pillar === 'object') {
    const rec = pillar as { evidence_label_zh?: unknown; evidence_status?: unknown }
    const rawLabel = typeof rec.evidence_label_zh === 'string' ? rec.evidence_label_zh.trim() : ''
    const rawStatus = typeof rec.evidence_status === 'string' ? rec.evidence_status.trim() : ''
    if (rawLabel) {
      const tone: StatusBadgeTone =
        rawStatus === 'verified' || rawStatus === 'promoted'
          ? 'pos'
          : rawStatus === 'unvalidated_dev_negative_shadow' ||
              rawStatus === 'shadow_negative' ||
              rawStatus === 'unverified_shadow' ||
              rawStatus === 'failed'
            ? 'warn'
            : fallback.tone
      return { label: rawLabel, tone }
    }
  }
  return fallback
}

type PostureCode = 'full' | 'reduced' | 'neutral' | 'defensive' | 'off' | 'unknown'

type ProductionPostureModel = {
  code: PostureCode
  label_zh: string
  summary_zh: string
  evidence_status: string
  affects_personal_holdings?: false
}

type ProductionChangeItemModel = {
  source: 'p1_macro' | 'p2_cta' | 'p3_sector' | string
  kind: string
  title_zh: string
  detail_zh: string
  delta_pp?: number | null
  symbol?: string | null
  is_shadow?: boolean
}

type ProductionNextTriggerModel = {
  symbol: string
  direction: 'up' | 'down' | string
  lookback_days: number
  trigger_price: number
  distance_pct?: number | null
  distance_sigma?: number | null
  next_rung_label: string
  next_effective_exposure?: number | null
  applies_to_session?: string | null
  condition_zh: string
}

function readPosture(data: unknown): ProductionPostureModel | null {
  if (!data || typeof data !== 'object') return null
  const rec = (data as { posture?: unknown }).posture
  if (!rec || typeof rec !== 'object') return null
  const p = rec as Partial<ProductionPostureModel>
  const label = typeof p.label_zh === 'string' ? p.label_zh.trim() : ''
  const code = typeof p.code === 'string' ? (p.code as PostureCode) : 'unknown'
  if (!label) return null
  return {
    code,
    label_zh: label,
    summary_zh: typeof p.summary_zh === 'string' ? p.summary_zh : '',
    evidence_status: typeof p.evidence_status === 'string' ? p.evidence_status : 'unverified_baseline',
    affects_personal_holdings: false,
  }
}

function readChanges(data: unknown): ProductionChangeItemModel[] {
  if (!data || typeof data !== 'object') return []
  const raw = (data as { changes?: unknown }).changes
  if (!Array.isArray(raw)) return []
  return raw.filter((item): item is ProductionChangeItemModel => {
    if (!item || typeof item !== 'object') return false
    const c = item as Partial<ProductionChangeItemModel>
    return typeof c.title_zh === 'string' && c.title_zh.trim().length > 0
  })
}

function readNextTriggers(data: unknown): ProductionNextTriggerModel[] {
  if (!data || typeof data !== 'object') return []
  const raw = (data as { next_triggers?: unknown }).next_triggers
  if (!Array.isArray(raw)) return []
  return raw.filter((item): item is ProductionNextTriggerModel => {
    if (!item || typeof item !== 'object') return false
    const t = item as Partial<ProductionNextTriggerModel>
    return typeof t.condition_zh === 'string' && t.condition_zh.trim().length > 0
  })
}

function readVoteDistanceSigma(vote: unknown): number | null {
  if (!vote || typeof vote !== 'object') return null
  const val = (vote as { distance_sigma?: unknown }).distance_sigma
  return isNum(val) ? val : null
}

function readP2ItemExtras(item: P2IndexCtaItemModel): {
  priceSeries: P2PricePoint[]
  anchorSchedule: P2AnchorSchedulePoint[]
  flips126dCount: number | null
  prevVotesOn: number | null
  prevEffectiveExposure: number | null
} {
  const rec = item as P2IndexCtaItemModel & {
    price_series?: unknown
    anchor_schedule?: unknown
    flips_126d_count?: unknown
    prev_votes_on?: unknown
    prev_effective_exposure?: unknown
  }
  const priceSeries = Array.isArray(rec.price_series)
    ? rec.price_series.filter(
        (p): p is P2PricePoint =>
          Boolean(p) && typeof p === 'object' && typeof (p as P2PricePoint).date === 'string' && isNum((p as P2PricePoint).close),
      )
    : []
  const anchorSchedule = Array.isArray(rec.anchor_schedule)
    ? rec.anchor_schedule.filter(
        (p): p is P2AnchorSchedulePoint =>
          Boolean(p) &&
          typeof p === 'object' &&
          isNum((p as P2AnchorSchedulePoint).day_offset) &&
          isNum((p as P2AnchorSchedulePoint).lookback_days) &&
          isNum((p as P2AnchorSchedulePoint).trigger_price),
      )
    : []
  return {
    priceSeries,
    anchorSchedule,
    flips126dCount: isNum(rec.flips_126d_count) ? rec.flips_126d_count : null,
    prevVotesOn: isNum(rec.prev_votes_on) ? rec.prev_votes_on : null,
    prevEffectiveExposure: isNum(rec.prev_effective_exposure) ? rec.prev_effective_exposure : null,
  }
}

function postureTone(code: PostureCode | null | undefined): StatusBadgeTone {
  if (code === 'full') return 'pos'
  if (code === 'reduced') return 'info'
  if (code === 'defensive') return 'warn'
  if (code === 'off') return 'neg'
  return 'neutral'
}

function fmtSigma(v: number | null | undefined): string {
  if (!isNum(v)) return '—'
  const clean = Math.abs(v) < 0.05 ? 0 : v
  const sign = clean > 0 ? '+' : ''
  return `${sign}${clean.toFixed(1)}σ`
}

function readStrategyName(strategy: StrategyRecordModel): string {
  const def = strategy.definition
  if (def && typeof def === 'object') {
    const rawName = (def as { name?: unknown }).name
    if (typeof rawName === 'string' && rawName.trim().length > 0) return rawName.trim()
  }
  return strategy.key
}

function readStrategyProtocol(strategy: StrategyRecordModel): string | null {
  if (strategy.latest_trial?.protocol_version) return strategy.latest_trial.protocol_version
  const rep = strategy.latest_report
  if (rep && typeof rep === 'object') {
    const pv = (rep as { protocol_version?: unknown }).protocol_version
    if (typeof pv === 'string' && pv.trim()) return pv.trim()
  }
  return null
}

function isReadyForOosStrategy(strategy: StrategyRecordModel): boolean {
  if (strategy.status === 'promoted') return false
  const verdict = resolveStrategyVerdict(strategy)
  return Boolean(
    strategy.promote_eligible ||
      strategy.promotable_trial_id != null ||
      verdict === 'pass_dev' ||
      verdict === 'promotable',
  )
}

function isLegacyProtocolStrategy(strategy: StrategyRecordModel): boolean {
  const pv = readStrategyProtocol(strategy)
  return pv === 'strategy-proto-v1.0' || pv === 'strategy-proto-v1.1'
}

type AlertFilterKey = 'all' | 'p1_macro' | 'p2_cta' | 'p3_sector' | 'event_washout'
const ALERT_FILTER_OPTIONS: readonly SegmentedOption<AlertFilterKey>[] = [
  { value: 'all', label: '全部' },
  { value: 'p1_macro', label: 'P1' },
  { value: 'p2_cta', label: 'P2' },
  { value: 'p3_sector', label: 'P3' },
  { value: 'event_washout', label: '事件' },
]

export function ProductionSignalsView() {
  const query = useQuery(productionSignalsQuery)
  const strategiesQ = useQuery({ ...strategiesQuery, retry: false })
  const { openQuickFact } = useQuickFact()
  const [episodesOpen, setEpisodesOpen] = useState(false)
  const [shadowOpen, setShadowOpen] = useState(false)

  if (query.isPending) {
    return (
      <main className="min-h-0 flex-1 overflow-y-auto overscroll-y-contain">
        <div className="mx-auto max-w-[1320px] px-5 pt-6 pb-24 sm:px-8">
          <PageSkeleton />
        </div>
      </main>
    )
  }

  const data = query.data
  const p1 = data?.p1_tail_overlay ?? null
  const p2 = data?.p2_index_cta ?? null
  const p3 = data?.p3_sector_rotation ?? null
  const comp = data?.composition ?? null
  const alertLog = data?.alert_log ?? []
  const posture = readPosture(data)
  const changes = readChanges(data)
  const nextTriggers = readNextTriggers(data)

  const p1Haircut = isNum(comp?.p1_haircut)
    ? comp!.p1_haircut!
    : isNum(p1?.haircut)
      ? p1!.haircut!
      : null

  const p2Items: P2IndexCtaItemModel[] = p2?.items ?? []
  const spxItem = p2Items.find((it) => it.symbol.toUpperCase() === 'SPX') ?? null
  const qqqItem = p2Items.find((it) => it.symbol.toUpperCase() === 'QQQ') ?? null
  const spxRaw = isNum(spxItem?.target_exposure)
    ? spxItem!.target_exposure!
    : isNum(comp?.p2_target_exposure)
      ? comp!.p2_target_exposure!
      : null
  const qqqRaw = isNum(qqqItem?.target_exposure) ? qqqItem!.target_exposure! : null
  const spxEff = isNum(spxItem?.effective_exposure)
    ? spxItem!.effective_exposure!
    : isNum(comp?.effective_equity_budget)
      ? comp!.effective_equity_budget!
      : spxRaw !== null && p1Haircut !== null
        ? spxRaw * p1Haircut
        : null
  const qqqEff = isNum(qqqItem?.effective_exposure)
    ? qqqItem!.effective_exposure!
    : qqqRaw !== null && p1Haircut !== null
      ? qqqRaw * p1Haircut
      : null

  const p1Evidence = readEvidenceMeta(p1, { label: '未过账本验真基线', tone: 'neutral' })
  const p2Evidence = readEvidenceMeta(p2, { label: '未过账本验真基线', tone: 'neutral' })
  const p3Evidence = readEvidenceMeta(p3, { label: '影子 Dev 负超额 · 未验真基线', tone: 'warn' })

  const spxFormula =
    spxRaw !== null && p1Haircut !== null
      ? `原始 ${fmtRatioPct(spxRaw, 0)} × ${fmtHaircut(p1Haircut)}`
      : '数据不足'
  const qqqFormula =
    qqqRaw !== null && p1Haircut !== null
      ? `原始 ${fmtRatioPct(qqqRaw, 0)} × ${fmtHaircut(p1Haircut)}`
      : '数据不足'

  const allStrategies = strategiesQ.data?.items ?? []
  const promotedStrategies: StrategyRecordModel[] = []
  const readyForOosStrategies: StrategyRecordModel[] = []
  const activeResearchStrategies: StrategyRecordModel[] = []
  const legacyArchiveStrategies: StrategyRecordModel[] = []
  for (const st of allStrategies) {
    if (st.status === 'promoted') promotedStrategies.push(st)
    else if (isReadyForOosStrategy(st)) readyForOosStrategies.push(st)
    else if (isLegacyProtocolStrategy(st)) legacyArchiveStrategies.push(st)
    else activeResearchStrategies.push(st)
  }
  const funnelSummaryText = `${promotedStrategies.length} 实盘 · ${readyForOosStrategies.length} 待人工解封 OOS · ${activeResearchStrategies.length} 现行研究 · ${legacyArchiveStrategies.length} 旧版归档`

  return (
    <main className="min-h-0 flex-1 overflow-y-auto overscroll-y-contain text-primary">
      <div className="mx-auto max-w-[1320px] space-y-3 px-5 pt-3.5 pb-28 sm:px-8">
        {/* Sticky Opaque Header */}
        <section
          aria-label="信号台概览"
          className="sticky top-0 z-30 flex flex-wrap items-center justify-between gap-3 rounded-[18px] border border-border-strong bg-surface px-5 py-2 shadow-sm"
        >
          <div className="flex flex-wrap items-center gap-3">
            <h1 className="tb-hero-metallic text-heading font-semibold tracking-tight">信号台</h1>
            {data?.as_of && (
              <span className="font-mono text-xs text-muted tabular-nums">截至 {data.as_of}</span>
            )}
          </div>

          <Link
            to="/quant/lab"
            data-testid="jump-research-lab-link"
            className="inline-flex h-8 items-center gap-1.5 rounded-full border border-border-strong bg-elevated px-3.5 text-xs font-medium text-primary transition-colors hover:border-info/45 hover:bg-hover hover:text-info whitespace-nowrap"
          >
            <span>研究实验室</span>
            <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
          </Link>
        </section>

        {/* Band 1 — Market State & Reference Exposure (Compact 1-row Dashboard Strip) */}
        <ModuleCard
          moduleId="quant:combined-allocation"
          kind="production_combined"
          title="市场状态与参考敞口"
          subtitle={`截至 ${data?.as_of ?? '—'} · 两项为独立指数基准，互不相加，非账户仓位指令`}
          asOf={data?.as_of ?? null}
          route="/quant"
          testId="production-combined-card"
          bodyClassName="px-4 py-2"
          actions={
            <div className="flex flex-wrap items-center gap-1.5">
              <StatusBadge tone={p1StateTone(p1?.state)}>P1 {p1?.state_label || '待同步'}</StatusBadge>
              {posture && (
                <StatusBadge tone={postureTone(posture.code)}>{posture.label_zh}</StatusBadge>
              )}
              <StatusBadge tone="neutral">参考基线 · 未验真</StatusBadge>
            </div>
          }
          getContext={() => ({
            spx_effective: spxEff,
            spx_formula: spxFormula,
            qqq_effective: qqqEff,
            qqq_formula: qqqFormula,
            p1_state: p1?.state ?? 'unknown',
            posture_code: posture?.code ?? 'unknown',
            changes_count: changes.length,
            next_triggers_count: nextTriggers.length,
          })}
        >
          <div className="flex flex-col gap-1.5 tabular-nums">
            <div className="grid grid-cols-1 gap-2 lg:grid-cols-12 lg:items-start">
              <div
                data-testid="production-budget-formula"
                className="grid grid-cols-2 gap-2 self-start lg:col-span-4"
              >
                <div className="tb-porcelain flex flex-col gap-0.5 px-3 py-1.5">
                  <span className="text-xs text-muted">SPX 模型净多敞口</span>
                  <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0">
                    <span className={cn('font-mono text-xl font-semibold leading-tight', spxEff !== null ? 'text-primary' : 'text-muted')}>
                      {spxEff !== null ? fmtRatioPct(spxEff, 0) : '数据不足'}
                    </span>
                    <span className="font-mono text-xs text-secondary">{spxFormula}</span>
                  </div>
                </div>

                <div className="tb-porcelain flex flex-col gap-0.5 px-3 py-1.5">
                  <span className="text-xs text-muted">QQQ 模型净多敞口</span>
                  <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0">
                    <span className={cn('font-mono text-xl font-semibold leading-tight', qqqEff !== null ? 'text-primary' : 'text-muted')}>
                      {qqqEff !== null ? fmtRatioPct(qqqEff, 0) : '数据不足'}
                    </span>
                    <span className="font-mono text-xs text-secondary">{qqqFormula}</span>
                  </div>
                </div>
              </div>

              {/* Compact Today's Changes & Next Triggers Action Strip */}
              <div
                data-testid="production-action-strip"
                className="tb-porcelain flex min-w-0 flex-col gap-1 px-3 py-1.5 text-xs lg:col-span-8"
              >
                <div className="flex min-w-0 items-baseline justify-between gap-x-2">
                  <span className="shrink-0 font-medium text-primary">今日变化 &amp; 下一步触发</span>
                  {posture?.summary_zh && (
                    <span className="min-w-0 truncate text-secondary">{posture.summary_zh}</span>
                  )}
                </div>

                <div className="grid grid-cols-1 gap-x-3 gap-y-1 sm:grid-cols-12">
                  <div className="flex min-w-0 flex-col gap-0.5 sm:col-span-4">
                    <span className="text-muted">今日变化</span>
                    {changes.length === 0 ? (
                      <span className="text-secondary">今日无信号变动</span>
                    ) : (
                      <ul className="space-y-0.5">
                        {changes.map((ch, idx) => (
                          <li
                            key={`${ch.source}-${ch.kind}-${ch.symbol ?? ''}-${idx}`}
                            className="flex flex-wrap items-center gap-1 text-secondary leading-snug"
                          >
                            {(ch.is_shadow || ch.source === 'p3_sector') && (
                              <StatusBadge tone="neutral" className="px-1 py-0">影子</StatusBadge>
                            )}
                            {ch.symbol && (
                              <span className="shrink-0 rounded border border-border bg-surface px-1 py-0 font-mono text-primary">
                                {ch.symbol}
                              </span>
                            )}
                            <span className="font-medium text-primary">{ch.title_zh}</span>
                            {ch.detail_zh && <span className="text-muted">{ch.detail_zh}</span>}
                          </li>
                        ))}
                      </ul>
                    )}
                  </div>

                  <div className="flex min-w-0 flex-col gap-0.5 sm:col-span-8">
                    <span className="text-muted">下一步触发</span>
                    {nextTriggers.length === 0 ? (
                      <span className="text-secondary">暂无待触发换档价</span>
                    ) : (
                      <ul className="grid grid-cols-1 gap-x-3 gap-y-0.5 xl:grid-cols-2">
                        {nextTriggers.map((tr, idx) => (
                          <li
                            key={`${tr.symbol}-${tr.lookback_days}-${tr.direction}-${idx}`}
                            className="flex min-w-0 items-baseline gap-1.5 text-secondary leading-snug"
                          >
                            <span className="shrink-0 rounded border border-border bg-surface px-1 py-0 font-mono text-primary">
                              {tr.symbol}
                            </span>
                            <span className="min-w-0">
                              {tr.condition_zh}
                              {tr.applies_to_session && tr.applies_to_session !== data?.as_of && (
                                <span className="ml-1 font-mono text-muted">({tr.applies_to_session})</span>
                              )}
                            </span>
                          </li>
                        ))}
                      </ul>
                    )}
                  </div>
                </div>
              </div>
            </div>

            {/* Single compact footer row: privacy boundary + concise inline P1/P2 evidence labels */}
            <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-0.5 text-xs text-muted">
              <span>
                本看板不含个人持仓；落实到实盘仓位与风控门禁请在外部私有工作流核对
              </span>
              <span className="font-mono">
                {`P1 · ${p1Evidence.label}  |  P2 · ${p2Evidence.label}`}
              </span>
            </div>
          </div>
        </ModuleCard>

        {query.isError && (
          <div role="alert" className="tb-plate border-l-2 border-l-neg px-4 py-3 text-xs text-neg">
            信号台读取失败：{query.error instanceof Error ? query.error.message : '接口暂不可用'}
          </div>
        )}

        {!query.isError && !data && (
          <section
            aria-label="信号台暂未就绪"
            data-testid="production-signals-empty"
            className="tb-plate flex flex-col items-center gap-2 px-6 py-10 text-center"
          >
            <ShieldAlert className="h-5 w-5 text-muted" aria-hidden="true" />
            <p className="text-table font-medium text-primary">信号接口尚未就绪或暂无足够日线历史</p>
            <p className="max-w-lg text-xs text-secondary">
              不填补零值或模拟数字；待后端完成 SPX / QQQ 日线与宏观序列同步后，此面板将自动呈现 P1 / P2 参考信号。
            </p>
          </section>
        )}

        {/* Band 2 — Promoted Live Strategies (SOLE band allowed to be labeled "实盘") */}
        <section
          aria-label="已晋升实盘策略"
          data-testid="promoted-strategies-band"
          className={cn(
            'tb-plate flex flex-col',
            promotedStrategies.length === 0 && readyForOosStrategies.length === 0 && !strategiesQ.isError && !strategiesQ.isPending
              ? 'px-5 py-2'
              : 'gap-2.5 px-5 py-3',
          )}
        >
          {strategiesQ.isError ? (
            <>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                  <h2 className="text-sm font-semibold tracking-tight text-primary">已晋升实盘策略</h2>
                  <StatusBadge tone="warn">状态暂不可用</StatusBadge>
                </div>
                <Link
                  to="/quant/lab?tab=strategies"
                  className="inline-flex items-center gap-1 text-xs font-medium text-info hover:text-primary"
                >
                  <span>前往研究实验室</span>
                  <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
                </Link>
              </div>
              <div className="tb-porcelain px-3 py-2 text-xs text-secondary">
                策略列表暂不可用，不假定存在已晋升实盘策略。此处是唯一允许标注“实盘”的区域；上方 P1/P2 仅为参考基线。
              </div>
            </>
          ) : strategiesQ.isPending ? (
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
              <div className="flex flex-wrap items-center gap-2">
                <h2 className="text-sm font-semibold tracking-tight text-primary">已晋升实盘策略</h2>
                <StatusBadge tone="neutral">读取中</StatusBadge>
                <span className="text-muted">正在核对已晋升策略列表…</span>
              </div>
              <Link
                to="/quant/lab?tab=strategies"
                className="inline-flex items-center gap-1 font-medium text-info hover:text-primary"
              >
                <span>前往研究实验室</span>
                <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
              </Link>
            </div>
          ) : promotedStrategies.length === 0 ? (
            <>
              <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                <div className="flex flex-wrap items-center gap-2">
                  <h2 className="text-sm font-semibold tracking-tight text-primary">已晋升实盘策略</h2>
                  <StatusBadge tone={readyForOosStrategies.length > 0 ? 'warn' : 'neutral'}>
                    {readyForOosStrategies.length > 0 ? `${readyForOosStrategies.length} 待解封 OOS` : '0 实盘'}
                  </StatusBadge>
                  <span data-testid="strategy-funnel-summary" className="font-mono font-medium text-primary tabular-nums">
                    {funnelSummaryText}
                  </span>
                  <span className="text-muted">
                    此处是唯一允许标注“实盘”的区域；上方 P1/P2 仅为参考基线
                  </span>
                </div>
                <Link
                  to="/quant/lab?tab=strategies"
                  data-testid="promoted-empty-lab-cta"
                  className="inline-flex h-7 items-center gap-1 rounded-full border border-border-strong bg-surface px-3 text-xs font-medium text-primary transition-colors hover:border-info/45 hover:text-info whitespace-nowrap"
                >
                  <span>查看回测策略</span>
                  <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
                </Link>
              </div>
              {readyForOosStrategies.length > 0 && (
                <div
                  data-testid="ready-for-oos-callout"
                  className="rounded-lg border border-warn/35 bg-warn/[0.08] px-3.5 py-2 text-xs"
                >
                  <div className="mb-1 flex flex-wrap items-center gap-2 font-medium text-warn">
                    <span>待人工解封 OOS（已过样本内硬门控）</span>
                  </div>
                  <ul className="divide-y divide-warn/20">
                    {readyForOosStrategies.map((st) => (
                      <li
                        key={st.id}
                        className="flex flex-wrap items-center justify-between gap-2 py-1"
                      >
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-medium text-primary">{readStrategyName(st)}</span>
                          <span className="font-mono text-muted">v{st.version}</span>
                          <StatusBadge tone="warn">待人工解封 OOS</StatusBadge>
                        </div>
                        <Link
                          to={`/quant/lab?tab=strategies&skey=${encodeURIComponent(st.key)}`}
                          className="inline-flex items-center gap-1 font-medium text-info hover:underline"
                        >
                          <span>前往解封核对</span>
                          <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
                        </Link>
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </>
          ) : (
            <>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                  <h2 className="text-sm font-semibold tracking-tight text-primary">已晋升实盘策略</h2>
                  <StatusBadge tone="pos">{promotedStrategies.length} 已晋升实盘</StatusBadge>
                  <span data-testid="strategy-funnel-summary" className="font-mono text-xs text-secondary tabular-nums">
                    {funnelSummaryText}
                  </span>
                </div>
                <Link
                  to="/quant/lab?tab=strategies"
                  className="inline-flex items-center gap-1 text-xs font-medium text-info hover:text-primary"
                >
                  <span>前往研究实验室</span>
                  <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
                </Link>
              </div>
              <div className="tb-porcelain overflow-hidden">
                <ul className="divide-y divide-border text-xs">
                  {promotedStrategies.map((st) => (
                    <li
                      key={st.id}
                      data-testid={`promoted-strategy-row-${st.key}`}
                      className="flex flex-wrap items-center justify-between gap-2 px-4 py-2"
                    >
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-medium text-primary">{readStrategyName(st)}</span>
                        <span className="font-mono text-muted">v{st.version}</span>
                        <StatusBadge tone="pos">已晋升实盘</StatusBadge>
                      </div>
                      <Link
                        to={`/quant/lab?tab=strategies&skey=${encodeURIComponent(st.key)}`}
                        className="inline-flex items-center gap-1 font-medium text-info hover:underline"
                      >
                        <span>查看回测报告</span>
                        <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
                      </Link>
                    </li>
                  ))}
                </ul>
                <div className="border-t border-border bg-elevated/50 px-4 py-1.5 text-xs text-muted">
                  此处是唯一允许标注“实盘”的区域；上方 P1/P2 仅为参考基线
                </div>
              </div>
              {readyForOosStrategies.length > 0 && (
                <div
                  data-testid="ready-for-oos-callout"
                  className="rounded-lg border border-warn/35 bg-warn/[0.08] px-3.5 py-2 text-xs"
                >
                  <div className="mb-1 flex flex-wrap items-center gap-2 font-medium text-warn">
                    <span>待人工解封 OOS（已过样本内硬门控）</span>
                  </div>
                  <ul className="divide-y divide-warn/20">
                    {readyForOosStrategies.map((st) => (
                      <li
                        key={st.id}
                        className="flex flex-wrap items-center justify-between gap-2 py-1"
                      >
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-medium text-primary">{readStrategyName(st)}</span>
                          <span className="font-mono text-muted">v{st.version}</span>
                          <StatusBadge tone="warn">待人工解封 OOS</StatusBadge>
                        </div>
                        <Link
                          to={`/quant/lab?tab=strategies&skey=${encodeURIComponent(st.key)}`}
                          className="inline-flex items-center gap-1 font-medium text-info hover:underline"
                        >
                          <span>前往解封核对</span>
                          <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
                        </Link>
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </>
          )}
        </section>

        {/* Reference Baseline Card 2 — P2: Index CTA Timing & Rung Flip Table (Elevated above fold!) */}
        <P2IndexCtaCard
          p2={p2}
          evidenceBadge={p2Evidence}
          p1Haircut={p1Haircut}
          asOf={data?.as_of ?? null}
          onOpenSymbol={openQuickFact}
        />

        {/* Reference Baseline Card 1 — P1: Macro Tail Risk Overlay */}
        <P1TailRiskCard
          p1={p1}
          evidenceBadge={p1Evidence}
          asOf={p1?.as_of ?? data?.as_of ?? null}
          episodesOpen={episodesOpen}
          onToggleEpisodes={() => setEpisodesOpen((v) => !v)}
        />

        {/* Band 3 — Shadow Research Baselines (Collapsed by default, non-live) */}
        <section
          aria-label="影子研究基线"
          data-testid="shadow-baselines-section"
          className="tb-plate flex flex-col gap-3 p-4"
        >
          <button
            type="button"
            aria-expanded={shadowOpen}
            data-testid="shadow-baselines-toggle"
            onClick={() => setShadowOpen((v) => !v)}
            className="flex w-full flex-wrap items-center justify-between gap-2 rounded-lg px-2 py-1.5 text-left transition-colors hover:bg-hover/60"
          >
            <span className="inline-flex items-center gap-2 text-sm font-semibold text-primary">
              {shadowOpen ? (
                <ChevronDown className="h-4 w-4 text-secondary" aria-hidden="true" />
              ) : (
                <ChevronRight className="h-4 w-4 text-secondary" aria-hidden="true" />
              )}
              <span>影子研究基线（默认收起 · 非实盘）</span>
            </span>
            <StatusBadge tone="warn">P3 周度 11 行业轮动 · Dev 负超额 · 未验真</StatusBadge>
          </button>

          {shadowOpen && (
            <div className="pt-1">
              <P3SectorRotationCard
                p3={p3}
                evidenceBadge={p3Evidence}
                asOf={p3?.as_of ?? data?.as_of ?? null}
                onOpenSymbol={openQuickFact}
              />
            </div>
          )}
        </section>

        {/* Unified Production Alert Log */}
        <ProductionAlertLogCard items={alertLog} asOf={data?.as_of ?? null} />
      </div>
    </main>
  )
}

function P1TailRiskCard({
  p1,
  evidenceBadge,
  asOf,
  episodesOpen,
  onToggleEpisodes,
}: {
  p1: P1TailOverlayModel | null
  evidenceBadge: { label: string; tone: StatusBadgeTone }
  asOf: string | null
  episodesOpen: boolean
  onToggleEpisodes: () => void
}) {
  const stats = p1?.stats ?? null
  const budget = isNum(stats?.alert_budget_per_year) ? stats!.alert_budget_per_year! : DEFAULT_ALERT_BUDGET
  const episodes: P1EpisodeModel[] = p1?.episodes ?? []
  const hasCore = Boolean(p1 && p1.state !== 'unknown' && p1.available_pillar_count > 0)

  return (
    <ModuleCard
      moduleId="quant:p1-tail-risk"
      kind="production_p1"
      title="P1 · 极低频宏观尾部风险预警"
      subtitle={`预算 ≤${budget.toFixed(0)} 次/年 · 截至 ${asOf ?? '—'}`}
      asOf={asOf}
      route="/quant"
      testId="p1-tail-risk-card"
      actions={
        <div className="flex flex-wrap items-center gap-1.5">
          <StatusBadge tone={evidenceBadge.tone}>{evidenceBadge.label}</StatusBadge>
          <StatusBadge tone={p1StateTone(p1?.state)}>{p1?.state_label || '数据不足'}</StatusBadge>
          <StatusBadge tone={haircutTone(p1?.haircut)}>
            <span className="font-mono">系数 {fmtHaircut(p1?.haircut)}</span>
          </StatusBadge>
        </div>
      }
      getContext={() => ({
        state: p1?.state ?? 'unknown',
        haircut: isNum(p1?.haircut) ? p1!.haircut! : null,
        stressed_pillars: p1?.stressed_pillar_count ?? null,
        available_pillars: p1?.available_pillar_count ?? null,
        hysteresis_active: Boolean(p1?.hysteresis_active),
      })}
    >
      {!hasCore ? (
        <div className="tb-porcelain px-4 py-6 text-center text-xs text-muted">
          宏观四柱历史不足或数据滞后，暂不输出尾部风险折扣信号（保持数据不足状态，不默认放行）。
        </div>
      ) : (
        <div className="flex flex-col gap-4">
          {p1?.summary_zh && <p className="text-xs leading-relaxed text-secondary">{p1.summary_zh}</p>}

          <div className="grid grid-cols-2 gap-3 lg:grid-cols-4 tabular-nums">
            <div className="tb-porcelain flex flex-col gap-1 px-4 py-3">
              <span className="text-xs text-muted">承压柱数</span>
              <span className="font-mono text-kpi font-light text-primary">
                {p1!.stressed_pillar_count}/{p1!.available_pillar_count}
              </span>
              <span className="text-xs text-muted">
                ≥3 柱连 {p1!.enter_required_days} 日触发 RED
                {p1!.enter_streak > 0 ? `（当前 ${p1!.enter_streak} 日）` : ''}
              </span>
            </div>

            <div className="tb-porcelain flex flex-col gap-1 px-4 py-3">
              <span className="text-xs text-muted">退出观察确认</span>
              <span className={cn('text-table font-semibold', p1?.hysteresis_active ? 'text-warn' : 'text-primary')}>
                {p1?.hysteresis_active ? '退出确认中' : '已稳定'}
              </span>
              <span className="font-mono text-xs text-muted">
                常态连 {p1!.calm_streak}/{p1!.exit_required_days} 日
              </span>
            </div>

            <div className="tb-porcelain flex flex-col gap-1 px-4 py-3">
              <span className="text-xs text-muted">年度误报预算</span>
              <span className="font-mono text-kpi font-light text-primary">
                {isNum(stats?.false_alarms_per_year) ? stats!.false_alarms_per_year!.toFixed(1) : '—'}
                <span className="ml-1 text-xs text-muted">/ ≤{budget.toFixed(0)}</span>
              </span>
              <span className="text-xs text-muted">
                {stats?.within_alert_budget === true
                  ? '处于预算内'
                  : stats?.within_alert_budget === false
                    ? '超出预算'
                    : '样本评估中'}
              </span>
            </div>

            <div className="tb-porcelain flex flex-col gap-1 px-4 py-3">
              <span className="text-xs text-muted">中位提前期</span>
              <span className="font-mono text-kpi font-light text-primary">
                {isNum(stats?.median_lead_days) ? `${stats!.median_lead_days!.toFixed(0)} 天` : '—'}
              </span>
              <span className="text-xs text-muted">
                召回 {stats ? `${stats.recalled_dd_episodes}/${stats.major_dd_episodes}` : '—'} 段重大回撤
              </span>
            </div>
          </div>

          {/* Precision / Recall / Base Rate */}
          <div className="tb-porcelain flex flex-col gap-1.5 px-4 py-2.5 text-xs tabular-nums">
            <div className="flex flex-wrap items-center gap-x-5 gap-y-2">
              <span className="inline-flex items-center gap-1.5">
                <span className="text-muted">精确率 P(63D 回撤&gt;10% | RED)</span>
                <strong className="font-mono text-primary">{fmtRatioPct(stats?.precision_dd10_63d, 1)}</strong>
                <span className="text-muted">vs 基准率</span>
                <strong className="font-mono text-secondary">{fmtRatioPct(stats?.base_rate_dd10_63d, 1)}</strong>
              </span>
              <span aria-hidden="true" className="text-muted">·</span>
              <span className="inline-flex items-center gap-1.5">
                <span className="text-muted">召回率 (回撤&gt;15%)</span>
                <strong className="font-mono text-primary">{fmtRatioPct(stats?.recall_dd15, 1)}</strong>
              </span>
              {p1?.long_history_credit_leg && (
                <>
                  <span aria-hidden="true" className="text-muted">·</span>
                  <span className="font-mono text-muted">长历史信用锚 {p1.long_history_credit_leg}</span>
                </>
              )}
            </div>
            <span className="text-muted">
              参考口径提示：长期历史精确率约 ~28% vs 14% 基准率（参考预警，非盲从下单指令）。
            </span>
          </div>

          {/* Expandable historical episode table */}
          <div className="border-t border-border pt-2">
            <button
              type="button"
              aria-expanded={episodesOpen}
              data-testid="p1-episodes-toggle"
              onClick={onToggleEpisodes}
              className="flex w-full items-center justify-between gap-2 rounded-md px-2 py-1.5 text-left text-xs font-medium text-secondary transition-colors hover:bg-hover/60 hover:text-primary"
            >
              <span className="inline-flex items-center gap-1.5">
                {episodesOpen ? (
                  <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
                ) : (
                  <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
                )}
                <span>历史尾部预警事件区间（{episodes.length} 段）</span>
              </span>
              <span className="text-muted">{episodesOpen ? '收起' : '展开'}</span>
            </button>

            {episodesOpen && (
              episodes.length === 0 ? (
                <div className="mt-2 rounded-md border border-dashed border-border px-4 py-4 text-center text-xs text-muted">
                  当前历史样本内无已确认尾部预警区间。
                </div>
              ) : (
                <div className="tb-porcelain mt-2 overflow-x-auto">
                  <table className="w-full border-collapse text-table tabular-nums">
                    <thead className="bg-elevated text-xs text-secondary">
                      <tr className="border-b border-border">
                        <th className="h-8 px-3 text-left font-medium">区间</th>
                        <th className="h-8 px-3 text-right font-medium">持续</th>
                        <th className="h-8 px-3 text-right font-medium">63D 峰值回撤</th>
                        <th className="h-8 px-3 text-right font-medium">提前天数</th>
                        <th className="h-8 px-3 text-right font-medium">前瞻 63D 收益</th>
                      </tr>
                    </thead>
                    <tbody>
                      {episodes.map((ep) => (
                        <tr key={`${ep.start_date}-${ep.end_date ?? 'open'}`} className="h-9 border-b border-border last:border-b-0">
                          <td className="px-3 py-1.5 font-mono text-xs text-primary whitespace-nowrap">
                            {ep.start_date} → {ep.end_date ?? '持续中'}
                            {ep.is_hit_10pct === true && (
                              <StatusBadge tone="neg" className="ml-2 px-1.5 py-0 font-sans">命中</StatusBadge>
                            )}
                          </td>
                          <td className="px-3 py-1.5 text-right font-mono text-secondary">{ep.duration_days} 日</td>
                          <td className="px-3 py-1.5 text-right font-mono text-neg">{fmtPct(ep.peak_dd_63d_pct, 1)}</td>
                          <td className="px-3 py-1.5 text-right font-mono text-secondary">
                            {isNum(ep.lead_days) ? `${ep.lead_days} 天` : '—'}
                          </td>
                          <td
                            className={cn(
                              'px-3 py-1.5 text-right font-mono',
                              !isNum(ep.fwd_63d_ret_pct) ? 'text-muted' : ep.fwd_63d_ret_pct >= 0 ? 'text-pos' : 'text-neg',
                            )}
                          >
                            {fmtPct(ep.fwd_63d_ret_pct, 1, true)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )
            )}
          </div>
        </div>
      )}
    </ModuleCard>
  )
}

function P2IndexCtaCard({
  p2,
  evidenceBadge,
  p1Haircut,
  asOf,
  onOpenSymbol,
}: {
  p2: P2IndexCtaModel | null
  evidenceBadge: { label: string; tone: StatusBadgeTone }
  p1Haircut: number | null
  asOf: string | null
  onOpenSymbol: (symbol: string) => void
}) {
  const items: P2IndexCtaItemModel[] = p2?.items ?? []
  const annotations: P2AnnotationModel[] = p2?.annotations ?? []
  const lookbackText = p2?.lookbacks?.length ? p2.lookbacks.map((d) => `${d}D`).join(' / ') : '21D / 63D / 252D'
  const volTargetText = isNum(p2?.vol_target) ? ` · 目标波动 ${(p2!.vol_target * 100).toFixed(0)}%` : ''

  return (
    <ModuleCard
      moduleId="quant:p2-index-cta"
      kind="production_p2"
      title="P2 · 指数 CTA 择时与换档位"
      subtitle={`SPX / QQQ · ${lookbackText} 投票${volTargetText}`}
      asOf={asOf}
      route="/quant"
      symbols={items.map((i) => i.symbol)}
      testId="p2-index-cta-card"
      bodyClassName="p-0"
      actions={<StatusBadge tone={evidenceBadge.tone}>{evidenceBadge.label}</StatusBadge>}
      getContext={() => ({
        p1_haircut: p1Haircut,
        index_count: items.length,
        annotation_count: annotations.length,
        indices_summary: items
          .map((i) => {
            const votes = (i.votes ?? [])
              .map((v) => `${v.lookback_days}D:${v.active ? '多' : '空'}@${fmtPrice(v.flip_price)}`)
              .join(',')
            return `${i.symbol}(${i.rung_label},目标${fmtRatioPct(i.target_exposure, 0)},${votes})`
          })
          .join(' | '),
      })}
    >
      {items.length === 0 ? (
        <div className="px-4 py-6 text-center text-xs text-muted">
          暂无 SPX / QQQ 指数择时信号数据（需要 ≥252 交易日连续收盘价）。
        </div>
      ) : (
        <div className="flex flex-col">
          <div className="grid gap-0 lg:grid-cols-2 lg:divide-x lg:divide-border">
            {items.map((idx) => {
              const slotNum = deriveRungSlot(idx)
              const eff = isNum(idx.effective_exposure)
                ? idx.effective_exposure!
                : isNum(idx.target_exposure) && p1Haircut !== null
                  ? idx.target_exposure! * p1Haircut
                  : null
              const votes = idx.votes ?? []
              const extras = readP2ItemExtras(idx)
              const recentFlips: P2FlipPoint[] = idx.recent_flips ?? []
              const flips126dCount = extras.flips126dCount ?? recentFlips.length
              const volTargetPct = isNum(p2?.vol_target) ? (p2!.vol_target * 100).toFixed(0) : '15'
              const resolvedHaircut = isNum(idx.p1_haircut) ? idx.p1_haircut! : p1Haircut
              const votesOnCount = isNum(idx.votes_on) ? idx.votes_on! : slotNum
              const rungPct = isNum(idx.rung)
                ? fmtRatioPct(idx.rung > 1.01 ? idx.rung / Math.max(1, idx.votes_total) : idx.rung, 0)
                : votesOnCount !== null
                  ? fmtRatioPct(votesOnCount / Math.max(1, idx.votes_total || 3), 0)
                  : '—'
              const quickSym = idx.symbol.toUpperCase() === 'SPX' ? 'SPY' : idx.symbol

              return (
                <DraggableContextBlock
                  key={idx.symbol}
                  moduleId={`quant:p2-index:${idx.symbol}`}
                  kind="production_p2_index"
                  title={`P2 择时 · ${idx.symbol}`}
                  asOf={idx.as_of ?? asOf}
                  route="/quant"
                  symbols={[idx.symbol]}
                  testId={`p2-index-block-${idx.symbol}`}
                  compact
                  getContext={() => ({
                    symbol: idx.symbol,
                    votes_on: idx.votes_on,
                    target_exposure: idx.target_exposure,
                    effective_exposure: eff,
                    close: idx.close,
                    flips_126d_count: flips126dCount,
                  })}
                >
                  <div className="flex h-full flex-col gap-2.5 px-4 py-3 tabular-nums">
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-2">
                        <button
                          type="button"
                          onClick={() => onOpenSymbol(quickSym)}
                          title={`打开 ${quickSym} 标的速览`}
                          className="rounded border border-border-strong bg-surface px-2 py-0.5 font-mono text-sm font-semibold text-primary hover:border-info/50 hover:text-info"
                        >
                          {idx.symbol}
                        </button>
                        <span className="text-xs text-secondary">{INDEX_LABEL_ZH[idx.symbol] ?? idx.rung_label}</span>
                        {isNum(idx.close) && (
                          <span className="font-mono text-xs text-muted">收 {fmtPrice(idx.close)}</span>
                        )}
                        <StatusBadge
                          tone={flips126dCount >= 10 ? 'warn' : 'neutral'}
                          className="px-1.5 py-0"
                        >
                          {`近 126 日换挡 ${flips126dCount} 次`}
                        </StatusBadge>
                      </div>
                      <div className="text-right">
                        <div className="text-xs text-muted">模型净多敞口（P1 折扣后）</div>
                        <div className={cn('font-mono text-kpi font-light', eff !== null ? 'text-primary' : 'text-muted')}>
                          {fmtRatioPct(eff, 0)}
                        </div>
                      </div>
                    </div>

                    {idx.status === 'insufficient_data' ? (
                      <div className="rounded-md border border-dashed border-border px-3 py-4 text-center text-xs text-muted">
                        {idx.symbol} 历史不足 252 交易日，暂不输出择时档位。
                      </div>
                    ) : (
                      <>
                        {/* 1Y price chart with known next-5-session anchor path */}
                        {extras.priceSeries.length >= 2 && (
                          <P2TrendChart
                            symbol={idx.symbol}
                            priceSeries={extras.priceSeries}
                            votes={votes}
                            anchorSchedule={extras.anchorSchedule}
                            recentFlips={recentFlips}
                            close={idx.close}
                          />
                        )}

                        {/* 3-Step Exposure Waterfall (strictly single-line) */}
                        <div
                          data-testid={`p2-waterfall-${idx.symbol}`}
                          className="flex flex-nowrap items-center gap-x-1.5 overflow-x-auto whitespace-nowrap rounded-md border border-border bg-surface px-2.5 py-1.5 text-xs tabular-nums"
                        >
                          <span className="shrink-0 font-mono text-secondary">
                            {`① 投票 ${votesOnCount ?? '—'}/${idx.votes_total || 3} (${rungPct})`}
                          </span>
                          <span aria-hidden="true" className="shrink-0 text-muted">→</span>
                          <span className="shrink-0 font-mono text-secondary">
                            {`② 波动 ${isNum(idx.vol_target_mult) ? `${idx.vol_target_mult!.toFixed(2)}×` : '—'} (${isNum(idx.ewma_vol_pct) ? `${idx.ewma_vol_pct!.toFixed(1)}%` : '—'}/${volTargetPct}%)`}
                          </span>
                          <span aria-hidden="true" className="shrink-0 text-muted">→</span>
                          <span className="shrink-0 font-mono text-secondary">
                            {`③ P1 ${fmtHaircut(resolvedHaircut)}`}
                          </span>
                          <span aria-hidden="true" className="shrink-0 text-muted">→</span>
                          <strong className="shrink-0 font-mono font-semibold text-primary">
                            {`= ${fmtRatioPct(eff, 0)} 净多敞口`}
                          </strong>
                        </div>

                        {/* Discrete Rung Bar: 0 / ⅓ / ⅔ / 1 */}
                        <div className="flex flex-col gap-1.5">
                          <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-secondary">
                            <span>① 趋势投票档位（第一输入项）</span>
                            <span className="font-mono text-muted">{idx.rung_label}</span>
                          </div>
                          <div
                            role="list"
                            aria-label={`${idx.symbol} 离散档位`}
                            className="grid grid-cols-4 gap-1.5"
                          >
                            {RUNG_SLOTS.map((slot) => {
                              const active = slotNum === slot.rung
                              const toneCls =
                                slot.rung === 0
                                  ? 'border-neg/40 bg-neg/12 text-neg'
                                  : slot.rung === 1
                                    ? 'border-warn/40 bg-warn/12 text-warn'
                                    : slot.rung === 2
                                      ? 'border-info/40 bg-info/12 text-info'
                                      : 'border-pos/40 bg-pos/12 text-pos'
                              return (
                                <div
                                  key={slot.rung}
                                  role="listitem"
                                  data-active={active ? 'true' : 'false'}
                                  className={cn(
                                    'flex flex-col items-center rounded-md border px-2 py-1.5 text-xs transition-colors',
                                    active
                                      ? cn(toneCls, 'font-semibold ring-1 ring-inset ring-current/30')
                                      : 'border-border bg-surface text-muted',
                                  )}
                                >
                                  <span className="font-mono">{slot.frac}</span>
                                  <span>{slot.label}</span>
                                </div>
                              )
                            })}
                          </div>
                        </div>

                        {/* Distance-to-flip trigger table */}
                        {votes.length > 0 ? (
                          <div className="flex flex-col gap-1.5">
                            <div className="overflow-x-auto rounded-md border border-border bg-surface">
                              <table className="w-full border-collapse text-xs">
                                <thead className="bg-elevated text-secondary">
                                  <tr className="border-b border-border">
                                    <th className="h-7 px-2.5 text-left font-medium">窗口</th>
                                    <th className="h-7 px-2.5 text-center font-medium">当前</th>
                                    <th className="h-7 px-2.5 text-right font-medium">触发价</th>
                                    <th className="h-7 px-2.5 text-right font-medium">距离</th>
                                    <th className="h-7 px-2.5 text-right font-medium">距离 (σ)</th>
                                    <th className="h-7 px-2.5 text-left font-medium">换档条件</th>
                                  </tr>
                                </thead>
                                <tbody>
                                  {votes.map((v) => (
                                    <tr key={v.lookback_days} className="h-8 border-b border-border last:border-b-0">
                                      <td className="px-2.5 font-mono font-medium text-primary whitespace-nowrap">
                                        {v.lookback_days}D
                                      </td>
                                      <td className="px-2.5 text-center whitespace-nowrap">
                                        <StatusBadge tone={v.active ? 'pos' : 'neg'} className="px-1.5 py-0">
                                          {v.active ? '多' : '空'}
                                        </StatusBadge>
                                      </td>
                                      <td className="px-2.5 text-right font-mono text-primary whitespace-nowrap">
                                        {fmtPrice(v.flip_price)}
                                      </td>
                                      <td
                                        className={cn(
                                          'px-2.5 text-right font-mono whitespace-nowrap',
                                          !isNum(v.distance_pct) ? 'text-muted' : v.active ? 'text-secondary' : 'text-info',
                                        )}
                                      >
                                        {fmtPct(v.distance_pct, 1, true)}
                                      </td>
                                      <td className="px-2.5 text-right font-mono text-secondary whitespace-nowrap">
                                        {fmtSigma(readVoteDistanceSigma(v))}
                                      </td>
                                      <td className="px-2.5 text-secondary whitespace-nowrap">{v.action_hint_zh}</td>
                                    </tr>
                                  ))}
                                </tbody>
                              </table>
                            </div>
                            <span className="text-xs text-muted">
                              触发价为 N 日前收盘价（TSMOM，非均线）
                            </span>
                          </div>
                        ) : (
                          <div className="rounded-md border border-dashed border-border px-3 py-2 text-xs text-muted">
                            暂无 21D/63D/252D 换档触发价明细。
                          </div>
                        )}
                      </>
                    )}
                  </div>
                </DraggableContextBlock>
              )
            })}
          </div>

          {/* Read-only Event washout / stretch annotations */}
          <div
            data-testid="p2-event-annotations"
            className="flex flex-wrap items-center gap-2 border-t border-border px-4 py-2 text-xs"
          >
            <span className="rounded border border-border-strong bg-surface px-2 py-0.5 font-medium text-secondary">
              仅作参考 · 不改动仓位
            </span>
            {annotations.length === 0 ? (
              <span className="text-muted">当前无恐慌错杀或高位拉伸事件注释</span>
            ) : (
              annotations.map((ann) => (
                <StatusBadge
                  key={ann.key}
                  tone={ann.kind === 'event_washout' ? 'pos' : ann.kind === 'stretch_context' ? 'warn' : 'info'}
                  title={ann.detail ?? undefined}
                >
                  <span>{ann.title}</span>
                  {ann.as_of && <span className="font-mono opacity-80">{ann.as_of.slice(5)}</span>}
                </StatusBadge>
              ))
            )}
          </div>
        </div>
      )}
    </ModuleCard>
  )
}

function P3SectorRotationCard({
  p3,
  evidenceBadge,
  asOf,
  onOpenSymbol,
}: {
  p3: P3SectorRotationModel | null
  evidenceBadge: { label: string; tone: StatusBadgeTone }
  asOf: string | null
  onOpenSymbol: (symbol: string) => void
}) {
  const allItems: P3SectorItemModel[] = p3?.items ?? []
  const trendOk = p3?.spy_above_200dma

  const activeRows = allItems
    .filter((it) => it.status !== 'idle' || (p3?.top_symbols ?? []).includes(it.symbol))
    .sort((a, b) => (a.rank ?? 99) - (b.rank ?? 99))

  const statusCounts = activeRows.reduce(
    (acc, item) => {
      const sk = normalizeP3OverlayStatus(item.status)
      if (sk === 'hold') acc.held += 1
      else if (sk === 'enter') acc.entering += 1
      return acc
    },
    { held: 0, entering: 0 },
  )
  const p3IsDefensive =
    trendOk === false ||
    (isNum(p3?.defensive_weight) && p3!.defensive_weight! > 0) ||
    (p3?.top_symbols?.length ?? 0) === 0
  const derivedP3Summary = p3IsDefensive
    ? `影子防守态 · 持有 ${statusCounts.held} · 待入 ${statusCounts.entering}${p3?.defensive_asset ? ` · 防守 ${p3.defensive_asset}` : ''}`
    : `目标 Top-${p3?.top_k ?? 3} · 持有 ${statusCounts.held} · 待入 ${statusCounts.entering}`

  return (
    <ModuleCard
      moduleId="quant:p3-sector-rotation"
      kind="production_p3"
      title="P3 · 周度 11 行业双动量轮动"
      subtitle={`11 SPDR Top-${p3?.top_k ?? 3} 逆波动加权 · 退出缓冲 Top-${p3?.exit_rank_buffer ?? 5} · 截至 ${asOf ?? '—'}`}
      asOf={asOf}
      route="/quant"
      symbols={p3?.top_symbols ?? []}
      testId="p3-sector-rotation-card"
      actions={
        <div className="flex flex-wrap items-center gap-2">
          <StatusBadge tone={evidenceBadge.tone}>{evidenceBadge.label}</StatusBadge>
          {trendOk === true && !p3IsDefensive ? (
            <StatusBadge tone="pos">SPY &gt; 200DMA · 行业进攻</StatusBadge>
          ) : trendOk === true && p3IsDefensive ? (
            <StatusBadge tone="warn">
              SPY &gt; 200DMA · 影子防守{p3?.defensive_asset ? ` ${p3.defensive_asset}` : ''}
            </StatusBadge>
          ) : trendOk === false ? (
            <StatusBadge tone="warn">
              SPY &lt; 200DMA · 防守 {p3?.defensive_asset ?? 'IEF/SHY'}
            </StatusBadge>
          ) : (
            <StatusBadge tone="neutral">SPY 200DMA 数据不足</StatusBadge>
          )}
          <Link
            to="/market?tab=sectors"
            data-testid="jump-sectors-rrg-link"
            className="inline-flex h-7 items-center gap-1 rounded-full border border-border bg-surface px-2.5 text-xs font-medium text-info transition-colors hover:border-info/45 hover:bg-info/[0.08] whitespace-nowrap"
          >
            <TrendingUp className="h-3.5 w-3.5" aria-hidden="true" />
            <span>RRG v2 轮动图</span>
            <ArrowRight className="h-3 w-3" aria-hidden="true" />
          </Link>
        </div>
      }
      getContext={() => ({
        spy_above_200dma: trendOk ?? null,
        defensive_asset: p3?.defensive_asset ?? null,
        defensive_weight: p3?.defensive_weight ?? null,
        cash_weight: p3?.cash_weight ?? null,
        held_count: statusCounts.held,
        entering_count: statusCounts.entering,
      })}
    >
      {!p3 || p3.status === 'insufficient_data' || allItems.length === 0 ? (
        <div className="tb-porcelain px-4 py-6 text-center text-xs text-muted">
          暂无周度 11 SPDR 双动量轮动数据（需要 11 只官方行业 ETF 及 SPY/IEF/SHY 连续历史）。
        </div>
      ) : (
        <div className="flex flex-col gap-3">
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-secondary tabular-nums">
            <span data-testid="p3-derived-summary">{derivedP3Summary}</span>
            <div className="flex flex-wrap items-center gap-2 font-mono text-muted">
              {isNum(p3.spy_close) && isNum(p3.spy_sma200) && (
                <span>SPY {fmtPrice(p3.spy_close)} / 200DMA {fmtPrice(p3.spy_sma200)}</span>
              )}
              {isNum(p3.cash_weight) && <span>现金 {fmtRatioPct(p3.cash_weight, 1)}</span>}
            </div>
          </div>

          {trendOk === false && p3.defensive_asset && isNum(p3.defensive_weight) && p3.defensive_weight > 0 && (
            <div className="tb-porcelain flex flex-wrap items-center justify-between gap-2 border-l-2 border-l-warn px-4 py-2.5 text-xs">
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => onOpenSymbol(p3.defensive_asset!)}
                  className="rounded border border-border-strong bg-surface px-1.5 py-0.5 font-mono font-semibold text-primary hover:border-info/50 hover:text-info"
                >
                  {p3.defensive_asset}
                </button>
                <span className="text-secondary">{SPDR_LABEL_ZH[p3.defensive_asset] ?? '防御资产'}</span>
                <StatusBadge tone="warn">趋势防守配置</StatusBadge>
              </div>
              <span className="font-mono font-semibold text-primary">
                配置权重 {fmtRatioPct(p3.defensive_weight, 1)}
              </span>
            </div>
          )}

          {activeRows.length > 0 && (
            <div className="tb-porcelain overflow-x-auto">
              <table className="w-full border-collapse text-table tabular-nums">
                <thead className="bg-elevated text-xs text-secondary">
                  <tr className="border-b border-border">
                    <th className="h-9 px-3 text-left font-medium">标的 / 状态</th>
                    <th className="h-9 px-3 text-right font-medium">综合排名</th>
                    <th className="h-9 px-3 text-right font-medium">策略权重</th>
                    <th className="h-9 px-3 text-right font-medium">预算分配</th>
                    <th className="h-9 px-3 text-right font-medium">较上周变动</th>
                    <th className="h-9 px-3 text-right font-medium">ATR20 参考止损</th>
                  </tr>
                </thead>
                <tbody>
                  {activeRows.map((item) => {
                    const statusKey = normalizeP3OverlayStatus(item.status)
                    const statusMeta = statusKey ? P3_STATUS_META[statusKey] : null
                    const deltaPpRaw = item.delta_sleeve_weight_1w * 100
                    const deltaPp = Math.abs(deltaPpRaw) < 0.05 ? 0 : deltaPpRaw
                    const stopDistPct =
                      isNum(item.atr20_stop_ref) && isNum(item.close) && item.close > 0
                        ? ((item.atr20_stop_ref - item.close) / item.close) * 100
                        : null
                    return (
                      <tr
                        key={item.symbol}
                        data-testid={`p3-holding-row-${item.symbol}`}
                        className="h-10 border-b border-border last:border-b-0 transition-colors hover:bg-hover/60"
                      >
                        <td className="px-3 py-2 whitespace-nowrap">
                          <div className="flex items-center gap-2">
                            <button
                              type="button"
                              onClick={() => onOpenSymbol(item.symbol)}
                              className="rounded border border-border-strong bg-surface px-1.5 py-0.5 font-mono text-xs font-semibold text-primary hover:border-info/50 hover:text-info"
                            >
                              {item.symbol}
                            </button>
                            <span className="text-secondary">{SPDR_LABEL_ZH[item.symbol] ?? ''}</span>
                            {statusMeta && (
                              <StatusBadge tone={statusMeta.tone}>{statusMeta.label}</StatusBadge>
                            )}
                          </div>
                        </td>
                        <td className="px-3 py-2 text-right font-mono text-secondary">
                          {isNum(item.rank) ? `#${item.rank}` : '—'}
                        </td>
                        <td className="px-3 py-2 text-right font-mono font-medium text-primary">
                          {fmtRatioPct(item.sleeve_weight, 1)}
                        </td>
                        <td className="px-3 py-2 text-right font-mono text-info">
                          {fmtRatioPct(item.allocated_weight, 1)}
                        </td>
                        <td
                          className={cn(
                            'px-3 py-2 text-right font-mono',
                            deltaPp > 0.05 ? 'text-pos' : deltaPp < -0.05 ? 'text-neg' : 'text-secondary',
                          )}
                        >
                          {`${deltaPp > 0 ? '+' : ''}${deltaPp.toFixed(1)} pp`}
                        </td>
                        <td className="px-3 py-2 text-right font-mono text-secondary whitespace-nowrap">
                          {isNum(item.atr20_stop_ref) ? (
                            <span>
                              {fmtPrice(item.atr20_stop_ref)}
                              {stopDistPct !== null && (
                                <span className="ml-1.5 text-xs text-muted">
                                  ({fmtPct(stopDistPct, 1, true)})
                                </span>
                              )}
                            </span>
                          ) : (
                            <span className="text-muted">—</span>
                          )}
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
    </ModuleCard>
  )
}

function ProductionAlertLogCard({
  items,
  asOf,
}: {
  items: ProductionAlertLogItemModel[]
  asOf: string | null
}) {
  const [filter, setFilter] = useState<AlertFilterKey>('all')
  const [expanded, setExpanded] = useState(false)

  const filtered = filter === 'all' ? items : items.filter((entry) => entry.source === filter)
  const visible = expanded ? filtered : filtered.slice(0, 12)
  const hasMore = filtered.length > 12

  return (
    <ModuleCard
      moduleId="quant:production-alert-log"
      kind="production_alert_log"
      title="统一生产信号日志"
      subtitle="P1 状态切换 / P2 换档 / P3 再平衡 / 事件注释（倒序）"
      asOf={asOf}
      route="/quant"
      testId="production-alert-log-card"
      actions={
        <Segmented
          ariaLabel="筛选生产信号日志来源"
          size="xs"
          value={filter}
          options={ALERT_FILTER_OPTIONS}
          onChange={(next) => {
            setFilter(next)
            setExpanded(false)
          }}
        />
      }
      getContext={() => ({
        item_count: items.length,
        filter,
        latest_date: items[0]?.date ?? null,
        top_entries: visible
          .slice(0, 5)
          .map((e) => `${e.date} [${e.source}] ${e.symbol ? `${e.symbol} ` : ''}${e.title}`)
          .join(' | '),
      })}
    >
      {filtered.length === 0 ? (
        <div className="tb-porcelain px-4 py-6 text-center text-xs text-muted">
          {items.length === 0 ? '暂无近期生产信号切换或事件注释记录。' : '当前筛选下无信号日志记录。'}
        </div>
      ) : (
        <div className="tb-porcelain overflow-hidden">
          <ul className="divide-y divide-border text-xs">
            {visible.map((entry, idx) => {
              const sMeta = ALERT_SOURCE_META[entry.source] ?? { label: entry.source, tone: 'neutral' as const }
              const isAdvisory = entry.source === 'event_washout'
              return (
                <li
                  key={`${entry.date}-${entry.source}-${entry.symbol ?? ''}-${idx}`}
                  className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 px-4 py-2.5"
                >
                  <div className="flex min-w-0 flex-1 flex-wrap items-center gap-2">
                    <span className="font-mono text-muted tabular-nums whitespace-nowrap">{entry.date}</span>
                    <StatusBadge tone={sMeta.tone} className="px-1.5 py-0">{sMeta.label}</StatusBadge>
                    {entry.symbol && (
                      <span className="rounded border border-border bg-surface px-1.5 py-0 font-mono text-primary">
                        {entry.symbol}
                      </span>
                    )}
                    <span className="font-medium text-primary">{entry.title}</span>
                    {entry.detail && <span className="text-secondary">{entry.detail}</span>}
                  </div>
                  <div className="flex shrink-0 items-center gap-1.5">
                    {isAdvisory ? (
                      <StatusBadge tone="neutral" className="px-1.5 py-0">仅作参考</StatusBadge>
                    ) : (
                      <StatusBadge tone={severityTone(entry.severity)} className="px-1.5 py-0">
                        {entry.severity === 'red' ? '降风险' : entry.severity === 'caution' ? '警示' : '变更'}
                      </StatusBadge>
                    )}
                  </div>
                </li>
              )
            })}
          </ul>
          {hasMore && (
            <button
              type="button"
              onClick={() => setExpanded((v) => !v)}
              className="flex w-full items-center justify-center border-t border-border bg-elevated/60 px-4 py-2 text-xs font-medium text-info hover:bg-hover"
            >
              {expanded ? '收起日志' : `展开全部 ${filtered.length} 条记录`}
            </button>
          )}
        </div>
      )}
    </ModuleCard>
  )
}
