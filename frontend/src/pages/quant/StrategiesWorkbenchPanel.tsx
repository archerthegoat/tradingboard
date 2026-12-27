import { keepPreviousData, useQuery } from '@tanstack/react-query'
import {
  ArrowRight,
  ArrowUpRight,
  Check,
  Copy,
  Dices,
  Flame,
  GitBranch,
  LineChart,
  Link2,
  ShieldCheck,
  X,
} from 'lucide-react'
import { useMemo, useState } from 'react'
import { useSearchParams } from 'react-router'
import {
  simulationsQuery,
  type StrategyFamilyFdrSummaryModel,
  type StrategyRecordModel,
  strategiesQuery,
  strategyTearsheetQuery,
  strategyTrialsQuery,
  type TearsheetFreq,
} from '@/api/queries'
import { useAiWorkspace, useReportAiContext } from '@/components/AiWorkspaceContext'
import { AI_NAME } from '@/components/dshDrag'
import { Disclosure, type MethodologyItem, MethodologyPopover, PageSkeleton, StatusBadge } from '@/components/Primitives'
import { TelemetryPlate } from '@/components/TelemetryPlate'
import { cn } from '@/lib/utils'
import { BacktestComparisonMatrix } from './BacktestComparisonMatrix'
import { MonteCarloPanel, StrategySignalCard } from './MonteCarloAndSignalView'
import {
  classifyStrategySwimlane,
  extractPrimaryBlockCode,
  formatResearchBlockGroupLabel,
} from './quantContracts'
import {
  buildEnrichedStrategyRows,
  computeStrategyGateProgress,
  extractReferencedEvents,
  fmtExposurePct,
  fmtFixed,
  fmtPctVal,
  fmtPpVal,
  formatEventVersionTag,
  formatFailReason,
  groupStrategiesByKey,
  parseStrategyReport,
  readStrategyD3Config,
  readStrategyDescription,
  readStrategyName,
  readStrategySymbols,
  STRATEGY_DATA_TIER_META,
  STRATEGY_MAX_OOS_PEEKS,
  STRATEGY_OBJECTIVE_META,
  STRATEGY_RETURN_BASIS_META,
  STRATEGY_STATUS_META,
  summarizeSignalNode,
} from './quantHelpers'
import { ResearchInboxPanel } from './ResearchInboxPanel'
import { StrategyCombinerCard } from './StrategyCombinerCard'
import { StrategyDirectory } from './StrategyDirectory'
import { StrategyGateFunnel } from './StrategyGateFunnel'
import { StrategyStressView } from './StrategyStressView'
import {
  MonthlyReturnHeatmap,
  RebalanceBlotterPanel,
  RollingDiagnosticsStrip,
  StrategyTearsheetChart,
} from './StrategyTearsheetView'
import type { LedgerScope } from './UnifiedLedgerPanel'
import { fmtCashYield, fmtFillConvention, fmtRebalanceCadence } from './v4QuantFormat'

export type StrategyDetailTab = 'tearsheet' | 'mc_signal' | 'friction_regime'

const EMPTY_STRATEGIES: StrategyRecordModel[] = []
const EMPTY_FAMILIES: StrategyFamilyFdrSummaryModel[] = []

const TEARSHEET_EXPLAINER = [
  '上方主图对比含真实交易成本的 Stage B 策略净值（绿线）与同基准 B（灰虚线），并标注危机阴影区间。',
  '中图展示水下回撤与容忍红线，下图展示动态仓位暴露轨迹，三图十字光标与缩放区间完全同步。',
  '详细统计矩阵、硬门控明细、DSR/HAC 与月度收益表已收纳至下方「专家统计审计」折叠区。',
] as const

const MC_EXPLAINER = [
  '顶部试跑栏支持在 <1s 内即时调整窗口、引擎与波动倍数，生成 1,000 条真实经验路径与 25 条可点轨迹。',
  '点击扇形图中任意一条样本轨即可跨净值/回撤双图高亮并查看该路径的年化 CAGR 与最大回撤。',
  '旧缓存快照若无经验直方图会明确标示“分位数估算轮廓”，点击试跑即可生成真实经验分布。',
] as const

const STRESS_EXPLAINER = [
  '检验策略在滑点放大、延迟调仓与四大历史危机窗口下的收益衰减情况。',
  '因果四态波动分期热力图确保收益并非只来自单一低波牛市区间。',
] as const

function parseDetailTab(raw: string | null): StrategyDetailTab {
  if (raw === 'friction_regime' || raw === 'reality_gap' || raw === 'crisis') return 'friction_regime'
  if (raw === 'mc_signal' || raw === 'monte_carlo') return 'mc_signal'
  return 'tearsheet'
}

