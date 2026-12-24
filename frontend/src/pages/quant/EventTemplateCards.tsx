import { Activity, FilePlus2, FlaskConical, Loader2, ShieldAlert } from 'lucide-react'
import { useMemo, useRef, useState } from 'react'
import type { CatalogItem } from '@/api/queries'
import {
  proposeSidecarAction,
  type SidecarActionProposal,
  SidecarApiError,
} from '@/api/sidecar'
import { type AiActionCardResolution, AiActionConfirmCard } from '@/components/AiActionConfirmCard'
import { StatusBadge } from '@/components/Primitives'

type EventTemplateSpec = {
  key: string
  name: string
  rationale: string
  conditions: Array<{
    kind: 'percentile' | 'change' | 'drawdown_from_high' | 'value'
    reading: string
    op: 'gt' | 'ge' | 'lt' | 'le'
    threshold: number
    window?: number
    change_mode: 'pct' | 'diff'
  }>
  gate: {
    metric: 'return' | 'drawdown'
    direction: 'better' | 'worse'
    primary_horizon: number
    min_samples: number
    min_spread_pp: number
    min_independent_episodes: number
  }
  prompt_active: string
  prompt_inactive: string
  control_mode: 'non_triggered'
  invalidation_conditions: string[]
  target_symbol: string
  category: 'volatility_tail' | 'credit_liquidity' | 'macro_valuation'
}

type EventTemplateDef = {
  id: string
  title: string
  summary: string
  formulaLabel: string
  hypothesisFamily: string
  requiredSeriesKeys: readonly string[]
  spec: EventTemplateSpec
}

const SYNTHETIC_EVENT_TEMPLATES: readonly EventTemplateDef[] = [
  {
    id: 'vix-term-backwardation',
    title: '波动期限倒挂预警',
    summary: '当 VIX/VIX3M ≥ 1.00 时识别短期恐慌溢价抬升，仅用于观察历史回撤分布。',
    formulaLabel: 'VIX_RATIO ≥ 1.00',
    hypothesisFamily: 'tpl_volatility_tail',
    requiredSeriesKeys: ['VIX_RATIO'],
    spec: {
      key: 'tpl_vix_term_backwardation',
      name: '波动期限倒挂预警',
      rationale: '合成开源模板：VIX 与 VIX3M 期限结构倒挂常伴随短期风险溢价上升与指数回撤放大。',
      conditions: [
        {
          kind: 'value',
          reading: 'VIX_RATIO',
          op: 'ge',
          threshold: 1.0,
          change_mode: 'pct',
        },
      ],
      gate: {
        metric: 'drawdown',
        direction: 'worse',
        primary_horizon: 63,
        min_samples: 100,
        min_spread_pp: 1.5,
        min_independent_episodes: 4,
      },
      prompt_active: '波动期限结构倒挂（VIX/VIX3M ≥ 1.00），注意短期尾部波动风险。',
      prompt_inactive: '波动期限结构处于常态升水（VIX/VIX3M < 1.00）。',
      control_mode: 'non_triggered',
      invalidation_conditions: ['VIX_RATIO 连续回落至 0.95 以下'],
      target_symbol: 'SPX',
      category: 'volatility_tail',
    },
  },
  {
    id: 'hy-oas-widening',
    title: '信用利差走阔预警',
    summary: '当 HY_OAS 处于过去 252 日 ≥80% 分位时提示高收益信用利差走阔压力。',
    formulaLabel: 'HY_OAS 252D 分位 ≥ 80%',
    hypothesisFamily: 'tpl_credit_liquidity',
    requiredSeriesKeys: ['HY_OAS'],
    spec: {
      key: 'tpl_hy_oas_widening',
      name: '信用利差走阔预警',
      rationale: '合成开源模板：高收益债信用利差位于近一年高位分位时，往往折射流动性与违约预期收紧。',
      conditions: [
        {
          kind: 'percentile',
          reading: 'HY_OAS',
          op: 'ge',
          threshold: 80,
          window: 252,
          change_mode: 'pct',
        },
      ],
      gate: {
        metric: 'drawdown',
        direction: 'worse',
        primary_horizon: 63,
        min_samples: 100,
        min_spread_pp: 1.5,
        min_independent_episodes: 4,
      },
      prompt_active: '高收益信用利差位于 252 日高位分位（≥ 80%），关注信用收紧压力。',
      prompt_inactive: '高收益信用利差处于历史常态分位区间。',
      control_mode: 'non_triggered',
      invalidation_conditions: ['HY_OAS 252 日分位回落至 60% 以下'],
      target_symbol: 'SPX',
      category: 'credit_liquidity',
    },
  },
  {
    id: 'spx-drawdown-break',
    title: '趋势破位风险',
    summary: '当 SPX 较过去 63 日高点回撤 ≤ -8% 时标识短期趋势走弱状态。',
    formulaLabel: 'SPX 63D 回撤 ≤ -8%',
    hypothesisFamily: 'tpl_trend_drawdown',
    requiredSeriesKeys: ['SPX'],
    spec: {
      key: 'tpl_spx_drawdown_break',
      name: '趋势破位风险',
      rationale: '合成开源模板：标普 500 自近季高点回撤达到 8% 以上时，检验后续 63 日回撤延续与尾部风险。',
      conditions: [
        {
          kind: 'drawdown_from_high',
          reading: 'SPX',
          op: 'le',
          threshold: -8,
          window: 63,
          change_mode: 'pct',
        },
      ],
      gate: {
        metric: 'drawdown',
        direction: 'worse',
        primary_horizon: 63,
        min_samples: 100,
        min_spread_pp: 1.5,
        min_independent_episodes: 4,
      },
      prompt_active: '标普 500 较 63 日高点回撤达到 8% 或以上，提示短期趋势破位风险。',
      prompt_inactive: '标普 500 处于近 63 日高点 8% 回撤以内。',
      control_mode: 'non_triggered',
      invalidation_conditions: ['SPX 重新收回 63 日高点 3% 以内'],
      target_symbol: 'SPX',
      category: 'volatility_tail',
    },
  },
]

