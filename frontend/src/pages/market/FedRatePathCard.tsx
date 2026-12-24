import type { FedRatePathModel } from '@/api/queries'
import { ModuleCard } from '@/components/ModuleCard'
import { StatusBadge, type StatusBadgeTone } from '@/components/Primitives'
import { cn } from '@/lib/utils'
import { isNum } from './marketFormat'

const HOLD_BAND_BP = 12.5

const DEFAULT_SOURCE_META: { label: string; tone: StatusBadgeTone } = { label: '暂无定价源', tone: 'neutral' }
const PRICING_SOURCE_META: Record<string, { label: string; tone: StatusBadgeTone }> = {
  zq_futures: { label: 'ZQ 期货隐含', tone: 'info' },
  ust_curve_fallback: { label: '美债短端估算', tone: 'warn' },
  unavailable: DEFAULT_SOURCE_META,
}

function fmtRate(v: number | null | undefined, digits = 2): string {
  return isNum(v) ? `${v.toFixed(digits)}%` : '—'
}

function fmtSignedBp(v: number | null | undefined): string {
  if (!isNum(v)) return '—'
  const rounded = Math.round(v)
  if (rounded === 0) return '0bp'
  return `${rounded > 0 ? '+' : ''}${rounded}bp`
}

function fmtTargetRange(lower: number | null | undefined, upper: number | null | undefined): string {
  if (isNum(lower) && isNum(upper)) return `${lower.toFixed(2)}–${upper.toFixed(2)}%`
  if (isNum(lower)) return `${lower.toFixed(2)}%`
  if (isNum(upper)) return `${upper.toFixed(2)}%`
  return '—'
}

function fmtPriced12m(bp: number | null | undefined, steps: number | null | undefined): {
  label: string
  tone: StatusBadgeTone
  cls: string
} {
  if (!isNum(bp)) return { label: '暂无 12M 定价样本', tone: 'neutral', cls: 'text-muted' }
  const absBp = Math.abs(bp)
  const stepText = isNum(steps) ? ` · ${Math.abs(steps).toFixed(1)}×25bp` : ''
  if (absBp < HOLD_BAND_BP) {
    return { label: `基本持平 (${fmtSignedBp(-bp)})`, tone: 'neutral', cls: 'text-primary' }
  }
  if (bp > 0) {
    return { label: `隐含降息 ${absBp.toFixed(0)}bp${stepText}`, tone: 'pos', cls: 'text-pos' }
  }
  return { label: `隐含加息 ${absBp.toFixed(0)}bp${stepText}`, tone: 'warn', cls: 'text-warn' }
}

/**
 * Compact 1-line implied federal funds rate path (v17 /max):
 * Shows Policy Range -> Next/3M -> 6M -> 12M + honest pricing source badge.
 * Removes fake linear-interpolated 25bp bucket bar chart & oversized matrix.
 */
