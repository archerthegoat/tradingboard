import {
  type CombineCorrelationMatrix,
  type CombineDiversificationSummary,
  type CombinePortfolioMetrics,
  type CombineStrategyIdentity,
  type ResearchInboxCardMetrics,
  type ResearchInboxDaySummary,
  type ResearchInboxPromoteCard,
  researchInboxQuery,
  type ResearchInboxResponse,
  type StrategyCombineRebalance,
  type StrategyCombineResponse,
  type StrategyCombineWeighting,
  strategyCombineQuery,
} from '@/api/queries'
import type { components } from '@/api/schema'
import { type EnrichedStrategyRow, formatFailReason } from './quantHelpers'

// ---------------------------------------------------------------------------
// Generated v8.0 OpenAPI Contract Re-Exports (Events, MC Preview, Combiner, Inbox)
// ---------------------------------------------------------------------------

type S<K extends keyof components['schemas']> = components['schemas'][K]

export type EnrichedEventsListResponse = S<'EnrichedEventsListResponse'>
export type EnrichedEventRecordModel = S<'EnrichedEventRecordModel'>
export type EnrichedEventTimelineResponse = S<'EnrichedEventTimelineResponse'>
export type EventConditionSeriesModel = S<'EventConditionSeriesModel'>
export type EventConditionThresholdModel = S<'EventConditionThresholdModel'>
export type EpisodeForwardPathModel = S<'EpisodeForwardPathModel'>
export type EventLineageRefModel = S<'EventLineageRefModel'>
export type StrategyLineageEventRefModel = S<'StrategyLineageEventRefModel'>
export type MonteCarloPreviewResponse = S<'MonteCarloPreviewResponse'>
export type RealizedComparisonCurveModel = S<'RealizedComparisonCurveModel'>
export type SchemaSimulationRunItem = S<'SimulationRunItem'>

export type CombinerWeighting = StrategyCombineWeighting
export type CombinerRebalance = StrategyCombineRebalance
export type CombinerStrategyRef = CombineStrategyIdentity
export type CombinerMetrics = CombinePortfolioMetrics
export type CombinerCorrelationMatrix = CombineCorrelationMatrix
export type CombinerDiversification = CombineDiversificationSummary
export type { StrategyCombineResponse }
export const strategiesCombineQuery = strategyCombineQuery

export type ResearchInboxDay = ResearchInboxDaySummary
export type ResearchInboxMetrics = ResearchInboxCardMetrics
export type { ResearchInboxPromoteCard, ResearchInboxResponse }
export { researchInboxQuery }

// ---------------------------------------------------------------------------
// Defensive Formatting & 3-Swimlane Classification Helpers
// ---------------------------------------------------------------------------

export type StrategySwimlane = 'live' | 'ready' | 'research'

export function classifyStrategySwimlane(row: EnrichedStrategyRow): StrategySwimlane {
  if (row.rec.status === 'promoted') return 'live'
  if (
    row.rec.promote_eligible ||
    row.rec.promotable_trial_id != null ||
    row.latestVerdict === 'pass_dev' ||
    row.latestVerdict === 'promotable'
  ) {
    return 'ready'
  }
  return 'research'
}

const RESEARCH_BLOCK_FALLBACKS: Record<string, string> = {
  untested_draft: '待运行样本内探索',
  other_research: '其他研究池 / 待复检',
  fail_dev: '样本内门控未达标',
  fail_fdr: '多重检验 FDR 未通过',
  fail_oos: '样本外校验未通过',
}

export function extractPrimaryBlockCode(row: EnrichedStrategyRow): string {
  if (row.rec.promote_block_code && row.rec.promote_block_code.trim()) {
    return row.rec.promote_block_code.trim()
  }
  if (row.report?.fail_reasons && row.report.fail_reasons.length > 0) {
    return row.report.fail_reasons[0]!
  }
  if (row.latestVerdict === 'fail_fdr' || row.latestVerdict === 'fail_dev' || row.latestVerdict === 'fail_oos') {
    return row.latestVerdict
  }
  if (row.rec.status === 'draft') return 'untested_draft'
  return 'other_research'
}

export function formatResearchBlockGroupLabel(blockCode: string): string {
  if (blockCode in RESEARCH_BLOCK_FALLBACKS) return RESEARCH_BLOCK_FALLBACKS[blockCode]!
  return formatFailReason(blockCode)
}

export function formatCriticLines(critic: ResearchInboxPromoteCard['critic']): string[] {
  if (!critic) return []
  if (typeof critic === 'string') {
    return critic
      .split(/\n+/)
      .map((s) => s.trim())
      .filter(Boolean)
  }
  if (Array.isArray(critic)) {
    return critic.filter((s): s is string => typeof s === 'string' && s.trim().length > 0).map((s) => s.trim())
  }
  if (typeof critic === 'object') {
    const out: string[] = []
    const preferredKeys = ['verdict', 'summary', 'headline', 'rationale', 'risks', 'concerns', 'notes', 'memo']
    const obj = critic as Record<string, unknown>
    const seen = new Set<string>()
    for (const k of [...preferredKeys, ...Object.keys(obj)]) {
      if (seen.has(k) || !(k in obj)) continue
      seen.add(k)
      const val = obj[k]
      if (typeof val === 'string' && val.trim()) {
        out.push(val.trim())
      } else if (Array.isArray(val)) {
        for (const item of val) {
          if (typeof item === 'string' && item.trim()) out.push(item.trim())
        }
      }
    }
    return out.slice(0, 4)
  }
  return []
}

export function normalizeCombinerWeights(
  rawWeights: Record<string, number> | null | undefined,
  rawCashWeight: number | null | undefined,
): { entries: Array<{ symbol: string; weight: number }>; cashWeight: number | null } {
  const valid = Object.entries(rawWeights ?? {}).filter(
    ([sym, v]) => sym.trim().length > 0 && typeof v === 'number' && Number.isFinite(v) && v > 0,
  )
  const rawCash =
    typeof rawCashWeight === 'number' && Number.isFinite(rawCashWeight) && rawCashWeight >= 0 ? rawCashWeight : null
  const maxVal = Math.max(0, ...valid.map(([, v]) => v), rawCash ?? 0)
  const scale = maxVal > 1.01 ? 0.01 : 1
  return {
    entries: valid
      .map(([sym, v]) => ({ symbol: sym.trim().toUpperCase(), weight: Math.max(0, v * scale) }))
      .filter((e) => e.weight > 0.0005)
      .sort((a, b) => b.weight - a.weight || a.symbol.localeCompare(b.symbol)),
    cashWeight: rawCash != null ? Math.max(0, Math.min(1, rawCash * scale)) : null,
  }
}

export function summarizeInboxDayCounts(counts: Record<string, unknown> | null | undefined): string {
  if (!counts) return ''
  const entries = Object.entries(counts).filter(([, v]) => typeof v === 'number' && Number.isFinite(v))
  if (entries.length === 0) return ''
  const labelMap: Record<string, string> = {
    explored: '探索',
    total: '总计',
    pass_dev: 'Dev通过',
    promote_ready: '待解封',
    promotable: '可晋升',
    failed: '淘汰',
    rejected: '驳回',
  }
  return entries
    .slice(0, 3)
    .map(([k, v]) => `${labelMap[k] ?? k} ${v}`)
    .join(' · ')
}
