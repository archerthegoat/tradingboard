import { useQuery } from '@tanstack/react-query'
import {
  ArrowRight,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  FlaskConical,
  Loader2,
  Play,
  Sparkles,
  XCircle,
} from 'lucide-react'
import { type FormEvent, Fragment, useMemo, useRef, useState } from 'react'
import { useAiWorkspace } from '@/components/AiWorkspaceContext'
import { AI_NAME } from '@/components/dshDrag'
import { Segmented, type SegmentedOption, SortHeader, StatusBadge } from '@/components/Primitives'
import { TelemetryPlate } from '@/components/TelemetryPlate'
import { cn } from '@/lib/utils'
import {
  FACTOR_FAMILY_META,
  FACTOR_FAMILY_ORDER,
  FACTOR_STATUS_META,
  type FactorFamily,
  type FactorLabItem,
  type FactorLabResponse,
  type FactorScreenParams,
  type FactorStatus,
  factorScreenQuery,
  fmtFactorNum,
  fmtFactorPct,
  formatFactorCheckLabel,
  formatFactorFailReason,
  type MathFactorScreenHorizon,
} from './factorLabContracts'
import { STRATEGY_FINAL_OOS_START } from './quantHelpers'

const DEFAULT_DEV_CUTOFF = STRATEGY_FINAL_OOS_START
const DEFAULT_WINDOW = 1500
const DEFAULT_EMBARGO = 21

const FAMILY_FILTER_OPTIONS: readonly SegmentedOption<'all' | FactorFamily>[] = [
  { value: 'all', label: '全部族类' },
  { value: 'trend', label: FACTOR_FAMILY_META.trend.label },
  { value: 'vol_regime', label: FACTOR_FAMILY_META.vol_regime.label },
  { value: 'cross_sectional', label: FACTOR_FAMILY_META.cross_sectional.label },
]

const STATUS_FILTER_OPTIONS: readonly SegmentedOption<'all' | FactorStatus>[] = [
  { value: 'all', label: '全部状态' },
  { value: 'passed', label: '通过' },
  { value: 'rejected', label: '淘汰' },
]

const SANDBOX_PRESETS: readonly {
  id: string
  family: FactorFamily
  label: string
  expression: string
  window: number
}[] = [
  {
    id: 'preset-trend',
    family: 'trend',
    label: '趋势模板',
    expression: 'ts_zscore(roc(63), 126)',
    window: 1500,
  },
  {
    id: 'preset-vol',
    family: 'vol_regime',
    label: '波动体制模板',
    expression: 'clip(-vol(21), -3, 3)',
    window: 1500,
  },
  {
    id: 'preset-cs',
    family: 'cross_sectional',
    label: '横截面强弱模板',
    expression: "cs_rank(rs(63, 'SPY'))",
    window: 1500,
  },
]

const FUNNEL_EXPLAINER = [
  '每日候选上限防止大规模暴力枚举导致的过拟合，所有因子检验严格封存在 Dev 区间且零访问样本外。',
  '本模块属离线研究，每次因子筛查均已计入 strategy-proto-v1.4 账本以诚实折减 DSR（多重检验分母）。',
  '点击任意族类胶囊可快速筛选下方榜单；仅通过 Rank IC、IC IR、换手自相关、相关性去重与 HAC Alpha 检验的因子可进入编译。',
] as const

const REGISTRY_EXPLAINER = [
  '点击任意行展开经济假设、未通过原因、表达式哈希与快捷操作。',
  '「载入沙盒试跑」会立即以只读 GET 请求重算 Stage-0 指标；若已编译为策略，可一键跳转至「策略」工作台查看完整回测。',
] as const

const SANDBOX_EXPLAINER = [
  '纯只读 Stage-0 探索沙盒：仅运行 Dev 区间截断检验（样本外零访问），不写入账本也不触碰封存样本外。',
  'IC Decay 展示 1d / 5d / 10d / 21d 前瞻窗口的 Rank IC 衰减轮廓，帮助判断信号半衰期与换手匹配度。',
] as const