export function FedRatePathCard({ fedRatePath }: { fedRatePath?: FedRatePathModel | null }) {
  const horizons = fedRatePath?.horizon_distributions ?? []
  const hNext =
    horizons.find((h) => h.horizon_key === '1m') ??
    horizons.find((h) => h.horizon_key === '3m') ??
    horizons[0] ??
    null
  const h6m = horizons.find((h) => h.horizon_key === '6m') ?? null
  const h12m = horizons.find((h) => h.horizon_key === '12m') ?? null

  const pricingSource = fedRatePath?.pricing_source ?? 'unavailable'
  const sourceMeta = PRICING_SOURCE_META[pricingSource] ?? DEFAULT_SOURCE_META
  const policyMid = fedRatePath?.target_mid ?? fedRatePath?.baseline_rate ?? null
  const nextRate = hNext?.implied_rate ?? fedRatePath?.curve_nodes?.find((n) => n.key === 'UST_3M')?.rate ?? null
  const nextDeltaBp =
    hNext?.delta_vs_current_bp ??
    (isNum(nextRate) && isNum(policyMid) ? (nextRate - policyMid) * 100 : null)
  const r6m = h6m?.implied_rate ?? fedRatePath?.terminal_6m_rate ?? null
  const d6mBp =
    h6m?.delta_vs_current_bp ??
    (isNum(r6m) && isNum(policyMid) ? (r6m - policyMid) * 100 : null)
  const r12m = h12m?.implied_rate ?? fedRatePath?.terminal_12m_rate ?? null
  const d12mBp =
    isNum(fedRatePath?.priced_cuts_12m_bp)
      ? -fedRatePath!.priced_cuts_12m_bp!
      : h12m?.delta_vs_current_bp ??
        (isNum(r12m) && isNum(policyMid) ? (r12m - policyMid) * 100 : null)

  const hasAnyNumeric = Boolean(
    fedRatePath &&
      (isNum(fedRatePath.target_lower) ||
        isNum(fedRatePath.target_upper) ||
        isNum(policyMid) ||
        isNum(nextRate) ||
        isNum(r6m) ||
        isNum(r12m) ||
        isNum(fedRatePath.priced_cuts_12m_bp)),
  )

  const priced = fmtPriced12m(fedRatePath?.priced_cuts_12m_bp, fedRatePath?.priced_cuts_12m_steps)
  const sourceNote = fedRatePath?.pricing_source_note_zh?.trim() || ''

  return (
    <ModuleCard
      moduleId="market:fed-rate-path"
      kind="fed_rate_path"
      title="隐含利率路径"
      subtitle={fedRatePath?.as_of ? `截至 ${fedRatePath.as_of}` : '暂未同步'}
      asOf={fedRatePath?.as_of ?? null}
      route="/market"
      testId="fed-rate-path-card"
      getContext={() => ({
        pricing_source: sourceMeta.label,
        policy_mid: isNum(policyMid) ? Number(policyMid.toFixed(2)) : null,
        next_rate: isNum(nextRate) ? Number(nextRate.toFixed(2)) : null,
        r6m: isNum(r6m) ? Number(r6m.toFixed(2)) : null,
        r12m: isNum(r12m) ? Number(r12m.toFixed(2)) : null,
        priced_12m: priced.label,
      })}
      actions={
        <div className="flex flex-wrap items-center gap-2">
          {hasAnyNumeric && <StatusBadge tone={sourceMeta.tone}>{sourceMeta.label}</StatusBadge>}
          {hasAnyNumeric && isNum(fedRatePath?.priced_cuts_12m_bp) && (
            <StatusBadge tone={priced.tone}>{priced.label}</StatusBadge>
          )}
        </div>
      }
    >
      {!hasAnyNumeric ? (
        <p className="text-xs text-muted">
          {sourceNote || '暂无联邦基金利率与隐含远期定价数据，待宏观数据同步后展示。'}
        </p>
      ) : (
        <div className="flex flex-col gap-2.5">
          <div
            data-testid="fed-rate-path-line"
            className="tb-porcelain flex flex-wrap items-center gap-x-5 gap-y-2 px-4 py-3 text-xs tabular-nums"
          >
            <div className="flex items-baseline gap-2 whitespace-nowrap">
              <span className="text-muted">当前政策</span>
              <strong className="font-mono text-sm font-semibold text-primary">
                {isNum(fedRatePath?.target_lower) || isNum(fedRatePath?.target_upper)
                  ? fmtTargetRange(fedRatePath?.target_lower, fedRatePath?.target_upper)
                  : fmtRate(policyMid)}
              </strong>
              {isNum(fedRatePath?.effr) && (
                <span className="font-mono text-muted">EFFR {fmtRate(fedRatePath?.effr)}</span>
              )}
            </div>

            <span aria-hidden="true" className="hidden h-4 w-px bg-border sm:inline-block" />

            <div className="flex items-baseline gap-2 whitespace-nowrap">
              <span className="text-muted">{hNext?.horizon_key === '1m' ? '下次' : '近期 (3M)'}</span>
              <strong className="font-mono text-sm font-semibold text-primary">{fmtRate(nextRate)}</strong>
              {isNum(nextDeltaBp) && (
                <span className={cn('font-mono', nextDeltaBp < 0 ? 'text-pos' : nextDeltaBp > 0 ? 'text-warn' : 'text-muted')}>
                  {fmtSignedBp(nextDeltaBp)}
                </span>
              )}
            </div>

            <span aria-hidden="true" className="hidden h-4 w-px bg-border sm:inline-block" />

            <div className="flex items-baseline gap-2 whitespace-nowrap">
              <span className="text-muted">6M</span>
              <strong className="font-mono text-sm font-semibold text-primary">{fmtRate(r6m)}</strong>
              {isNum(d6mBp) && (
                <span className={cn('font-mono', d6mBp < 0 ? 'text-pos' : d6mBp > 0 ? 'text-warn' : 'text-muted')}>
                  {fmtSignedBp(d6mBp)}
                </span>
              )}
            </div>

            <span aria-hidden="true" className="hidden h-4 w-px bg-border sm:inline-block" />

            <div className="flex items-baseline gap-2 whitespace-nowrap">
              <span className="text-muted">12M</span>
              <strong className="font-mono text-sm font-semibold text-primary">{fmtRate(r12m)}</strong>
              {isNum(fedRatePath?.priced_cuts_12m_bp) && isNum(d12mBp) ? (
                <span className={cn('font-mono font-medium', priced.cls)}>{fmtSignedBp(d12mBp)}</span>
              ) : (
                <span className="text-muted">暂无 12M 定价样本</span>
              )}
            </div>
          </div>

          {sourceNote && (
            <p
              data-testid="fed-pricing-source-note"
              data-pricing-source={pricingSource}
              className="text-xs text-muted"
            >
              {sourceNote}
            </p>
          )}
        </div>
      )}
    </ModuleCard>
  )
}