export function StrategiesWorkbenchPanel({
  urlTabParam = { key: 'tab', value: 'strategies' },
  onOpenLedgerDrawer,
  onSelectEventById,
  onSelectEventByKey,
  autoOpenFullTableNonce = 0,
  autoCombineNonce = 0,
}: {
  urlTabParam?: { key: string; value: string }
  onOpenLedgerDrawer?: (scope?: LedgerScope) => void
  onSelectEventById?: (eventId: number) => void
  onSelectEventByKey?: (key: string, version?: number) => void
  autoOpenFullTableNonce?: number
  autoCombineNonce?: number
} = {}) {
  const { openCopilot } = useAiWorkspace()
  const [searchParams, setSearchParams] = useSearchParams()
  const listQuery = useQuery(strategiesQuery)
  const trialsQuery = useQuery(strategyTrialsQuery)
  const [tearsheetFreq, setTearsheetFreq] = useState<TearsheetFreq>('daily')
  const [fullTableOpen, setFullTableOpen] = useState(false)
  const [blockFilter, setBlockFilter] = useState<string | null>(null)
  const [copiedCli, setCopiedCli] = useState(false)
  const [overlayIds, setOverlayIds] = useState<number[]>([])
  const [prevFullTableNonce, setPrevFullTableNonce] = useState(autoOpenFullTableNonce)
  const [prevAutoCombineNonce, setPrevAutoCombineNonce] = useState(autoCombineNonce)

  if (autoOpenFullTableNonce !== prevFullTableNonce) {
    setPrevFullTableNonce(autoOpenFullTableNonce)
    if (autoOpenFullTableNonce > 0) {
      setFullTableOpen(true)
    }
  }

  const items = listQuery.data?.items ?? EMPTY_STRATEGIES
  const families = trialsQuery.data?.families ?? EMPTY_FAMILIES
  const totalTrials = trialsQuery.data?.trials?.length ?? 0
  const groups = useMemo(() => groupStrategiesByKey(items), [items])

  const urlStrategyIdRaw = searchParams.get('strategy')
  const urlStrategyId = urlStrategyIdRaw != null && /^\d+$/.test(urlStrategyIdRaw) ? Number(urlStrategyIdRaw) : null
  const urlKey = searchParams.get('skey')
  const urlVerRaw = searchParams.get('sv')
  const urlVer = urlVerRaw != null && /^\d+$/.test(urlVerRaw) ? Number(urlVerRaw) : null
  const activeTab = parseDetailTab(searchParams.get('stab'))

  const enrichedRows = useMemo(
    () => buildEnrichedStrategyRows(groups, families, listQuery.data?.protocol_version),
    [families, groups, listQuery.data?.protocol_version],
  )
  const enrichedRowMap = useMemo(
    () => new Map(enrichedRows.map((r) => [r.rec.id, r])),
    [enrichedRows],
  )

  // Lifted failure-reason summary across research pool (Swimlane ③)
  const researchBlockSummary = useMemo(() => {
    const counts = new Map<string, number>()
    let totalResearch = 0
    let liveCount = 0
    let readyCount = 0
    for (const row of enrichedRows) {
      const lane = classifyStrategySwimlane(row)
      if (lane === 'live') {
        liveCount += 1
      } else if (lane === 'ready') {
        readyCount += 1
      } else {
        totalResearch += 1
        const code = extractPrimaryBlockCode(row)
        counts.set(code, (counts.get(code) ?? 0) + 1)
      }
    }
    const blocks = Array.from(counts.entries())
      .map(([code, count]) => ({ code, label: formatResearchBlockGroupLabel(code), count }))
      .sort((a, b) => b.count - a.count || a.code.localeCompare(b.code))
    return { total: enrichedRows.length, liveCount, readyCount, totalResearch, blocks }
  }, [enrichedRows])

  // Default selection: promoted → promote_eligible/ready → fewest failed gates (never arbitrary groups[0])
  const defaultGroup = useMemo(() => {
    if (enrichedRows.length === 0) return groups[0] ?? null
    const ranked = [...enrichedRows].sort((a, b) => {
      const rank = (r: typeof a) =>
        r.rec.status === 'promoted'
          ? 0
          : r.rec.promote_eligible || r.rec.promotable_trial_id != null
            ? 1
            : 2
      const ra = rank(a)
      const rb = rank(b)
      if (ra !== rb) return ra - rb
      const fa = a.gateProgress.totalCount - a.gateProgress.passedCount
      const fb = b.gateProgress.totalCount - b.gateProgress.passedCount
      if (fa !== fb) return fa - fb
      return a.group.key.localeCompare(b.group.key)
    })
    return ranked[0]?.group ?? groups[0] ?? null
  }, [enrichedRows, groups])

  const strategyByUrlId = useMemo(
    () => (urlStrategyId != null ? items.find((it) => it.id === urlStrategyId) ?? null : null),
    [items, urlStrategyId],
  )
  const selectedGroup = useMemo(() => {
    if (strategyByUrlId) {
      return groups.find((g) => g.key === strategyByUrlId.key) ?? defaultGroup
    }
    return (urlKey ? groups.find((g) => g.key === urlKey) : null) ?? defaultGroup
  }, [defaultGroup, groups, strategyByUrlId, urlKey])
  const selectedStrategy = useMemo(() => {
    if (strategyByUrlId) return strategyByUrlId
    if (!selectedGroup) return null
    if (urlVer != null) {
      const pinned = selectedGroup.versions.find((v) => v.version === urlVer)
      if (pinned) return pinned
    }
    return selectedGroup.promotedVersion ?? selectedGroup.latest
  }, [selectedGroup, strategyByUrlId, urlVer])

  useReportAiContext({
    focusStrategy: selectedStrategy
      ? {
          id: selectedStrategy.id,
          key: selectedStrategy.key,
          version: selectedStrategy.version,
          name: readStrategyName(selectedStrategy),
        }
      : null,
    focusEvent: null,
  })

  const report = useMemo(
    () => parseStrategyReport(selectedStrategy?.latest_trial?.report ?? selectedStrategy?.latest_report),
    [selectedStrategy],
  )
  const d3Config = useMemo(() => readStrategyD3Config(selectedStrategy?.definition), [selectedStrategy?.definition])
  const maxTolerableDdPct = report?.max_tolerable_dd_pct ?? d3Config.maxTolerableDdPct
  const referencedEventsFromDef = useMemo(
    () => extractReferencedEvents(selectedStrategy?.definition),
    [selectedStrategy?.definition],
  )
  const lineageEventPills = useMemo(() => {
    const out: Array<{ id?: number; key: string; name: string; version?: number | null }> = []
    const seen = new Set<string>()
    for (const ev of selectedStrategy?.referenced_events ?? []) {
      const k = ev.key.trim()
      if (!k || seen.has(k)) continue
      seen.add(k)
      out.push({ id: ev.id, key: k, name: ev.name || k })
    }
    for (const ref of referencedEventsFromDef) {
      const k = ref.event_key.trim()
      if (!k || seen.has(k)) continue
      seen.add(k)
      const parsedVer = /^\d+$/.test(ref.event_version.trim()) ? Number(ref.event_version.trim()) : null
      out.push({ key: k, name: k, version: parsedVer })
    }
    return out
  }, [referencedEventsFromDef, selectedStrategy?.referenced_events])

  const familyKey = selectedStrategy?.hypothesis_family ?? null
  const familyFdr = useMemo(
    () => (familyKey ? families.find((f) => f.hypothesis_family === familyKey) ?? null : null),
    [families, familyKey],
  )

  const tearsheetSplit = selectedStrategy?.status === 'promoted' ? 'full_unsealed' : 'dev_only'
  const tearsheetQuery = useQuery({
    ...strategyTearsheetQuery(selectedStrategy?.id ?? 0, tearsheetSplit, tearsheetFreq),
    placeholderData: keepPreviousData,
    enabled: selectedStrategy != null && selectedStrategy.id > 0,
  })
  const simSummaryQuery = useQuery({
    ...simulationsQuery(selectedStrategy?.id ?? 0, 20),
    enabled: selectedStrategy != null && selectedStrategy.id > 0,
  })

  if (autoCombineNonce !== prevAutoCombineNonce && enrichedRowMap.size > 0) {
    setPrevAutoCombineNonce(autoCombineNonce)
    if (autoCombineNonce > 0) {
      const candidates = Array.from(enrichedRowMap.values()).filter((r) => r.rec.status !== 'archived')
      const prioritized = [
        ...candidates.filter((r) => r.rec.status === 'promoted'),
        ...candidates.filter(
          (r) =>
            r.rec.status !== 'promoted' &&
            (r.latestVerdict === 'pass_dev' || r.latestVerdict === 'promotable' || r.rec.promote_eligible),
        ),
        ...candidates.filter(
          (r) =>
            r.rec.status !== 'promoted' &&
            r.latestVerdict !== 'pass_dev' &&
            r.latestVerdict !== 'promotable' &&
            !r.rec.promote_eligible,
        ),
      ]
      const uniqueIds: number[] = []
      for (const row of prioritized) {
        if (uniqueIds.includes(row.rec.id)) continue
        uniqueIds.push(row.rec.id)
        if (uniqueIds.length >= 3) break
      }
      if (uniqueIds.length >= 2) {
        setOverlayIds(uniqueIds)
        setFullTableOpen(false)
      }
    }
  }

  const validOverlayIds = useMemo(
    () => overlayIds.filter((id) => enrichedRowMap.has(id)),
    [enrichedRowMap, overlayIds],
  )

  const selectTarget = (key: string, version?: number, tab?: StrategyDetailTab) => {
    const next = new URLSearchParams(searchParams)
    next.set(urlTabParam.key, urlTabParam.value)
    next.delete('strategy')
    next.set('skey', key)
    if (version != null) next.set('sv', String(version))
    else next.delete('sv')
    if (tab) next.set('stab', tab)
    setSearchParams(next)
  }

  const selectStrategyById = (strategyId: number) => {
    const next = new URLSearchParams(searchParams)
    next.set(urlTabParam.key, urlTabParam.value)
    next.set('strategy', String(strategyId))
    next.delete('skey')
    next.delete('sv')
    setSearchParams(next)
  }

  /** Switch sub-tabs while preserving pinned `?strategy=<id>` or `?skey=...&sv=...` historical version! */
  const switchDetailTab = (tab: StrategyDetailTab) => {
    const next = new URLSearchParams(searchParams)
    next.set(urlTabParam.key, urlTabParam.value)
    next.set('stab', tab)
    setSearchParams(next)
  }

  const openStrategyLedger = () => {
    if (onOpenLedgerDrawer) {
      onOpenLedgerDrawer('strategies')
      return
    }
    const next = new URLSearchParams()
    next.set('tab', 'ledger')
    next.set('scope', 'strategies')
    setSearchParams(next)
  }

  if (listQuery.isPending) return <PageSkeleton />
  if (listQuery.isError) {
    return (
      <div role="alert" className="rounded-xl border border-neg/35 bg-neg/10 p-4 text-xs text-neg">
        策略验证数据加载失败：{listQuery.error.message}
      </div>
    )
  }

  const chainValid = listQuery.data.chain_valid && (trialsQuery.data?.chain_valid ?? true)
  const chainErrors = listQuery.data.chain_errors.length > 0 ? listQuery.data.chain_errors : (trialsQuery.data?.chain_errors ?? [])
  const canPromote = Boolean(
    selectedStrategy &&
      selectedStrategy.status !== 'promoted' &&
      selectedStrategy.promotable_trial_id != null &&
      chainValid &&
      selectedStrategy.data_tier === 'tradeable_etf' &&
      !selectedStrategy.survivorship_unverified,
  )
  const blockReason = (() => {
    if (!selectedStrategy) return ''
    const parts: string[] = []
    if (!chainValid) parts.push('策略审计哈希链异常，已暂停晋升')
    if (selectedStrategy.data_tier !== 'tradeable_etf') {
      parts.push(`${STRATEGY_DATA_TIER_META[selectedStrategy.data_tier].label}不允许晋升（仅限可交易 ETF）`)
    }
    if (selectedStrategy.survivorship_unverified) {
      parts.push('成分未核验幸存者偏差，暂不允许晋升')
    }
    if (parts.length > 0) return parts.join('；')
    if (!selectedStrategy.promote_eligible && selectedStrategy.promote_block_reason) return selectedStrategy.promote_block_reason
    if (selectedStrategy.promote_block_code) return formatFailReason(selectedStrategy.promote_block_code)
    if (selectedStrategy.promotable_trial_id == null) return '需先完成并通过当前规格的样本内探索与样本外检验'
    return ''
  })()

  const tearsheet = tearsheetQuery.data
  const mcRunCount = simSummaryQuery.data?.items?.length ?? 0
  const gateProgress = selectedStrategy ? computeStrategyGateProgress(selectedStrategy, report, familyFdr) : null

  const cagrBPct = report?.reality_gap_dev?.compounded.cagr_b != null ? report.reality_gap_dev.compounded.cagr_b * 100 : null
  const benchBCagrPct = report?.dev_benchmark?.cagr_b_stage_b_pct ?? null
  const activeCagrPp = cagrBPct != null && benchBCagrPct != null ? cagrBPct - benchBCagrPct : null
  const totalSharpeB = selectedStrategy?.total_sharpe_b ?? report?.total_sharpe_stage_b ?? null
  const excessIrB = selectedStrategy?.excess_ir_b ?? report?.excess_ir_stage_b ?? report?.dev_hac_stage_b?.sr_ann ?? null
  const sharpeB = totalSharpeB ?? excessIrB
  const tearsheetMinDdPct = (() => {
    const arr = tearsheet?.series?.underwater_dd_b
    if (!arr || arr.length === 0) return null
    let maxMag = 0
    let found = false
    for (const v of arr) {
      if (typeof v === 'number' && Number.isFinite(v)) {
        found = true
        const mag = Math.abs(v)
        if (mag > maxMag) maxMag = mag
      }
    }
    if (!found) return null
    return maxMag <= 1.0001 ? maxMag * 100 : maxMag
  })()
  const mddBPct =
    selectedStrategy?.max_dd_pct != null && Number.isFinite(selectedStrategy.max_dd_pct)
      ? Math.abs(selectedStrategy.max_dd_pct)
      : report?.mdd_strat_dev_stage_b_frac != null
        ? Math.abs(report.mdd_strat_dev_stage_b_frac) * 100
        : tearsheetMinDdPct
  const benchBMddPct = report?.dev_benchmark?.mdd_b_stage_b_frac != null ? Math.abs(report.dev_benchmark.mdd_b_stage_b_frac) * 100 : null

  const mechanismSummary = (() => {
    if (!selectedStrategy) return ''
    const desc = readStrategyDescription(selectedStrategy)
    if (desc) return desc
    const def = selectedStrategy.definition ?? {}
    const regime = (def.regime as Record<string, unknown> | undefined) ?? {}
    const symbols = readStrategySymbols(selectedStrategy)
    const sigStr =
      regime.mode === 'vote_ladder' && Array.isArray(regime.votes)
        ? `多信号投票（${regime.votes.map(summarizeSignalNode).join(' | ')}）`
        : summarizeSignalNode(regime.signal)
    return `${STRATEGY_OBJECTIVE_META[selectedStrategy.objective_enum].shortLabel} · 标的 ${symbols.slice(0, 4).join('/') || '—'} · 规则 ${sigStr}`
  })()

  const stabilitySummary = (() => {
    const wf = report?.walk_forward
    if (wf && wf.folds.length > 0) {
      return {
        headline: `滚动 ${wf.passed_folds}/${wf.folds.length} 折通过`,
        sub:
          report?.oos_pass != null
            ? `OOS ${report.oos_pass ? '已通过' : '未通过'}`
            : '样本外封存中',
      }
    }
    if (report?.oos_pass != null) {
      return {
        headline: report.oos_pass ? '样本外已验证' : '样本外未通过',
        sub: sharpeB != null ? `Dev 夏普 ${fmtFixed(sharpeB, 2, true)}` : '已揭封核验',
      }
    }
    return {
      headline: sharpeB != null ? `Dev 夏普 ${fmtFixed(sharpeB, 2, true)}` : '待多周期核验',
      sub: `OOS 额度 ${selectedStrategy?.lineage_peeks_used ?? 0}/${STRATEGY_MAX_OOS_PEEKS}`,
    }
  })()

  const singleStatusBadge = !selectedStrategy
    ? null
    : selectedStrategy.status === 'promoted'
      ? { tone: 'pos' as const, label: '已晋升 · 实时生效' }
      : canPromote
        ? { tone: 'info' as const, label: '样本外达标 · 待 CLI 晋升' }
        : selectedStrategy.promote_eligible
          ? { tone: 'info' as const, label: '样本内达标 · 可检验样本外' }
          : { tone: 'neutral' as const, label: '晋升门控未齐' }

  const specAndGateDetails: MethodologyItem[] = selectedStrategy
    ? [
        {
          label: '策略状态与标的层级',
          detail: `${STRATEGY_STATUS_META[selectedStrategy.status].label} · ${STRATEGY_DATA_TIER_META[selectedStrategy.data_tier].label} · ${STRATEGY_OBJECTIVE_META[selectedStrategy.objective_enum].shortLabel}${selectedStrategy.survivorship_unverified ? ' · 成分未校验幸存者偏差' : ''}`,
        },
        ...(readStrategyDescription(selectedStrategy)
          ? [{ label: '策略逻辑说明', detail: readStrategyDescription(selectedStrategy) }]
          : []),
        ...(blockReason && selectedStrategy.status !== 'promoted'
          ? [
              {
                label: '晋升门控说明',
                detail: `${blockReason}${selectedStrategy.promote_recheck_after ? ` · 182日复检解锁 ${selectedStrategy.promote_recheck_after}` : ''}`,
              },
            ]
          : []),
        {
          label: '规格与审计溯源',
          detail: `标识 ${selectedStrategy.key} v${selectedStrategy.version} · 哈希 ${selectedStrategy.spec_hash.slice(0, 12)} · 假设族 ${selectedStrategy.hypothesis_family ?? '未派生'} · 样本外额度 ${selectedStrategy.lineage_peeks_used}/${STRATEGY_MAX_OOS_PEEKS}`,
        },
      ]
    : []

  const tearsheetVerdictHeadline = selectedStrategy
    ? `Stage B 含摩擦年化 ${fmtPctVal(cagrBPct, 1, true)}（相对基准 ${fmtPpVal(activeCagrPp, 1, true)}），最大回撤 ${mddBPct != null ? `-${mddBPct.toFixed(1)}%` : '—'}（基准 ${benchBMddPct != null ? `-${benchBMddPct.toFixed(0)}%` : '—'}）`
    : undefined

  return (
    <div className="flex flex-col gap-4">
      {!chainValid && chainErrors.length > 0 && (
        <div role="alert" className="rounded-xl border border-neg/40 bg-neg/12 px-4 py-2.5 text-xs text-neg">
          <div className="font-semibold">不可篡改账本校验告警（已锁死晋升）：{chainErrors[0]}</div>
        </div>
      )}

      {/* Mount ONLY ONE StrategyDirectory at a time (mode toggle: table vs rail) to prevent duplicate `/` & `j`/`k` hotkey listeners! */}
      {fullTableOpen && (
        <div className="flex flex-col gap-2">
          <div className="flex items-center justify-end">
            <button
              type="button"
              onClick={() => setFullTableOpen(false)}
              className="inline-flex items-center gap-1 rounded-md border border-border-strong bg-surface px-2.5 py-1 text-xs text-secondary hover:bg-hover hover:text-primary"
            >
              <X className="h-3.5 w-3.5" aria-hidden="true" />
              <span>关闭完整排行表</span>
            </button>
          </div>
          <StrategyDirectory
            variant="table"
            groups={groups}
            families={families}
            protocolVersion={listQuery.data.protocol_version}
            selectedGroupKey={selectedGroup?.key ?? null}
            blockFilter={blockFilter}
            onBlockFilterChange={setBlockFilter}
            onSelectStrategy={(key) => {
              selectTarget(key)
              setFullTableOpen(false)
            }}
            overlayIds={validOverlayIds}
            onOverlayIdsChange={setOverlayIds}
          />
        </div>
      )}

      {/* Main Grid: Sticky 276px Left Rail (unmounted while fullTableOpen) + 3-Layer Progressive Disclosure Workspace */}
      <div
        className={cn(
          'grid grid-cols-1 gap-5',
          !fullTableOpen && 'xl:grid-cols-[276px_minmax(0,1fr)]',
        )}
      >
        {!fullTableOpen && (
          <StrategyDirectory
            variant="rail"
            groups={groups}
            families={families}
            protocolVersion={listQuery.data.protocol_version}
            selectedGroupKey={selectedGroup?.key ?? null}
            blockFilter={blockFilter}
            onBlockFilterChange={setBlockFilter}
            onSelectStrategy={(key) => selectTarget(key)}
            overlayIds={validOverlayIds}
            onOverlayIdsChange={setOverlayIds}
            onOpenFullTable={() => setFullTableOpen(true)}
          />
        )}

        <section aria-label="策略验证工作区" className="flex min-w-0 flex-col gap-4">
          {/* Integrated Loop (b) Nightly Research Inbox & Promote-Ready OOS Unseal Queue */}
          <ResearchInboxPanel
            onSelectStrategyById={selectStrategyById}
            onSelectEventById={onSelectEventById}
          />

          {/* 2-Pane Multi-Strategy Portfolio Combiner sits prominently when 2-5 strategies are checked */}
          {validOverlayIds.length >= 2 && (
            <StrategyCombinerCard
              ids={validOverlayIds}
              rowMap={enrichedRowMap}
              onClear={() => setOverlayIds([])}
            />
          )}

          {!selectedStrategy || !selectedGroup ? (
            <div className="tb-plate flex flex-col items-center gap-2 border-dashed p-8 text-center text-xs text-secondary">
              <p className="text-sm font-semibold text-primary">声明式量化策略验证工作区（只读）</p>
              <p>
                请通过 CLI（<code className="font-mono text-primary">tb strategies qualify --spec ... --commit</code>）提交策略与蒙特卡洛压测。
              </p>
              {totalTrials > 0 && (
                <button
                  type="button"
                  onClick={openStrategyLedger}
                  className="mt-1 inline-flex items-center gap-1 text-xs font-medium text-info hover:underline"
                >
                  <span>前往策略不可篡改账本 ({totalTrials})</span>
                  <ArrowRight className="h-3.5 w-3.5" />
                </button>
              )}
            </div>
          ) : (
            <>
              {/* Lifted Research-Pool Failure-Reason Summary Banner (clickable filter chips) */}
              {researchBlockSummary.blocks.length > 0 && (
                <div
                  data-testid="strategy-block-reason-banner"
                  className="tb-porcelain flex flex-wrap items-center gap-2 px-4 py-2.5 text-xs tabular-nums"
                >
                  <span className="font-semibold text-primary">
                    {researchBlockSummary.liveCount}/{researchBlockSummary.total} 实盘
                  </span>
                  <span className="text-muted">·</span>
                  <span className="text-secondary">
                    待解封 {researchBlockSummary.readyCount} · 卡点分布：
                  </span>
                  {researchBlockSummary.blocks.map((blk) => {
                    const active = blockFilter === blk.code
                    return (
                      <button
                        key={blk.code}
                        type="button"
                        aria-pressed={active}
                        onClick={() => setBlockFilter((cur) => (cur === blk.code ? null : blk.code))}
                        className={cn(
                          'inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-xs transition-colors',
                          active
                            ? 'border-warn/50 bg-warn/[0.14] font-medium text-warn'
                            : 'border-border bg-elevated text-secondary hover:border-warn/40 hover:text-primary',
                        )}
                      >
                        <span>{blk.label}</span>
                        <span className="font-mono font-semibold">{blk.count}</span>
                      </button>
                    )
                  })}
                  {blockFilter && (
                    <button
                      type="button"
                      onClick={() => setBlockFilter(null)}
                      className="ml-auto text-xs font-medium text-info hover:underline"
                    >
                      清除筛选
                    </button>
                  )}
                </div>
              )}

              {/* LAYER 1 (Default Open): 3-Second Plain-Chinese Strategy Card + 4 Health Tiles + Lineage + DSH */}
              <div
                aria-label="策略核心概览带"
                className="tb-plate flex flex-col gap-3 px-4 py-3.5 text-xs"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex min-w-0 flex-wrap items-center gap-2">
                    <h2 className="tb-hero-metallic truncate text-heading font-semibold tracking-tight">
                      {readStrategyName(selectedStrategy)}
                    </h2>
                    {singleStatusBadge && (
                      <StatusBadge tone={singleStatusBadge.tone}>
                        {selectedStrategy.status === 'promoted' && <ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" />}
                        <span>{singleStatusBadge.label}</span>
                      </StatusBadge>
                    )}
                    {selectedGroup.versions.length > 1 && (
                      <div className="inline-flex items-center gap-1">
                        <GitBranch className="h-3.5 w-3.5 text-muted" aria-hidden="true" />
                        {selectedGroup.versions.map((ver) => (
                          <button
                            key={ver.id}
                            type="button"
                            onClick={() => selectTarget(ver.key, ver.version, activeTab)}
                            className={cn(
                              'rounded border px-1.5 py-0.5 font-mono text-xs',
                              ver.id === selectedStrategy.id
                                ? 'border-warn/45 bg-warn/14 text-warn'
                                : 'border-border bg-elevated text-secondary hover:text-primary',
                            )}
                          >
                            v{ver.version}
                          </button>
                        ))}
                      </div>
                    )}
                  </div>

                  <div className="flex shrink-0 flex-wrap items-center gap-2">
                    <button
                      type="button"
                      onClick={() =>
                        openCopilot({
                          prompt: `请诊断当前策略「${readStrategyName(selectedStrategy)} (${selectedStrategy.key} v${selectedStrategy.version})」的收益、回撤、换年代稳健性与当前门控卡点，给我 3 条具体且不违反防过拟合纪律的改进思路。`,
                        })
                      }
                      className="inline-flex h-7 items-center gap-1.5 rounded-md border border-warn/35 bg-warn/[0.08] px-2.5 text-xs font-medium text-primary transition-colors hover:border-warn/60 hover:bg-warn/[0.14]"
                    >
                      <span>问 {AI_NAME}：怎么改进？</span>
                    </button>
                    <MethodologyPopover
                      label="规格与门控详情"
                      title={`${readStrategyName(selectedStrategy)} · 规格与门控详情`}
                      items={specAndGateDetails}
                    />
                  </div>
                </div>

                {/* 1-Line Plain-Chinese Mechanism + Clickable Upstream Event Lineage Pills */}
                <div className="flex flex-wrap items-center gap-2 text-xs text-secondary">
                  <p className="min-w-0 flex-1 leading-relaxed">{mechanismSummary}</p>
                  {lineageEventPills.map((ev) => (
                    <button
                      key={`dep-ev-${ev.key}`}
                      type="button"
                      data-testid={`strategy-lineage-event-${ev.key}`}
                      onClick={() => {
                        if (ev.id != null && ev.id > 0 && onSelectEventById) {
                          onSelectEventById(ev.id)
                        } else if (onSelectEventByKey) {
                          onSelectEventByKey(ev.key, ev.version ?? undefined)
                        }
                      }}
                      className="inline-flex shrink-0 items-center gap-1 rounded border border-warn/35 bg-warn/10 px-2 py-0.5 text-xs font-medium text-warn transition-colors hover:border-warn/60 hover:bg-warn/18"
                    >
                      <Link2 className="h-3 w-3 shrink-0" aria-hidden="true" />
                      <span>依赖事件 {ev.name}</span>
                      <ArrowUpRight className="h-3 w-3 shrink-0" aria-hidden="true" />
                    </button>
                  ))}
                </div>

                {/* 4 Plain-Chinese Health Tiles (`赚不赚钱` · `抗不抗跌` · `换年代灵不灵` · `当前卡点`) */}
                <div
                  aria-label="策略四维白话体检"
                  className="grid grid-cols-2 gap-2.5 border-t border-border pt-2.5 lg:grid-cols-4 tabular-nums"
                >
                  <div className="tb-porcelain flex flex-col gap-0.5 px-3 py-2.5">
                    <span className="text-xs text-secondary">赚不赚钱</span>
                    <div className="flex items-baseline gap-1.5 font-mono">
                      <span
                        className={cn(
                          'text-sm font-semibold',
                          cagrBPct == null ? 'text-muted' : cagrBPct >= 0 ? 'text-pos' : 'text-neg',
                        )}
                      >
                        {fmtPctVal(cagrBPct, 2, true)}
                      </span>
                      {activeCagrPp != null && (
                        <span className={cn('text-xs', activeCagrPp >= 0 ? 'text-pos/80' : 'text-neg/80')}>
                          {fmtPpVal(activeCagrPp, 1, true)}
                        </span>
                      )}
                    </div>
                    <span data-testid="strategy-sharpe-ir-line" className="font-mono text-xs text-muted">
                      年化 CAGR · 总夏普 {fmtFixed(totalSharpeB, 2, true)} · 超额 IR {fmtFixed(excessIrB, 2, true)}
                    </span>
                  </div>

                  <div className="tb-porcelain flex flex-col gap-0.5 px-3 py-2.5">
                    <span className="text-xs text-secondary">抗不抗跌</span>
                    <div className="flex items-baseline gap-1.5 font-mono">
                      <span className={cn('text-sm font-semibold', mddBPct != null ? 'text-neg' : 'text-muted')}>
                        {mddBPct != null ? `-${mddBPct.toFixed(1)}%` : '—'}
                      </span>
                      {benchBMddPct != null && <span className="text-xs text-muted">基准 -{benchBMddPct.toFixed(0)}%</span>}
                    </div>
                    <span className="text-xs text-muted">
                      {maxTolerableDdPct != null
                        ? `最大回撤 MaxDD · 红线 -${maxTolerableDdPct.toFixed(0)}%`
                        : '含摩擦最大回撤 MaxDD'}
                    </span>
                  </div>

                  <div className="tb-porcelain flex flex-col gap-0.5 px-3 py-2.5">
                    <span className="text-xs text-secondary">换年代灵不灵</span>
                    <span className="font-mono text-sm font-semibold text-primary">{stabilitySummary.headline}</span>
                    <span className="text-xs text-muted">{stabilitySummary.sub}</span>
                  </div>

                  <div className="tb-porcelain flex flex-col gap-1.5 px-3 py-2.5">
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-xs text-secondary">当前卡点</span>
                      <div className="inline-flex items-center gap-1.5">
                        {gateProgress && (
                          <span
                            className="inline-flex items-center gap-0.5"
                            aria-label={`门控进度 ${gateProgress.passedCount}/${gateProgress.totalCount}`}
                          >
                            {gateProgress.gates.map((g) => (
                              <span
                                key={g.id}
                                title={`${g.label}: ${g.observedLabel}`}
                                className={cn(
                                  'inline-block h-2 w-1.5 rounded-[1px]',
                                  g.status === 'pass' ? 'bg-pos' : g.status === 'fail' ? 'bg-neg/75' : 'bg-slate-900/[0.12]',
                                )}
                              />
                            ))}
                          </span>
                        )}
                        <strong
                          className={cn(
                            'font-mono text-xs',
                            gateProgress && gateProgress.passedCount === gateProgress.totalCount
                              ? 'text-pos'
                              : gateProgress && gateProgress.passedCount >= 6
                                ? 'text-warn'
                                : 'text-neg',
                          )}
                        >
                          {gateProgress ? `${gateProgress.passedCount}/${gateProgress.totalCount}` : '—'}
                        </strong>
                      </div>
                    </div>
                    <span
                      className={cn(
                        'break-words text-xs leading-relaxed font-semibold',
                        selectedStrategy.status === 'promoted'
                          ? 'text-pos'
                          : selectedStrategy.promote_eligible || canPromote
                            ? 'text-info'
                            : 'text-warn',
                      )}
                    >
                      {selectedStrategy.status === 'promoted'
                        ? '已实盘运行'
                        : canPromote
                          ? '待人工 CLI 晋升'
                          : blockReason || '待探索验证'}
                    </span>
                    <div className="flex flex-wrap items-center justify-between gap-1.5 text-xs text-muted">
                      <span>
                        {selectedStrategy.promote_recheck_after
                          ? `复检解锁 ${selectedStrategy.promote_recheck_after}`
                          : `OOS 查看 ${selectedStrategy.lineage_peeks_used}/${STRATEGY_MAX_OOS_PEEKS}`}
                      </span>
                      {selectedStrategy.status !== 'promoted' && (
                        <button
                          type="button"
                          onClick={() => {
                            const cmd = `tb strategies qualify --spec ${selectedStrategy.key}.json --commit`
                            void navigator.clipboard?.writeText(cmd).then(() => {
                              setCopiedCli(true)
                              setTimeout(() => setCopiedCli(false), 1800)
                            })
                          }}
                          className="inline-flex items-center gap-1 rounded border border-border-strong bg-surface px-1.5 py-0.5 font-mono text-xs text-info hover:bg-hover"
                          title={`复制 tb strategies qualify --spec ${selectedStrategy.key}.json --commit`}
                        >
                          {copiedCli ? <Check className="h-3 w-3 text-pos" aria-hidden="true" /> : <Copy className="h-3 w-3" aria-hidden="true" />}
                          <span>{copiedCli ? '已复制' : '复制 qualify'}</span>
                        </button>
                      )}
                    </div>
                  </div>
                </div>
              </div>

              {/* Hero Sub-View Switcher: Backtest | Monte Carlo Showcase | Stress & Crisis */}
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div
                  role="group"
                  aria-label="策略详情子视图"
                  className="inline-flex flex-wrap items-center gap-0.5 rounded-full border border-border bg-surface/70 p-0.5"
                >
                  <button
                    type="button"
                    aria-pressed={activeTab === 'tearsheet'}
                    onClick={() => switchDetailTab('tearsheet')}
                    className={cn(
                      'inline-flex items-center gap-1.5 rounded-full px-3.5 py-1 text-table transition-all',
                      activeTab === 'tearsheet'
                        ? 'bg-elevated font-medium text-primary shadow-[inset_0_1px_0_rgba(255,245,224,0.14)] ring-1 ring-inset ring-warn/30'
                        : 'text-secondary hover:text-primary',
                    )}
                  >
                    <LineChart className="h-3.5 w-3.5 text-pos" aria-hidden="true" />
                    <span>回测对比与曲线</span>
                  </button>
                  <button
                    type="button"
                    aria-pressed={activeTab === 'mc_signal'}
                    aria-label={mcRunCount > 0 ? `蒙特卡洛模拟 (${mcRunCount})` : '蒙特卡洛模拟'}
                    onClick={() => switchDetailTab('mc_signal')}
                    className={cn(
                      'inline-flex items-center gap-1.5 rounded-full px-3.5 py-1 text-table transition-all',
                      activeTab === 'mc_signal'
                        ? 'bg-elevated font-medium text-info shadow-[inset_0_1px_0_rgba(255,245,224,0.14)] ring-1 ring-inset ring-warn/30'
                        : 'text-secondary hover:text-primary',
                    )}
                  >
                    <Dices className="h-3.5 w-3.5 text-info" aria-hidden="true" />
                    <span>蒙特卡洛模拟</span>
                    <span
                      aria-hidden="true"
                      className={cn(
                        'rounded-full px-1.5 py-0 font-mono text-xs tabular-nums',
                        mcRunCount > 0 ? 'bg-warn/[0.14] text-warn' : 'bg-elevated/70 text-muted',
                      )}
                    >
                      {mcRunCount}
                    </span>
                  </button>
                  <button
                    type="button"
                    aria-pressed={activeTab === 'friction_regime'}
                    onClick={() => switchDetailTab('friction_regime')}
                    className={cn(
                      'inline-flex items-center gap-1.5 rounded-full px-3.5 py-1 text-table transition-all',
                      activeTab === 'friction_regime'
                        ? 'bg-elevated font-medium text-primary shadow-[inset_0_1px_0_rgba(255,245,224,0.14)] ring-1 ring-inset ring-warn/30'
                        : 'text-secondary hover:text-primary',
                    )}
                  >
                    <Flame className="h-3.5 w-3.5 text-warn" aria-hidden="true" />
                    <span>压力与危机</span>
                  </button>
                </div>
              </div>

              {/* LAYER 2 (Default Open): Live Target Exposure Signal + 1 Hero Interactive Tearsheet inside <TelemetryPlate> */}
              {activeTab === 'tearsheet' && (
                <div className="flex flex-col gap-4">
                  <StrategySignalCard
                    key={`sig-${selectedStrategy.id}`}
                    strategyId={selectedStrategy.id}
                    strategyKey={selectedStrategy.key}
                    version={selectedStrategy.version}
                    strategyStatus={selectedStrategy.status}
                  />
                  <TelemetryPlate
                    title="策略净值、回撤与仓位暴露"
                    subtitle={`${selectedStrategy.key} v${selectedStrategy.version}`}
                    verdictHeadline={tearsheetVerdictHeadline}
                    verdictTone={activeCagrPp != null && activeCagrPp >= 0 ? 'pos' : 'warn'}
                    explainerTitle="策略净值与暴露曲线 · 怎么看"
                    explainerSteps={TEARSHEET_EXPLAINER}
                    chartFocus={{
                      chartId: `strategy-tearsheet-${selectedStrategy.id}`,
                      title: `${readStrategyName(selectedStrategy)} 净值与回撤曲线`,
                      summaryMetrics: {
                        cagr_b_pct: cagrBPct,
                        total_sharpe_b: totalSharpeB,
                        excess_ir_b: excessIrB,
                        mdd_b_pct: mddBPct,
                      },
                    }}
                  >
                    <StrategyTearsheetChart
                      embedded
                      tearsheet={tearsheet}
                      isPending={tearsheetQuery.isPending}
                      isError={tearsheetQuery.isError}
                      freq={tearsheetFreq}
                      onFreqChange={setTearsheetFreq}
                      maxTolerableDdPct={maxTolerableDdPct}
                    />
                  </TelemetryPlate>

                  {/* LAYER 3 (Default Collapsed Accordion): Academic Statistical Audit Matrix + Hard Gates */}
                  <Disclosure
                    ariaLabel="专家统计审计折叠区"
                    label={`专家统计审计 · ${gateProgress ? `${gateProgress.totalCount} 项硬门控` : '硬门控'} / DSR / HAC / 参数高原 / WF`}
                    summary={`门控 ${gateProgress ? `${gateProgress.passedCount}/${gateProgress.totalCount}` : '—'} · 日历 ${tearsheet?.calendar_returns?.length ?? 0} 年 · 调仓 ${tearsheet?.blotter_total_events ?? tearsheet?.blotter?.length ?? 0} 次`}
                    badge={
                      gateProgress ? (
                        <StatusBadge tone={gateProgress.passedCount === gateProgress.totalCount ? 'pos' : 'neutral'}>
                          {gateProgress.passedCount}/{gateProgress.totalCount} 门控
                        </StatusBadge>
                      ) : undefined
                    }
                    defaultOpen={false}
                  >
                    <div className="flex flex-col gap-4 p-4">
                      <BacktestComparisonMatrix
                        key={`bcm-${selectedStrategy.id}`}
                        strategyId={selectedStrategy.id}
                        report={report}
                        maxTolerableDdPct={maxTolerableDdPct}
                        onOpenStressTab={() => switchDetailTab('friction_regime')}
                      />
                      <StrategyGateFunnel strategy={selectedStrategy} report={report} familyFdr={familyFdr} />
                      <MonthlyReturnHeatmap rows={tearsheet?.calendar_returns} isPending={tearsheetQuery.isPending} />
                      <RollingDiagnosticsStrip series={tearsheet?.series} isPending={tearsheetQuery.isPending} />
                      <RebalanceBlotterPanel
                        topDrawdowns={tearsheet?.top_drawdowns}
                        blotter={tearsheet?.blotter}
                        blotterTotalEvents={tearsheet?.blotter_total_events}
                        legAttribution={tearsheet?.leg_attribution}
                        symbols={tearsheet?.symbols ?? readStrategySymbols(selectedStrategy)}
                        isPending={tearsheetQuery.isPending}
                      />
                    </div>
                  </Disclosure>
                </div>
              )}

              {/* Sub-View 2: Live Interactive Monte Carlo Studio */}
              {activeTab === 'mc_signal' && (
                <div className="flex flex-col gap-4">
                  <TelemetryPlate
                    title="蒙特卡洛压力测试与实时试跑"
                    subtitle={`${selectedStrategy.key} v${selectedStrategy.version}`}
                    verdictHeadline={
                      mcRunCount > 0
                        ? `已保存 ${mcRunCount} 组模拟快照 · ${maxTolerableDdPct != null ? `容忍回撤红线 -${maxTolerableDdPct.toFixed(0)}%` : '支持 1,000 条实时经验路径'}`
                        : '尚无已保存模拟快照 · 点击试跑生成 1,000 条经验路径'
                    }
                    verdictTone={mcRunCount > 0 ? 'info' : 'neutral'}
                    explainerTitle="蒙特卡洛路径扇形与直方图 · 怎么看"
                    explainerSteps={MC_EXPLAINER}
                    chartFocus={{
                      chartId: `strategy-mc-${selectedStrategy.id}`,
                      title: `${readStrategyName(selectedStrategy)} 蒙特卡洛尾部风险压测`,
                      summaryMetrics: {
                        saved_runs: mcRunCount,
                        max_tolerable_dd_pct: maxTolerableDdPct ?? null,
                      },
                    }}
                  >
                    <MonteCarloPanel
                      key={`mc-${selectedStrategy.id}`}
                      strategyId={selectedStrategy.id}
                      strategyKey={selectedStrategy.key}
                      version={selectedStrategy.version}
                      tearsheetSeries={tearsheet?.freq === 'daily' ? tearsheet.series : null}
                      tearsheetFreq={tearsheet?.freq ?? tearsheetFreq}
                      maxTolerableDdPct={maxTolerableDdPct}
                    />
                  </TelemetryPlate>
                </div>
              )}

              {/* Sub-View 3: Stress & Crisis Deep Dive */}
              {activeTab === 'friction_regime' && (
                <TelemetryPlate
                  title="摩擦衰减、危机解剖与四态波动稳定性"
                  subtitle={`${selectedStrategy.key} v${selectedStrategy.version}`}
                  verdictHeadline={
                    report?.walk_forward?.folds.length
                      ? `滚动 ${report.walk_forward.passed_folds}/${report.walk_forward.folds.length} 折通过 · 检验滑点放大与四大历史危机回撤衰减`
                      : '检验滑点放大、延迟调仓与四大历史危机回撤衰减'
                  }
                  verdictTone={report?.walk_forward?.passed ? 'pos' : 'neutral'}
                  explainerTitle="压力测试与危机解剖 · 怎么看"
                  explainerSteps={STRESS_EXPLAINER}
                  chartFocus={{
                    chartId: `strategy-stress-${selectedStrategy.id}`,
                    title: `${readStrategyName(selectedStrategy)} 压力与危机分期表现`,
                  }}
                >
                  <StrategyStressView
                    strategyId={selectedStrategy.id}
                    strategyKey={selectedStrategy.key}
                    report={report}
                    definition={selectedStrategy.definition}
                  />
                </TelemetryPlate>
              )}

              {/* Collapsed Read-Only Spec & Audit Footer */}
              <StrategySpecBar
                key={`spec-${selectedStrategy.id}`}
                strategy={selectedStrategy}
                d3Config={d3Config}
                referencedEvents={referencedEventsFromDef}
              />
            </>
          )}
        </section>
      </div>
    </div>
  )
}

function StrategySpecBar({
  strategy,
  d3Config,
  referencedEvents,
}: {
  strategy: StrategyRecordModel
  d3Config: ReturnType<typeof readStrategyD3Config>
  referencedEvents: ReturnType<typeof extractReferencedEvents>
}) {
  const def = strategy.definition ?? {}
  const regime = (def.regime as Record<string, unknown> | undefined) ?? {}
  const execution = (def.execution as Record<string, unknown> | undefined) ?? {}
  const hysteresis = (def.hysteresis as Record<string, unknown> | undefined) ?? {}
  const stops = (def.stops as Record<string, unknown> | undefined) ?? null
  const rawCadence = execution.rebalance_cadence ?? def.rebalance_cadence
  const rawBand = execution.rebalance_band ?? def.rebalance_band
  const rebalanceCadence = typeof rawCadence === 'string' && rawCadence.trim() ? rawCadence.trim() : null
  const rebalanceBand = typeof rawBand === 'number' && Number.isFinite(rawBand) ? rawBand : null
  const rebalanceTag =
    rebalanceCadence || rebalanceBand != null
      ? `调仓 ${fmtRebalanceCadence(rebalanceCadence)}${rebalanceBand != null ? ` ±${Math.round(rebalanceBand * 100)}%` : ''}`
      : null
  const execTag = `${fmtFillConvention(String(execution.fill_convention ?? 'next_open'))} · ${fmtCashYield(String(execution.cash_yield ?? 'US3M'))}`
  const stopsMode = stops && typeof (stops.mode ?? stops.kind) === 'string' ? String(stops.mode ?? stops.kind) : null
  const stopsText =
    stops && stopsMode
      ? stopsMode === 'atr_trail'
        ? `ATR 跟踪止损 (${String(stops.k_atr ?? stops.atr_mult ?? 3)}×ATR(${String(stops.atr_window ?? 14)}))`
        : stopsMode === 'fixed_dd_stop'
          ? `固定回撤止损 (-${String(stops.dd_threshold_pct ?? '?')}%)`
          : stopsMode
      : null
  const symbols = readStrategySymbols(strategy)
  const objMeta = STRATEGY_OBJECTIVE_META[strategy.objective_enum]
  const rbMeta = STRATEGY_RETURN_BASIS_META[strategy.return_basis]
  const regimeExpr =
    regime.mode === 'vote_ladder' && Array.isArray(regime.votes)
      ? `多信号投票[${regime.votes.map(summarizeSignalNode).join(' | ')}]`
      : summarizeSignalNode(regime.signal)
  const ladder = Array.isArray(regime.exposure_ladder) ? regime.exposure_ladder.filter((x): x is number => typeof x === 'number') : []

  const summary = [
    objMeta.shortLabel,
    rbMeta.shortLabel,
    execTag,
    `${symbols.slice(0, 3).join(',')}${symbols.length > 3 ? ` +${symbols.length - 3}` : ''} (${symbols.length})`,
    ...(rebalanceTag ? [rebalanceTag] : []),
    ...(d3Config.defensiveAsset ? [`避险 ${d3Config.defensiveAsset}`] : []),
    ...(d3Config.exitRankBuffer != null ? [`轮动缓冲 ${d3Config.exitRankBuffer}`] : []),
    ...(d3Config.maxTolerableDdPct != null ? [`回撤红线 -${d3Config.maxTolerableDdPct.toFixed(0)}%`] : []),
    ...(referencedEvents.length > 0 ? [`上游事件 ${referencedEvents.length}`] : []),
  ].join(' · ')

  return (
    <Disclosure ariaLabel="策略规格定义卡" label="策略规则摘要与技术审计" summary={summary}>
      <div className="flex flex-col gap-3 p-3.5 text-xs">
        <div className="grid gap-2.5 md:grid-cols-2 xl:grid-cols-4">
          <div className="tb-porcelain p-2.5">
            <div className="text-muted">状态信号与暴露阶梯</div>
            <div className="mt-1 break-words font-mono text-primary">{regimeExpr}</div>
            <div className="mt-1 text-secondary">阶梯：[{ladder.map((x) => fmtExposurePct(x)).join(' → ') || '—'}]</div>
          </div>
          <div className="tb-porcelain p-2.5">
            <div className="text-muted">滞后状态机与止损/轮动</div>
            <div className="mt-1 font-mono text-primary">
              确认 {String(hysteresis.persist_days ?? 1)}日 · 持仓 {String(hysteresis.min_hold_days ?? 0)}日 · 冷却{' '}
              {String(hysteresis.cooldown_days ?? 0)}日
            </div>
            <div className="mt-1 text-secondary">
              {stopsText
                ? `止损：${stopsText}`
                : d3Config.exitRankBuffer != null
                  ? `轮动退出缓冲：${d3Config.exitRankBuffer}`
                  : `标的池：${symbols.join(', ') || '—'}`}
            </div>
          </div>
          <div className="tb-porcelain p-2.5">
            <div className="text-muted">执行成本与避险资产</div>
            <div className="mt-1 font-mono text-primary">
              {execTag} · 佣{String(execution.commission_bps ?? 1)}/差{String(execution.spread_bps ?? 2)}/滑
              {String(execution.slippage_bps ?? 3)}bps
            </div>
            <div className="mt-1 text-secondary">
              避险资产：{d3Config.defensiveAsset ?? '现金'}{' '}
              {d3Config.maxTolerableDdPct != null ? `· 回撤红线 -${d3Config.maxTolerableDdPct.toFixed(0)}%` : ''}
            </div>
          </div>
          <div className="tb-porcelain p-2.5">
            <div className="text-muted">上游事件血缘</div>
            {referencedEvents.length === 0 ? (
              <div className="mt-1 text-secondary">纯行情原语策略（无外部事件引用）</div>
            ) : (
              <div className="mt-1 flex flex-col gap-1 font-mono text-primary">
                {referencedEvents.map((ref) => (
                  <span key={`${ref.event_key}-${ref.is_exit_ref ? 'exit' : 'in'}`} className="inline-flex flex-wrap items-center gap-1">
                    <Link2 className="h-3.5 w-3.5 text-info" />
                    <span>
                      {ref.event_key} {formatEventVersionTag(ref.event_version)}
                    </span>
                    {ref.event_spec_hash && <span className="text-muted">#{ref.event_spec_hash.slice(0, 10)}</span>}
                    {ref.hold_days != null && <span className="text-secondary">持有 {ref.hold_days}日</span>}
                  </span>
                ))}
              </div>
            )}
          </div>
        </div>
        <details className="rounded border border-border bg-canvas/70">
          <summary className="cursor-pointer select-none px-3 py-2 text-xs font-medium text-secondary hover:text-primary">
            查看原始规格 JSON（高级调试）
          </summary>
          <pre className="max-h-64 overflow-auto border-t border-border bg-canvas p-3 font-mono text-xs text-primary">
            {JSON.stringify(def, null, 2)}
          </pre>
        </details>
      </div>
    </Disclosure>
  )
}