function extractFactorDiscriminator(expr: string): string {
  const compact = expr.replace(/\s+/g, '')
  const nums = compact.match(/\b\d+\b/g)
  const outerOps: string[] = []
  let rest = compact
  while (true) {
    const m = rest.match(/^(-?)(cs_rank|ts_zscore|ts_rank|ts_mean|ts_std|clip|abs|sign|rank|zscore)\(/i)
    if (!m) break
    outerOps.push(`${m[1]}${m[2]!.toLowerCase()}`)
    rest = rest.slice(m[0].length)
  }
  const innerSign = rest.startsWith('-') ? '-' : ''
  const innerOps = rest.match(/\b(?:roc|vol|sma|ema|rsi|atr|rs|stddev|skew|corr)\b/gi)
  const primaryOp = innerOps?.[0]?.toLowerCase()
  if (outerOps.length > 0 && primaryOp && nums && nums.length > 0) {
    return `${outerOps.join('·')}(${innerSign}${primaryOp}(${nums.slice(0, 3).join(',')}))`
  }
  if (primaryOp && nums && nums.length > 0) {
    return `${innerSign}${primaryOp}(${nums.slice(0, 3).join(',')})`
  }
  if (nums && nums.length > 0) return `${innerSign}${nums.slice(0, 3).join(',')}d`
  return compact.slice(0, 24)
}

const IC_DECAY_HORIZONS = [1, 5, 10, 21] as const

function lookupDecayValue(
  icDecay: Record<string, number | null>,
  byHorizon: Record<string, MathFactorScreenHorizon>,
  horizon: number,
): number | null {
  const candidates = [`${horizon}d`, String(horizon)]
  for (const key of candidates) {
    const val = icDecay[key]
    if (typeof val === 'number' && Number.isFinite(val)) return val
  }
  for (const key of candidates) {
    const hVal = byHorizon[key]?.rank_ic_mean
    if (typeof hVal === 'number' && Number.isFinite(hVal)) return hVal
  }
  return null
}

function lookupHorizonDates(
  byHorizon: Record<string, MathFactorScreenHorizon>,
  horizon: number,
): number | null {
  for (const key of [`${horizon}d`, String(horizon)]) {
    const n = byHorizon[key]?.rank_ic_n_dates
    if (typeof n === 'number' && Number.isFinite(n)) return n
  }
  return null
}

type FactorSortKey = 'closest' | 'rank_ic_mean' | 'rank_ic_ir' | 'hac_alpha_t_stat' | 'lag1_autocorr' | 'max_corr_registry'

function isCorrUnreferenced(val: number | null | undefined, passedCount: number): boolean {
  return val == null || (val === 0 && passedCount === 0)
}

export function FactorLabView({
  data,
  isPending,
  isError,
  errorMessage,
  onInspectStrategy,
}: {
  data: FactorLabResponse | undefined
  isPending: boolean
  isError: boolean
  errorMessage?: string
  onInspectStrategy: (key: string, strategyId?: number | null) => void
}) {
  const { openCopilot } = useAiWorkspace()
  const exprInputRef = useRef<HTMLInputElement | null>(null)

  const [familyFilter, setFamilyFilter] = useState<'all' | FactorFamily>('all')
  const [statusFilter, setStatusFilter] = useState<'all' | FactorStatus>('all')
  const [reasonFilter, setReasonFilter] = useState<string | null>(null)
  const [sortKey, setSortKey] = useState<FactorSortKey>('closest')
  const [sortDir, setSortDir] = useState<'asc' | 'desc'>('asc')
  const [expandedHash, setExpandedHash] = useState<string | null>(null)

  // Plate 3 Sandbox local form & submitted query trigger
  const [expressionInput, setExpressionInput] = useState('')
  const [symbolsInput, setSymbolsInput] = useState('')
  const [windowInput, setWindowInput] = useState<number>(DEFAULT_WINDOW)
  const [submittedParams, setSubmittedParams] = useState<FactorScreenParams | null>(null)
  const [runSeq, setRunSeq] = useState(0)

  const screenQ = useQuery({
    ...factorScreenQuery(
      submittedParams ?? {
        expression: '',
        symbols: '',
        window: DEFAULT_WINDOW,
        embargo_sessions: DEFAULT_EMBARGO,
      },
    ),
    enabled: submittedParams !== null && submittedParams.expression.trim().length > 0,
  })

  const devCutoff = data?.dev_cutoff || DEFAULT_DEV_CUTOFF
  const maxDaily = Math.max(1, data?.max_daily_candidates ?? 64)
  const screenedToday = data?.daily_screened_count ?? 0
  const capPct = Math.min(100, Math.max(0, Math.round((screenedToday / maxDaily) * 100)))

  const familySummaries = useMemo(() => {
    const byKey = new Map((data?.by_family ?? []).map((item) => [item.family, item]))
    return FACTOR_FAMILY_ORDER.map(
      (family) => byKey.get(family) ?? { family, total: 0, passed: 0, rejected: 0 },
    )
  }, [data?.by_family])

  const allFactors = useMemo(() => data?.factors ?? [], [data?.factors])
  const passedCount = data?.passed_count ?? 0
  const duplicateFactorNames = useMemo(() => {
    const counts = new Map<string, number>()
    for (const item of allFactors) {
      counts.set(item.name, (counts.get(item.name) ?? 0) + 1)
    }
    return new Set(Array.from(counts.entries()).filter(([, c]) => c > 1).map(([n]) => n))
  }, [allFactors])

  const discriminatorByHash = useMemo(() => {
    const out = new Map<string, string>()
    const byName = new Map<string, FactorLabItem[]>()
    for (const item of allFactors) {
      if (!duplicateFactorNames.has(item.name)) continue
      const list = byName.get(item.name) ?? []
      list.push(item)
      byName.set(item.name, list)
    }
    for (const items of byName.values()) {
      const counts = new Map<string, number>()
      const prelim = items.map((item) => {
        const label = extractFactorDiscriminator(item.expression)
        counts.set(label, (counts.get(label) ?? 0) + 1)
        return { hash: item.expr_hash, expr: item.expression, label }
      })
      for (const entry of prelim) {
        out.set(
          entry.hash,
          (counts.get(entry.label) ?? 0) > 1
            ? entry.expr.replace(/\s+/g, '').slice(0, 36)
            : entry.label,
        )
      }
    }
    return out
  }, [allFactors, duplicateFactorNames])

  const failReasonHistogram = useMemo(() => {
    const counts = new Map<string, number>()
    for (const item of allFactors) {
      for (const reason of item.metrics.failed_reasons ?? []) {
        counts.set(reason, (counts.get(reason) ?? 0) + 1)
      }
    }
    return Array.from(counts.entries())
      .map(([reason, count]) => ({ reason, label: formatFactorFailReason(reason), count }))
      .sort((a, b) => b.count - a.count || a.reason.localeCompare(b.reason))
  }, [allFactors])

  const filteredFactors = useMemo(() => {
    const list = allFactors.filter((item) => {
      if (familyFilter !== 'all' && item.family !== familyFilter) return false
      if (statusFilter !== 'all' && item.status !== statusFilter) return false
      if (reasonFilter !== null && !(item.metrics.failed_reasons ?? []).includes(reasonFilter)) return false
      return true
    })
    const dir = sortDir === 'desc' ? -1 : 1
    return [...list].sort((a, b) => {
      if (sortKey === 'closest') {
        const fa = a.metrics.failed_reasons?.length ?? 0
        const fb = b.metrics.failed_reasons?.length ?? 0
        if (fa !== fb) return (fa - fb) * dir
        const ira = Math.abs(a.metrics.rank_ic_ir ?? 0)
        const irb = Math.abs(b.metrics.rank_ic_ir ?? 0)
        if (ira !== irb) return irb - ira
        return a.name.localeCompare(b.name)
      }
      const va = a.metrics[sortKey]
      const vb = b.metrics[sortKey]
      const aOk = typeof va === 'number' && Number.isFinite(va)
      const bOk = typeof vb === 'number' && Number.isFinite(vb)
      if (!aOk && !bOk) return a.name.localeCompare(b.name)
      if (!aOk) return 1
      if (!bOk) return -1
      return va === vb ? a.name.localeCompare(b.name) : (va - vb) * dir
    })
  }, [allFactors, familyFilter, reasonFilter, sortDir, sortKey, statusFilter])

  const toggleSort = (key: FactorSortKey) => {
    if (sortKey === key) {
      setSortDir((d) => (d === 'asc' ? 'desc' : 'asc'))
    } else {
      setSortKey(key)
      setSortDir(key === 'closest' ? 'asc' : 'desc')
    }
  }

  const runSandboxExpression = (expr: string, win: number = windowInput, syms: string = symbolsInput) => {
    const cleaned = expr.trim()
    if (!cleaned) {
      exprInputRef.current?.focus()
      return
    }
    setExpressionInput(cleaned)
    setWindowInput(win)
    setSymbolsInput(syms)
    setRunSeq((n) => n + 1)
    setSubmittedParams({
      expression: cleaned,
      symbols: syms.trim() || undefined,
      window: win,
      embargo_sessions: DEFAULT_EMBARGO,
    })
  }

  const handleSandboxSubmit = (e: FormEvent) => {
    e.preventDefault()
    runSandboxExpression(expressionInput, windowInput, symbolsInput)
  }

  const handleLoadIntoSandbox = (item: FactorLabItem) => {
    runSandboxExpression(item.expression, windowInput, symbolsInput)
    exprInputRef.current?.focus()
  }

  const handleCopilotExplain = () => {
    const screenData = screenQ.data
    if (!screenData) return
    const r = screenData.result
    const failedText = r.failed_reasons.length > 0 ? r.failed_reasons.join(', ') : '无'
    const prompt = [
      `请解读 Stage-0 因子沙盒结果（Dev 封存 < ${screenData.dev_cutoff}，样本外零访问）：`,
      `表达式：${r.expression}`,
      `结论：${r.passed ? '通过' : '未通过'}`,
      `Rank IC：${fmtFactorNum(r.rank_ic_mean, 4, true)} · IC IR：${fmtFactorNum(r.rank_ic_ir, 2, true)}`,
      `HAC 年化 Alpha：${fmtFactorPct(r.hac_alpha_ann_pct, 2, true)} (t=${fmtFactorNum(r.hac_alpha_t_stat, 2, true)})`,
      `Lag-1 AC：${fmtFactorNum(r.lag1_autocorr, 3)} · 最大相关：${fmtFactorNum(r.max_corr_registry, 3)}`,
      `未通过项：${failedText}`,
      '请评估其经济学合理性、换手衰减风险，并给出 2 条防过拟合改进方向。',
    ].join('\n')
    openCopilot({ prompt })
  }

  const funnelVerdict = isPending
    ? '正在加载 Stage-0 因子挖掘状态与配额…'
    : isError
      ? '因子实验室快照暂不可用，可先使用下方交互式沙盒试跑表达式'
      : !data || !data.configured
        ? '因子实验室尚未配置挖掘注册表，可先在下方交互式沙盒试跑任意 AST 表达式'
        : `今日筛选 ${screenedToday}/${maxDaily} · 累计 ${data.total_factors} 个候选 · 存活 ${data.passed_count} / 淘汰 ${data.rejected_count} · 已编译策略 ${data.compiled_strategy_count}`

  const isUnconfiguredOrEmpty = !isPending && !isError && (!data || !data.configured || allFactors.length === 0)

  return (
    <div className="flex flex-col gap-5">
      {/* Plate 1 — Stage-0 挖掘漏斗条 */}
      <TelemetryPlate
        moduleId="quant:factor-funnel"
        moduleKind="factor_lab_funnel"
        route="/quant/lab?tab=factors"
        getContext={() => ({
          total_factors: data?.total_factors ?? 0,
          passed_count: passedCount,
          rejected_count: data?.rejected_count ?? 0,
          daily_screened: screenedToday,
          max_daily: maxDaily,
          top_fail_reason: failReasonHistogram[0]?.reason ?? null,
        })}
        title="Stage-0 因子挖掘漏斗"
        subtitle={data?.utc_date ? `配额日期 ${data.utc_date}` : 'Dev 区间实时统计'}
        verdictHeadline={funnelVerdict}
        verdictTone={
          isError
            ? 'warn'
            : data && data.configured && data.passed_count > 0
              ? 'pos'
              : 'neutral'
        }
        explainerTitle="Stage-0 因子挖掘漏斗 · 怎么看"
        explainerSteps={FUNNEL_EXPLAINER}
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <StatusBadge tone="warn">
              <span>离线研究 · 已计入 v1.4 DSR 账本</span>
            </StatusBadge>
            <StatusBadge tone="pos">
              <span>Dev 封存 (&lt; {devCutoff}) · OOS 零访问</span>
            </StatusBadge>
          </div>
        }
      >
        <div className="flex flex-col gap-4">
          {isError && (
            <div
              role="alert"
              className="tb-plate-hairline flex flex-wrap items-center justify-between gap-3 border-l-2 border-l-warn px-4 py-3 text-xs text-warn"
            >
              <span>无法读取因子实验室数据：{errorMessage || '接口暂不可用'}</span>
              <button
                type="button"
                onClick={() => exprInputRef.current?.focus()}
                className="inline-flex h-7 items-center gap-1 rounded-md border border-border-strong bg-elevated px-2.5 text-xs font-medium text-primary hover:bg-hover"
              >
                <span>前往沙盒试跑</span>
                <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
            </div>
          )}

          {/* Daily Cap Gauge Bar */}
          <div className="tb-porcelain flex flex-col gap-2 px-4 py-3.5">
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs tabular-nums">
              <span className="font-medium text-primary">今日候选筛选配额</span>
              <span className="font-mono text-secondary">
                <strong className="text-primary">{screenedToday}</strong> / {maxDaily}（{capPct}%）
              </span>
            </div>
            <div
              role="progressbar"
              aria-label="今日候选筛选配额"
              aria-valuemin={0}
              aria-valuemax={maxDaily}
              aria-valuenow={screenedToday}
              className="h-2 w-full overflow-hidden rounded-full bg-slate-900/[0.08]"
            >
              <div
                className={cn(
                  'h-full rounded-full transition-all',
                  capPct >= 90 ? 'bg-warn' : 'bg-info',
                )}
                style={{ width: `${capPct}%` }}
              />
            </div>
          </div>

          {/* 4 Funnel Summary Tiles */}
          <div className="grid grid-cols-2 gap-3 lg:grid-cols-4 tabular-nums">
            <div className="tb-porcelain flex flex-col gap-1 px-4 py-3">
              <span className="text-xs text-muted">累计候选因子</span>
              <span className="font-mono text-kpi font-semibold text-primary">
                {data ? data.total_factors : '—'}
              </span>
            </div>
            <div className="tb-porcelain flex flex-col gap-1 px-4 py-3">
              <span className="text-xs text-muted">Stage-0 存活</span>
              <span className="font-mono text-kpi font-semibold text-pos">
                {data ? data.passed_count : '—'}
              </span>
            </div>
            <div className="tb-porcelain flex flex-col gap-1 px-4 py-3">
              <span className="text-xs text-muted">已淘汰</span>
              <span className="font-mono text-kpi font-semibold text-secondary">
                {data ? data.rejected_count : '—'}
              </span>
            </div>
            <div className="tb-porcelain flex flex-col gap-1 px-4 py-3">
              <span className="text-xs text-muted">已编译策略</span>
              <span className="font-mono text-kpi font-semibold text-info">
                {data ? data.compiled_strategy_count : '—'}
              </span>
            </div>
          </div>

          {/* 3 Family Summary Pills (Click to filter Plate 2) */}
          <div className="flex flex-wrap items-center gap-2 text-xs tabular-nums">
            <span className="text-muted">按族类分布：</span>
            {familySummaries.map((fam) => {
              const meta = FACTOR_FAMILY_META[fam.family]
              const active = familyFilter === fam.family
              return (
                <button
                  key={fam.family}
                  type="button"
                  aria-pressed={active}
                  onClick={() => setFamilyFilter((cur) => (cur === fam.family ? 'all' : fam.family))}
                  className={cn(
                    'inline-flex items-center gap-2 rounded-full border px-3 py-1 transition-colors',
                    active
                      ? 'border-warn/45 bg-warn/[0.12] text-primary'
                      : 'border-border bg-elevated text-secondary hover:border-warn/40 hover:text-primary',
                  )}
                >
                  <StatusBadge tone={meta.tone}>{meta.label}</StatusBadge>
                  <span className="font-mono">
                    总计 {fam.total} · 存活 <strong className="text-pos">{fam.passed}</strong>
                  </span>
                </button>
              )
            })}
          </div>

          {/* Clickable failed_reasons histogram chips */}
          {failReasonHistogram.length > 0 && (
            <div
              data-testid="factor-fail-reason-histogram"
              className="flex flex-wrap items-center gap-1.5 text-xs tabular-nums"
            >
              <span className="text-muted">淘汰原因分布：</span>
              {failReasonHistogram.map((entry) => {
                const active = reasonFilter === entry.reason
                return (
                  <button
                    key={entry.reason}
                    type="button"
                    aria-pressed={active}
                    onClick={() => setReasonFilter((cur) => (cur === entry.reason ? null : entry.reason))}
                    className={cn(
                      'inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs transition-colors',
                      active
                        ? 'border-neg/45 bg-neg/[0.12] font-medium text-neg'
                        : 'border-border bg-elevated text-secondary hover:border-neg/35 hover:text-primary',
                    )}
                  >
                    <span>{entry.label}</span>
                    <span className="font-mono font-semibold">{entry.count}</span>
                  </button>
                )
              })}
              {reasonFilter && (
                <button
                  type="button"
                  onClick={() => setReasonFilter(null)}
                  className="ml-1 text-xs font-medium text-info hover:underline"
                >
                  清除原因筛选
                </button>
              )}
            </div>
          )}

          {isUnconfiguredOrEmpty && (
            <div
              data-testid="factor-lab-empty-banner"
              className="tb-plate-hairline flex flex-wrap items-center justify-between gap-3 border-dashed px-4 py-3.5 text-xs text-secondary"
            >
              <div className="flex min-w-0 flex-1 items-center gap-2.5">
                <FlaskConical className="h-4 w-4 shrink-0 text-info" aria-hidden="true" />
                <span>
                  {!data || !data.configured
                    ? '当前环境尚未配置因子注册库（configured: false）。你可以直接使用下方交互式 Stage-0 沙盒验证任意表达式。'
                    : '当前尚无已入库的历史挖掘因子记录。可先使用下方交互式沙盒试跑模板表达式。'}
                </span>
              </div>
              <button
                type="button"
                onClick={() => exprInputRef.current?.focus()}
                className="inline-flex h-7 shrink-0 items-center gap-1.5 rounded-md border border-info/35 bg-info/[0.10] px-3 text-xs font-medium text-info transition-colors hover:bg-info/[0.16]"
              >
                <span>前往交互沙盒试跑</span>
                <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
            </div>
          )}
        </div>
      </TelemetryPlate>

      {/* Plate 2 — 交互式 Stage-0 因子沙盒 (above factor table!) */}
      <TelemetryPlate
        moduleId="quant:factor-sandbox"
        moduleKind="factor_lab_sandbox"
        route="/quant/lab?tab=factors"
        getContext={() => ({
          expression: expressionInput.trim() || null,
          window: windowInput,
          passed: screenQ.data?.result.passed ?? null,
          rank_ic_mean: screenQ.data?.result.rank_ic_mean ?? null,
        })}
        title="交互式 Stage-0 因子沙盒"
        subtitle="纯只读 Dev 截断试跑 · 零写入账本"
        explainerTitle="交互式 Stage-0 因子沙盒 · 怎么看"
        explainerSteps={SANDBOX_EXPLAINER}
        actions={
          <StatusBadge tone="info">样本外零访问</StatusBadge>
        }
      >
        <div className="flex flex-col gap-4">
          <form onSubmit={handleSandboxSubmit} className="flex flex-col gap-3">
            <div className="grid gap-3 lg:grid-cols-[minmax(0,1fr)_220px_132px_auto]">
              <label className="flex flex-col gap-1 text-xs text-secondary">
                <span>因子表达式</span>
                <input
                  ref={exprInputRef}
                  type="text"
                  value={expressionInput}
                  onChange={(e) => setExpressionInput(e.target.value)}
                  placeholder="例如：cs_rank(roc(63))"
                  aria-label="因子表达式"
                  className="h-9 rounded-md border border-border-strong bg-surface px-3 font-mono text-xs text-primary placeholder:text-muted outline-none focus:border-info"
                />
              </label>

              <label className="flex flex-col gap-1 text-xs text-secondary">
                <span>标的列表（可选，逗号分隔）</span>
                <input
                  type="text"
                  value={symbolsInput}
                  onChange={(e) => setSymbolsInput(e.target.value)}
                  placeholder="SPY,QQQ,IWM,TLT,GLD"
                  aria-label="标的列表（可选）"
                  className="h-9 rounded-md border border-border-strong bg-surface px-3 font-mono text-xs text-primary placeholder:text-muted outline-none focus:border-info"
                />
              </label>

              <label className="flex flex-col gap-1 text-xs text-secondary">
                <span>回看窗口</span>
                <select
                  aria-label="回看窗口"
                  value={windowInput}
                  onChange={(e) => setWindowInput(Number(e.target.value))}
                  className="h-9 rounded-md border border-border-strong bg-surface px-2.5 font-mono text-xs text-primary outline-none focus:border-info"
                >
                  <option value={504}>504 交易日</option>
                  <option value={1008}>1008 交易日</option>
                  <option value={1500}>1500 交易日</option>
                </select>
              </label>

              <div className="flex flex-col justify-end">
                <button
                  type="submit"
                  disabled={expressionInput.trim().length === 0 || screenQ.isFetching}
                  className="inline-flex h-9 items-center justify-center gap-1.5 rounded-md border border-info/45 bg-info/[0.14] px-4 text-xs font-semibold text-info transition-colors hover:bg-info/[0.22] disabled:cursor-not-allowed disabled:opacity-50"
                >
                  {screenQ.isFetching ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                  ) : (
                    <Play className="h-3.5 w-3.5" aria-hidden="true" />
                  )}
                  <span>试跑筛选</span>
                </button>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-2 text-xs">
              <span className="text-muted">一键模板：</span>
              {SANDBOX_PRESETS.map((preset) => {
                const meta = FACTOR_FAMILY_META[preset.family]
                return (
                  <button
                    key={preset.id}
                    type="button"
                    onClick={() => runSandboxExpression(preset.expression, preset.window, symbolsInput)}
                    className="inline-flex items-center gap-1.5 rounded-full border border-border bg-elevated px-3 py-1 text-xs text-primary transition-colors hover:border-info/45 hover:bg-info/[0.10]"
                  >
                    <StatusBadge tone={meta.tone}>{meta.label}</StatusBadge>
                    <span>{preset.label}</span>
                  </button>
                )
              })}
            </div>
          </form>

          {screenQ.isError && (
            <div
              role="alert"
              className="tb-plate-hairline flex items-start gap-2 border-l-2 border-l-neg px-4 py-3 text-xs text-neg"
            >
              <XCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
              <div className="space-y-0.5">
                <div className="font-semibold">Stage-0 表达式筛选失败</div>
                <div className="font-mono text-xs text-secondary">{screenQ.error.message}</div>
              </div>
            </div>
          )}

          {submittedParams === null && !screenQ.isError && (
            <div className="tb-plate-hairline border-dashed px-4 py-6 text-center text-xs text-secondary">
              输入 AST 表达式或点击上方模板，立即运行 Dev 封存区间 Stage-0 检验（默认不发起自动请求）。
            </div>
          )}

          {submittedParams !== null && screenQ.isFetching && !screenQ.data && (
            <div className="tb-plate-hairline flex items-center justify-center gap-2 px-4 py-8 text-xs text-secondary">
              <Loader2 className="h-4 w-4 animate-spin text-info" aria-hidden="true" />
              <span>正在运行 Stage-0 检验（#{runSeq}）…</span>
            </div>
          )}

          {screenQ.data && (() => {
            const res = screenQ.data.result
            const decayRows = IC_DECAY_HORIZONS.map((h) => ({
              horizon: h,
              label: `${h}d`,
              ic: lookupDecayValue(res.ic_decay, res.by_horizon, h),
              nDates: lookupHorizonDates(res.by_horizon, h),
            }))
            const maxAbsIc = Math.max(
              0.01,
              ...decayRows.map((row) => (row.ic != null ? Math.abs(row.ic) : 0)),
            )
            const checkEntries = Object.entries(res.checks)
            const corrMissing = isCorrUnreferenced(res.max_corr_registry, passedCount)

            return (
              <div
                data-testid="factor-sandbox-result"
                className="flex flex-col gap-4 border-t border-border pt-4"
              >
                <div className="flex flex-wrap items-center justify-between gap-2.5">
                  <div className="flex flex-wrap items-center gap-2">
                    <StatusBadge tone={res.passed ? 'pos' : 'neg'}>
                      {res.passed ? (
                        <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
                      ) : (
                        <XCircle className="h-3.5 w-3.5" aria-hidden="true" />
                      )}
                      <span>{res.passed ? '通过 Stage-0' : '未通过 Stage-0'}</span>
                    </StatusBadge>
                    <StatusBadge tone="info">
                      Dev 封存 (&lt; {screenQ.data.dev_cutoff}) · OOS 零访问
                    </StatusBadge>
                    <span className="font-mono text-xs text-muted">
                      AST 深度 {res.ast_depth ?? '—'} · 节点 {res.ast_nodes ?? '—'} · 隔离期{' '}
                      {screenQ.data.embargo_sessions}d · {screenQ.data.return_basis}
                    </span>
                  </div>

                  <button
                    type="button"
                    onClick={handleCopilotExplain}
                    className="inline-flex h-7 items-center gap-1.5 rounded-md border border-warn/35 bg-warn/[0.08] px-3 text-xs font-medium text-primary transition-colors hover:border-warn/60 hover:bg-warn/[0.14]"
                  >
                    <Sparkles className="h-3.5 w-3.5 text-accent-violet" aria-hidden="true" />
                    <span>问 {AI_NAME}</span>
                  </button>
                </div>

                <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6 tabular-nums">
                  <div className="tb-porcelain flex flex-col gap-1 px-3 py-2.5">
                    <span className="text-xs text-muted">Rank IC</span>
                    <span
                      className={cn(
                        'font-mono text-heading font-semibold',
                        res.rank_ic_mean == null
                          ? 'text-muted'
                          : res.rank_ic_mean > 0
                            ? 'text-pos'
                            : 'text-neg',
                      )}
                    >
                      {fmtFactorNum(res.rank_ic_mean, 4, true)}
                    </span>
                    <span className="font-mono text-xs text-muted">
                      TS IC {fmtFactorNum(res.ts_ic_mean, 4, true)}
                    </span>
                  </div>

                  <div className="tb-porcelain flex flex-col gap-1 px-3 py-2.5">
                    <span className="text-xs text-muted">IC IR</span>
                    <span className="font-mono text-heading font-semibold text-primary">
                      {fmtFactorNum(res.rank_ic_ir, 2, true)}
                    </span>
                    <span className="font-mono text-xs text-muted">
                      最大相关 {corrMissing ? '— (无对照)' : fmtFactorNum(res.max_corr_registry, 3)}
                    </span>
                  </div>

                  <div className="tb-porcelain flex flex-col gap-1 px-3 py-2.5">
                    <span className="text-xs text-muted">HAC 年化 Alpha</span>
                    <span
                      className={cn(
                        'font-mono text-heading font-semibold',
                        res.hac_alpha_ann_pct == null
                          ? 'text-muted'
                          : res.hac_alpha_ann_pct > 0
                            ? 'text-pos'
                            : 'text-neg',
                      )}
                    >
                      {fmtFactorPct(res.hac_alpha_ann_pct, 2, true)}
                    </span>
                    <span className="font-mono text-xs text-muted">
                      t={fmtFactorNum(res.hac_alpha_t_stat, 2, true)} · p=
                      {fmtFactorNum(res.hac_alpha_p_value, 4)}
                    </span>
                  </div>

                  <div className="tb-porcelain flex flex-col gap-1 px-3 py-2.5">
                    <span className="text-xs text-muted">Lag-1 AC</span>
                    <span className="font-mono text-heading font-semibold text-primary">
                      {fmtFactorNum(res.lag1_autocorr, 3)}
                    </span>
                    <span className="text-xs text-muted">换手稳定性</span>
                  </div>

                  <div className="tb-porcelain flex flex-col gap-1 px-3 py-2.5">
                    <span className="text-xs text-muted">OLS R²</span>
                    <span className="font-mono text-heading font-semibold text-primary">
                      {res.ols_valid ? fmtFactorNum(res.ols_r_squared, 3) : '—'}
                    </span>
                    <span className="truncate font-mono text-xs text-muted" title={res.ols_missing_reason ?? undefined}>
                      {res.ols_valid
                        ? `条件数 ${fmtFactorNum(res.ols_condition_number, 1)}`
                        : res.ols_missing_reason || 'OLS 不可用'}
                    </span>
                  </div>

                  <div className="tb-porcelain flex flex-col gap-1 px-3 py-2.5">
                    <span className="text-xs text-muted">样本区间 / 标的数</span>
                    <span className="font-mono text-heading font-semibold text-primary">
                      {res.n_assets} 标的
                    </span>
                    <span className="font-mono text-xs text-muted">
                      {res.start_date && res.end_date
                        ? `${res.start_date} ~ ${res.end_date}`
                        : `${res.n_sessions_used} 交易日`}
                    </span>
                  </div>
                </div>

                <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
                  <div
                    aria-label="Dev IC 衰减分布"
                    className="tb-porcelain flex flex-col gap-3 p-4"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                      <span className="font-semibold text-primary">IC 衰减（1d / 5d / 10d / 21d）</span>
                      <span className="font-mono text-muted">仅 Dev 区间</span>
                    </div>
                    <div className="flex flex-col gap-2.5">
                      {decayRows.map((row) => {
                        const hasVal = row.ic != null
                        const widthPct = hasVal ? Math.max(4, Math.round((Math.abs(row.ic!) / maxAbsIc) * 100)) : 0
                        const positive = (row.ic ?? 0) >= 0
                        return (
                          <div
                            key={row.label}
                            data-testid={`ic-decay-${row.label}`}
                            className="grid grid-cols-[44px_minmax(0,1fr)_minmax(108px,auto)] items-center gap-3 text-xs tabular-nums"
                          >
                            <span className="font-mono font-semibold text-primary">{row.label}</span>
                            {hasVal ? (
                              <div className="relative h-5 overflow-hidden rounded bg-slate-900/[0.06]">
                                <div
                                  aria-hidden="true"
                                  className="pointer-events-none absolute top-0 bottom-0 left-1/2 w-px bg-border-strong"
                                />
                                <div
                                  className={cn(
                                    'absolute top-1 bottom-1 rounded-sm transition-all',
                                    positive ? 'bg-pos' : 'bg-neg',
                                  )}
                                  style={
                                    positive
                                      ? { left: '50%', width: `${widthPct / 2}%` }
                                      : { right: '50%', width: `${widthPct / 2}%` }
                                  }
                                />
                              </div>
                            ) : (
                              <span className="text-muted">数据不足</span>
                            )}
                            <div className="whitespace-nowrap text-right font-mono">
                              <span
                                className={cn(
                                  !hasVal
                                    ? 'text-muted'
                                    : positive
                                      ? 'text-pos'
                                      : 'text-neg',
                                )}
                              >
                                {fmtFactorNum(row.ic, 4, true)}
                              </span>
                              {row.nDates != null && (
                                <span className="ml-1 text-muted">({row.nDates})</span>
                              )}
                            </div>
                          </div>
                        )
                      })}
                    </div>
                  </div>

                  <div
                    aria-label="Stage-0 检验清单"
                    className="tb-porcelain flex flex-col gap-3 p-4"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                      <span className="font-semibold text-primary">Stage-0 检验清单</span>
                      <span className="font-mono text-muted">
                        {checkEntries.filter(([, ok]) => ok).length}/{checkEntries.length} 通过
                      </span>
                    </div>
                    {checkEntries.length === 0 ? (
                      <span className="text-xs text-muted">暂无逐项检验字段。</span>
                    ) : (
                      <ul className="grid grid-cols-1 gap-2 sm:grid-cols-2 text-xs">
                        {checkEntries.map(([key, ok]) => (
                          <li
                            key={key}
                            className={cn(
                              'flex items-center gap-2 rounded-md border px-2.5 py-1.5',
                              ok
                                ? 'border-pos/[0.18] bg-pos/[0.06] text-primary'
                                : 'border-neg/[0.20] bg-neg/[0.07] text-primary',
                            )}
                          >
                            {ok ? (
                              <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-pos" aria-hidden="true" />
                            ) : (
                              <XCircle className="h-3.5 w-3.5 shrink-0 text-neg" aria-hidden="true" />
                            )}
                            <span className="min-w-0 truncate" title={key}>
                              {formatFactorCheckLabel(key)}
                            </span>
                          </li>
                        ))}
                      </ul>
                    )}

                    {res.failed_reasons.length > 0 && (
                      <div className="flex flex-wrap items-center gap-1.5 border-t border-border pt-2.5 text-xs">
                        <span className="text-muted">未通过原因：</span>
                        {res.failed_reasons.map((reason) => (
                          <StatusBadge key={reason} tone="neg" title={reason}>
                            {formatFactorFailReason(reason)}
                          </StatusBadge>
                        ))}
                      </div>
                    )}
                  </div>
                </div>
              </div>
            )
          })()}
        </div>
      </TelemetryPlate>

      {/* Plate 3 — 已挖掘因子榜单 (sorted closest-to-passing by default) */}
      <TelemetryPlate
        moduleId="quant:factor-registry"
        moduleKind="factor_lab_registry"
        route="/quant/lab?tab=factors"
        getContext={() => ({
          showing: filteredFactors.length,
          total: allFactors.length,
          family_filter: familyFilter,
          status_filter: statusFilter,
          reason_filter: reasonFilter,
        })}
        title="已挖掘因子榜单"
        subtitle={`展示 ${filteredFactors.length} / ${allFactors.length} 项`}
        explainerTitle="已挖掘因子榜单 · 怎么看"
        explainerSteps={REGISTRY_EXPLAINER}
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <Segmented
              ariaLabel="按因子族类筛选"
              size="xs"
              value={familyFilter}
              options={FAMILY_FILTER_OPTIONS}
              onChange={setFamilyFilter}
            />
            <Segmented
              ariaLabel="按因子状态筛选"
              size="xs"
              value={statusFilter}
              options={STATUS_FILTER_OPTIONS}
              onChange={setStatusFilter}
            />
          </div>
        }
      >
        {isPending ? (
          <div className="h-36 animate-pulse rounded-lg bg-slate-900/[0.06]" aria-label="加载因子榜单中" />
        ) : filteredFactors.length === 0 ? (
          <div className="tb-plate-hairline flex flex-col items-center gap-2.5 border-dashed px-4 py-8 text-center text-xs text-secondary">
            <span>
              {allFactors.length === 0
                ? '暂无已挖掘因子记录，可点击下方按钮在沙盒中即时试跑。'
                : '当前筛选条件下无匹配因子。'}
            </span>
            {allFactors.length > 0 ? (
              <button
                type="button"
                onClick={() => {
                  setFamilyFilter('all')
                  setStatusFilter('all')
                  setReasonFilter(null)
                }}
                className="rounded-md border border-border-strong bg-elevated px-3 py-1 text-xs font-medium text-info hover:bg-hover"
              >
                清除筛选
              </button>
            ) : (
              <button
                type="button"
                onClick={() => exprInputRef.current?.focus()}
                className="inline-flex items-center gap-1 rounded-md border border-info/35 bg-info/[0.10] px-3 py-1 text-xs font-medium text-info hover:bg-info/[0.16]"
              >
                <span>前往交互沙盒试跑</span>
                <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
            )}
          </div>
        ) : (
          <div className="w-full overflow-x-auto">
            <table className="w-full table-auto border-collapse text-xs tabular-nums" aria-label="已挖掘因子榜单表格">
              <thead className="border-b border-border text-xs text-muted">
                <tr>
                  <th scope="col" className="h-9 px-2 text-left font-medium whitespace-nowrap">
                    因子 / 表达式
                  </th>
                  <th scope="col" className="h-9 px-2 text-left font-medium whitespace-nowrap">
                    族类
                  </th>
                  <th scope="col" className="h-9 px-2 text-right font-medium whitespace-nowrap">
                    <SortHeader label="Rank IC" active={sortKey === 'rank_ic_mean'} direction={sortDir} onClick={() => toggleSort('rank_ic_mean')} />
                  </th>
                  <th scope="col" className="h-9 px-2 text-right font-medium whitespace-nowrap">
                    <SortHeader label="IC IR" active={sortKey === 'rank_ic_ir'} direction={sortDir} onClick={() => toggleSort('rank_ic_ir')} />
                  </th>
                  <th scope="col" className="h-9 px-2 text-right font-medium whitespace-nowrap">
                    <SortHeader label="HAC t" active={sortKey === 'hac_alpha_t_stat'} direction={sortDir} onClick={() => toggleSort('hac_alpha_t_stat')} />
                  </th>
                  <th scope="col" className="h-9 px-2 text-right font-medium whitespace-nowrap">
                    <SortHeader label="Lag-1 AC" active={sortKey === 'lag1_autocorr'} direction={sortDir} onClick={() => toggleSort('lag1_autocorr')} />
                  </th>
                  <th scope="col" className="h-9 px-2 text-right font-medium whitespace-nowrap" title="与注册库已过因子最大相关性（门槛 <0.70）">
                    <SortHeader label="最大相关" active={sortKey === 'max_corr_registry'} direction={sortDir} onClick={() => toggleSort('max_corr_registry')} />
                  </th>
                  <th scope="col" className="h-9 px-2 text-right font-medium whitespace-nowrap">
                    <SortHeader label="状态 / 未过项" active={sortKey === 'closest'} direction={sortDir} onClick={() => toggleSort('closest')} />
                  </th>
                </tr>
              </thead>
              <tbody>
                {filteredFactors.map((item) => {
                  const expanded = expandedHash === item.expr_hash
                  const famMeta = FACTOR_FAMILY_META[item.family]
                  const statusMeta = FACTOR_STATUS_META[item.status]
                  const m = item.metrics
                  const corrUnref = isCorrUnreferenced(m.max_corr_registry, passedCount)
                  const hasStrategyLink = Boolean(
                    (item.compiled_strategy_key && item.compiled_strategy_key.trim()) ||
                      (item.compiled_strategy_id != null && item.compiled_strategy_id > 0),
                  )

                  return (
                    <Fragment key={item.expr_hash}>
                      <tr
                        onClick={() => setExpandedHash((cur) => (cur === item.expr_hash ? null : item.expr_hash))}
                        className={cn(
                          'cursor-pointer border-b border-border transition-colors last:border-b-0',
                          expanded ? 'bg-hover/80' : 'hover:bg-hover/50',
                        )}
                      >
                        <td className="max-w-[260px] px-2 py-2.5">
                          <div className="flex items-start gap-1.5">
                            <button
                              type="button"
                              aria-expanded={expanded}
                              aria-label={`${expanded ? '收起' : '展开'}因子 ${item.name} · ${item.expr_hash.slice(0, 6)}`}
                              onClick={(e) => {
                                e.stopPropagation()
                                setExpandedHash((cur) => (cur === item.expr_hash ? null : item.expr_hash))
                              }}
                              className="mt-0.5 inline-flex h-5 w-5 shrink-0 items-center justify-center rounded text-muted hover:bg-hover hover:text-primary"
                            >
                              {expanded ? (
                                <ChevronDown className="h-4 w-4" aria-hidden="true" />
                              ) : (
                                <ChevronRight className="h-4 w-4" aria-hidden="true" />
                              )}
                            </button>
                            <div className="min-w-0">
                              <div className="truncate font-semibold text-primary">
                                {item.name}
                                {duplicateFactorNames.has(item.name) && (
                                  <span className="ml-1 font-mono text-xs font-medium text-secondary">
                                    ({discriminatorByHash.get(item.expr_hash) ?? extractFactorDiscriminator(item.expression)})
                                  </span>
                                )}
                                {' · '}
                                <span className="font-mono text-xs font-normal text-muted">{item.expr_hash.slice(0, 6)}</span>
                              </div>
                              <div className="truncate font-mono text-xs text-muted" title={item.expression}>
                                {item.expression}
                              </div>
                            </div>
                          </div>
                        </td>
                        <td className="px-2 py-2.5 whitespace-nowrap">
                          <StatusBadge tone={famMeta.tone}>{famMeta.label}</StatusBadge>
                        </td>
                        <td
                          className={cn(
                            'px-2 py-2.5 text-right font-mono whitespace-nowrap',
                            m.rank_ic_mean == null
                              ? 'text-muted'
                              : m.rank_ic_mean > 0
                                ? 'text-pos'
                                : m.rank_ic_mean < 0
                                  ? 'text-neg'
                                  : 'text-secondary',
                          )}
                        >
                          {fmtFactorNum(m.rank_ic_mean, 4, true)}
                        </td>
                        <td className="px-2 py-2.5 text-right font-mono whitespace-nowrap text-primary">
                          {fmtFactorNum(m.rank_ic_ir, 2, true)}
                        </td>
                        <td className="px-2 py-2.5 text-right font-mono whitespace-nowrap text-primary">
                          {fmtFactorNum(m.hac_alpha_t_stat, 2, true)}
                        </td>
                        <td className="px-2 py-2.5 text-right font-mono whitespace-nowrap text-secondary">
                          {fmtFactorNum(m.lag1_autocorr, 3)}
                        </td>
                        <td
                          className={cn(
                            'px-2 py-2.5 text-right font-mono whitespace-nowrap',
                            corrUnref
                              ? 'text-muted'
                              : Math.abs(m.max_corr_registry!) < 0.7
                                ? 'text-pos'
                                : 'text-neg',
                          )}
                        >
                          {corrUnref ? '—' : fmtFactorNum(m.max_corr_registry, 3)}
                        </td>
                        <td className="px-2 py-2.5 text-right whitespace-nowrap">
                          <div className="inline-flex items-center justify-end gap-1.5">
                            <StatusBadge tone={statusMeta.tone}>{statusMeta.label}</StatusBadge>
                            {(m.failed_reasons?.length ?? 0) > 0 && (
                              <span className="font-mono text-xs text-muted">
                                差 {m.failed_reasons!.length} 项
                              </span>
                            )}
                          </div>
                        </td>
                      </tr>

                      {expanded && (
                        <tr className="border-b border-border bg-elevated/70">
                          <td colSpan={8} className="px-4 py-3.5 text-xs">
                            <div className="flex flex-col gap-3">
                              <div className="grid gap-3 lg:grid-cols-2">
                                <div className="space-y-1">
                                  <div className="font-medium text-muted">经济学假设</div>
                                  <p className="leading-relaxed text-primary">
                                    {item.economic_hypothesis || '未填写经济学假设。'}
                                  </p>
                                </div>
                                <div className="space-y-1">
                                  <div className="font-medium text-muted">未通过原因</div>
                                  {(m.failed_reasons ?? []).length === 0 ? (
                                    <p className="text-pos">全部 Stage-0 检验项均已通过</p>
                                  ) : (
                                    <div className="flex flex-wrap gap-1.5">
                                      {(m.failed_reasons ?? []).map((reason) => (
                                        <StatusBadge key={reason} tone="neg" title={reason}>
                                          {formatFactorFailReason(reason)}
                                        </StatusBadge>
                                      ))}
                                    </div>
                                  )}
                                </div>
                              </div>

                              <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border pt-2.5">
                                <div className="flex flex-wrap items-center gap-3 font-mono text-muted">
                                  <span>哈希 {item.expr_hash.slice(0, 12)}</span>
                                  {item.screened_date && <span>筛选日 {item.screened_date}</span>}
                                  <span>时序 IC {fmtFactorNum(m.ts_ic_mean, 4, true)}</span>
                                </div>
                                <div className="flex flex-wrap items-center gap-2">
                                  <button
                                    type="button"
                                    onClick={() => handleLoadIntoSandbox(item)}
                                    className="inline-flex h-7 items-center gap-1.5 rounded-md border border-info/35 bg-info/[0.10] px-2.5 text-xs font-medium text-info transition-colors hover:bg-info/[0.16]"
                                  >
                                    <Play className="h-3.5 w-3.5" aria-hidden="true" />
                                    <span>载入沙盒试跑</span>
                                  </button>
                                  {hasStrategyLink && (
                                    <button
                                      type="button"
                                      onClick={() =>
                                        onInspectStrategy(
                                          item.compiled_strategy_key ?? '',
                                          item.compiled_strategy_id,
                                        )
                                      }
                                      className="inline-flex h-7 items-center gap-1 rounded-md border border-pos/35 bg-pos/[0.10] px-2.5 text-xs font-medium text-pos transition-colors hover:bg-pos/[0.16]"
                                    >
                                      <span>查看编译策略 →</span>
                                    </button>
                                  )}
                                </div>
                              </div>
                            </div>
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}
      </TelemetryPlate>
    </div>
  )
}