/**
 * 3 Synthetic Open-Source Risk Warning Pattern Template Cards (`EventTemplateCards`):
 * - Strictly validated against live `/api/events` `catalog` keys (`kind === 'series'`).
 * - Labeled `Dev-only · 非交易执行 · 写入不可篡改账本`.
 * - Click calls 0-LLM `proposeSidecarAction('propose_strategy_or_event_explore', ...)` and renders
 *   inline `<AiActionConfirmCard />` including mandatory rose `ledger_warning` on `explore`.
 */
export function EventTemplateCards({ catalog }: { catalog: readonly CatalogItem[] }) {
  const seriesKeySet = useMemo(
    () => new Set(catalog.filter((c) => c.kind === 'series').map((c) => c.key)),
    [catalog],
  )

  const [pendingKey, setPendingKey] = useState<string | null>(null)
  const [proposal, setProposal] = useState<SidecarActionProposal | null>(null)
  const [errorMessage, setErrorMessage] = useState<string | null>(null)
  const reqSeqRef = useRef(0)

  const handlePropose = async (tpl: EventTemplateDef, action: 'explore' | 'create') => {
    const missingKeys = tpl.requiredSeriesKeys.filter((k) => !seriesKeySet.has(k))
    if (missingKeys.length > 0) {
      setErrorMessage(`当前目录缺少必需读数：${missingKeys.join(', ')}`)
      return
    }

    const busyKey = `${tpl.id}-${action}`
    const seq = reqSeqRef.current + 1
    reqSeqRef.current = seq
    setPendingKey(busyKey)
    setErrorMessage(null)
    setProposal(null)

    const args: Record<string, unknown> =
      action === 'explore'
        ? {
            kind: 'event',
            action: 'explore',
            spec: tpl.spec,
            hypothesis_family: tpl.hypothesisFamily,
          }
        : {
            kind: 'event',
            action: 'create',
            spec: tpl.spec,
          }

    try {
      const created = await proposeSidecarAction('propose_strategy_or_event_explore', args)
      if (reqSeqRef.current !== seq) return
      setProposal(created)
    } catch (err) {
      if (reqSeqRef.current !== seq) return
      const detail =
        err instanceof SidecarApiError
          ? err.detail
          : err instanceof Error
            ? err.message
            : '生成事件模板提案失败，请确认 Sidecar 服务在线'
      setErrorMessage(detail)
    } finally {
      if (reqSeqRef.current === seq) {
        setPendingKey(null)
      }
    }
  }

  const handleResolved = (update: AiActionCardResolution) => {
    setProposal((prev) => {
      if (!prev || prev.proposal_id !== update.proposalId) return prev
      if (update.status === 'cancelled' || update.status === 'expired') {
        return { ...prev, status: update.status as SidecarActionProposal['status'] }
      }
      if (update.status === 'confirmed' || update.status === 'job_succeeded') {
        return { ...prev, status: 'confirmed' }
      }
      return prev
    })
  }

  return (
    <section
      aria-label="合成风险预警 Pattern 模板库"
      data-testid="event-template-cards"
      className="tb-plate flex flex-col gap-3.5 p-4 text-xs"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <Activity className="h-4 w-4 text-neg" aria-hidden="true" />
          <h3 className="text-table font-semibold text-primary">风险预警 Pattern 模板试验（合成开源）</h3>
          <StatusBadge tone="neg">
            <ShieldAlert className="h-3 w-3" aria-hidden="true" />
            <span>Dev-only · 非交易执行 · 写入不可篡改账本</span>
          </StatusBadge>
        </div>
        <span className="text-xs text-muted">严格校验当前 /api/events 实时目录读数</span>
      </div>

      <div className="grid gap-3 lg:grid-cols-3">
        {SYNTHETIC_EVENT_TEMPLATES.map((tpl) => {
          const missingKeys = tpl.requiredSeriesKeys.filter((k) => !seriesKeySet.has(k))
          const isValid = missingKeys.length === 0
          const exploreBusy = pendingKey === `${tpl.id}-explore`
          const createBusy = pendingKey === `${tpl.id}-create`
          return (
            <article
              key={tpl.id}
              data-testid={`event-template-card-${tpl.id}`}
              data-catalog-valid={isValid ? 'true' : 'false'}
              className="tb-porcelain flex flex-col justify-between gap-3 p-3.5"
            >
              <div className="flex flex-col gap-1.5">
                <div className="flex flex-wrap items-center justify-between gap-1.5">
                  <h4 className="text-table font-semibold text-primary">{tpl.title}</h4>
                  <StatusBadge tone="neutral">{tpl.spec.target_symbol}</StatusBadge>
                </div>
                <p className="leading-relaxed text-secondary">{tpl.summary}</p>
                <div className="flex flex-wrap items-center gap-1.5 font-mono text-xs">
                  <span className="rounded border border-border bg-elevated px-2 py-0.5 text-primary">
                    {tpl.formulaLabel}
                  </span>
                  <span className="text-muted">Dev-only · 非交易执行 · 写入不可篡改账本</span>
                </div>
                {!isValid && (
                  <p role="alert" className="text-xs text-warn">
                    当前目录缺少读数：{missingKeys.join(', ')}
                  </p>
                )}
              </div>

              <div className="flex flex-wrap items-center gap-2 pt-1">
                <button
                  type="button"
                  disabled={!isValid || exploreBusy || createBusy}
                  data-testid={`event-template-explore-${tpl.id}`}
                  onClick={() => void handlePropose(tpl, 'explore')}
                  className="inline-flex h-8 items-center gap-1.5 rounded-md border border-neg/35 bg-neg/[0.08] px-3 text-xs font-medium text-neg transition-colors hover:border-neg/55 hover:bg-neg/[0.14] disabled:cursor-not-allowed disabled:opacity-45"
                >
                  {exploreBusy ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                  ) : (
                    <FlaskConical className="h-3.5 w-3.5" aria-hidden="true" />
                  )}
                  <span>{exploreBusy ? '生成提案…' : '发起 Dev Explore'}</span>
                </button>
                <button
                  type="button"
                  disabled={!isValid || exploreBusy || createBusy}
                  data-testid={`event-template-create-${tpl.id}`}
                  onClick={() => void handlePropose(tpl, 'create')}
                  className="inline-flex h-8 items-center gap-1.5 rounded-md border border-border-strong bg-elevated px-3 text-xs font-medium text-secondary transition-colors hover:bg-hover hover:text-primary disabled:cursor-not-allowed disabled:opacity-45"
                >
                  {createBusy ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                  ) : (
                    <FilePlus2 className="h-3.5 w-3.5" aria-hidden="true" />
                  )}
                  <span>{createBusy ? '生成提案…' : '仅存草稿'}</span>
                </button>
              </div>
            </article>
          )
        })}
      </div>

      {errorMessage && (
        <div
          role="alert"
          data-testid="event-template-error"
          className="rounded-lg border border-neg/30 bg-neg/[0.08] px-3 py-2 text-xs text-neg"
        >
          提案生成失败：{errorMessage}
        </div>
      )}

      {proposal && (
        <div data-testid="event-template-confirm-slot" className="tb-porcelain p-2">
          <AiActionConfirmCard proposal={proposal} onResolved={handleResolved} />
        </div>
      )}
    </section>
  )
}
