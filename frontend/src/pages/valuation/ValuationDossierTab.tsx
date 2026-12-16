import { useQuery } from '@tanstack/react-query'
import { ExternalLink, ShieldCheck } from 'lucide-react'
import { type DossierViewResponse, type LiveTriggerEvalModel, dossierVersionQuery, dossierVersionsQuery } from '@/api/queries'
import { Disclosure, StatusBadge, type StatusBadgeTone } from '@/components/Primitives'
import { changeColor, price } from '@/lib/format'
import { cn } from '@/lib/utils'
import { diffDossierVersions, fmtSignedPct, isSafeHttpsUrl, METHOD_LABELS } from './helpers'

const EFFECT_META: Record<LiveTriggerEvalModel['effect'], { label: string; tone: StatusBadgeTone }> = {
  invalidate: { label: '失效', tone: 'neg' },
  rerate_down: { label: '下修', tone: 'warn' },
  rerate_up: { label: '上修', tone: 'pos' },
}
const STATE_META: Record<LiveTriggerEvalModel['state'], { icon: string; label: string; tone: StatusBadgeTone }> = {
  fired: { icon: '●', label: '已触发', tone: 'neg' },
  armed: { icon: '○', label: '待命', tone: 'neutral' },
  unknown: { icon: '◌', label: '未知（数据缺失）', tone: 'stale' },
  review_due: { icon: '◷', label: '待复核', tone: 'warn' },
  manual: { icon: '◇', label: '人工', tone: 'neutral' },
}
const TRIGGER_RANK: Record<LiveTriggerEvalModel['state'], number> = { fired: 0, review_due: 1, armed: 2, manual: 3, unknown: 4 }
const SKEW_META: Record<'up' | 'down' | 'binary', { label: string; tone: StatusBadgeTone }> = {
  up: { label: '偏上行', tone: 'pos' },
  down: { label: '偏下行', tone: 'neg' },
  binary: { label: '双向事件', tone: 'warn' },
}
const OP_LABEL: Record<string, string> = { gt: '>', ge: '≥', lt: '<', le: '≤', eq: '=', ne: '≠' }

const TRIGGER_METRIC_LABELS: Record<string, string> = {
  pe_percentile_5y: 'PE 5Y 分位',
  pb_percentile_5y: 'PB 5Y 分位',
  ps_percentile_5y: 'PS 5Y 分位',
  ttm_pe: 'TTM PE',
  forward_pe_fy1: '前瞻 PE (FY1)',
  forward_pe_fy2: '前瞻 PE (FY2)',
  pb_now: '现值 PB',
  ps_now: '现值 PS',
  ev_sales_ttm: 'EV/TTM 营收',
  ev_ntm_sales: 'EV/NTM 营收',
  ev_ebitda_ttm: 'EV/EBITDA',
  gross_margin_ttm_pct: 'TTM 毛利率 (%)',
  gross_margin_5y_pct: '毛利率 5Y 分位 (%)',
  revenue_yoy_pct: '营收同比 (%)',
  fcf_margin_pct: 'FCF 利润率 (%)',
  fcf_yield_pct: 'FCF 收益率 (%)',
  rule_of_40: 'Rule of 40',
  eps_rev_90d_direction: '90日 EPS 修正方向',
  sbc_to_mcap_pct: 'SBC/市值 (%)',
  cash_runway_months: '现金跑道 (月)',
  cfo_to_net_income: 'CFO/净利润',
  ttm_cfo_to_net_income: 'TTM CFO/净利润',
}

const EVIDENCE_KIND_LABELS: Record<string, string> = {
  filing: '监管申报',
  transcript: '业绩会纪要',
  earnings: '财报发布',
  presentation: '投资者路演',
  research: '研报资料',
  news: '公告新闻',
  data: '官方数据',
}

function formatMetricLabel(metricKey: string): string {
  const mapped = TRIGGER_METRIC_LABELS[metricKey]
  if (mapped) return mapped
  return metricKey
    .split('_')
    .filter(Boolean)
    .map((part) => (part.length <= 3 ? part.toUpperCase() : part[0]!.toUpperCase() + part.slice(1)))
    .join(' ')
}

const fmtObs = (v: number | string | null): string =>
  v == null ? '数据缺失' : typeof v === 'number' ? (Number.isFinite(v) ? v.toFixed(2) : '数据缺失') : v

/** Read-only Agent Dossier tab: core thesis + fired-first triggers upfront, raw internal IDs isolated in audit metadata. */
export function ValuationDossierTab({
  symbol,
  view,
  isLoading = false,
  error = null,
}: {
  symbol: string
  view: DossierViewResponse | null
  isLoading?: boolean
  error?: unknown
}) {
  const prevVersion = view && view.dossier.version > 1 ? view.dossier.version - 1 : null
  const versionsQuery = useQuery({ ...dossierVersionsQuery(symbol), enabled: view != null })
  const prevVersionQuery = useQuery({ ...dossierVersionQuery(symbol, prevVersion ?? 1), enabled: view != null && prevVersion != null })

  if (isLoading) return <section aria-label="研究档案" className="tb-glass rounded-xl p-5 text-table text-muted">正在读取 {symbol} 研究档案…</section>
  if (error) return <section aria-label="研究档案" role="alert" className="rounded-lg border border-rose-500/30 bg-rose-500/12 p-4 text-table text-neg">{error instanceof Error ? error.message : `读取 ${symbol} 研究档案失败`}</section>
  if (!view) {
    return (
      <section aria-label="研究档案" className="rounded-xl border border-dashed border-border bg-surface/80 px-4 py-4 text-table text-secondary">
        {symbol} 尚无已发布研究档案 — 上方 5Y 历史估值分位带、客观排雷与历史倍数曲线已自动覆盖全部事实数据。
      </section>
    )
  }

  const { dossier, live } = view
  const triggerSpecById = new Map(dossier.triggers.map((t) => [t.id, t]))
  const evidenceById = new Map(dossier.evidence.map((ev, idx) => [ev.id, { ev, index: idx + 1 }]))
  const groundingHash = dossier.tb_data_hash?.trim() || null
  const primaryPillars = dossier.thesis.pillars.slice(0, 3)
  const extraPillars = dossier.thesis.pillars.slice(3)
  const orderedTriggers = [...live.triggers].sort((a, b) => TRIGGER_RANK[a.state] - TRIGGER_RANK[b.state])
  const versionDiff = prevVersion != null && prevVersionQuery.data ? diffDossierVersions(prevVersionQuery.data, view) : null
  const chronological = versionsQuery.data ? [...versionsQuery.data.versions].sort((a, b) => a.version - b.version) : []

  const diffChips: { key: string; text: string; tone: StatusBadgeTone }[] = versionDiff
    ? [
        ...(versionDiff.summaryChanged ? [{ key: 'sum', text: '论点摘要已更新', tone: 'info' as const }] : []),
        ...versionDiff.pillarsAdded.map((p) => ({ key: `pa-${p}`, text: `+ 论点 ${p}`, tone: 'pos' as const })),
        ...versionDiff.pillarsChanged.map((p) => ({ key: `pc-${p}`, text: `~ 论点 ${p}`, tone: 'info' as const })),
        ...versionDiff.pillarsRemoved.map((p) => ({ key: `pr-${p}`, text: `− 论点 ${p}`, tone: 'neg' as const })),
        ...versionDiff.triggersAdded.map((t) => ({ key: `ta-${t}`, text: `+ 触发器 ${t}`, tone: 'pos' as const })),
        ...versionDiff.triggersChanged.map((t) => ({ key: `tc-${t}`, text: `~ 触发器 ${t}`, tone: 'warn' as const })),
        ...versionDiff.triggersRemoved.map((t) => ({ key: `tr-${t}`, text: `− 触发器 ${t}`, tone: 'neg' as const })),
      ]
    : []

  const resolveEvidenceLabel = (eid: string): { label: string; title: string } => {
    const found = evidenceById.get(eid)
    if (!found) return { label: '关联证据', title: eid }
    const pub = found.ev.publisher?.trim()
    return {
      label: pub ? `${pub} · 证据 #${found.index}` : `证据 #${found.index}`,
      title: `${found.ev.title} (${found.ev.as_of})`,
    }
  }

  return (
    <section aria-label="研究档案" className="flex flex-col gap-3">
      {live.warnings.length > 0 && (
        <div role="alert" className="rounded-md border border-amber-500/30 bg-amber-500/12 px-3.5 py-2.5 text-xs text-warn">
          <div className="font-semibold">实时评估提示</div>
          <ul className="mt-1 list-disc space-y-0.5 pl-4">{live.warnings.map((w) => <li key={w}>{w}</li>)}</ul>
        </div>
      )}

      <div className="grid grid-cols-1 gap-3 lg:grid-cols-[minmax(0,1.15fr)_minmax(0,1fr)]">
        <div className="tb-glass flex flex-col gap-3 rounded-xl p-4">
          <div className="border-b border-border pb-2.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-2">
                <h3 className="text-body font-semibold text-primary">{dossier.title}</h3>
                {groundingHash && (
                  <StatusBadge tone="pos" title={`tb_data_hash: ${groundingHash}`}>
                    <ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>事实锚定</span>
                  </StatusBadge>
                )}
              </div>
              <span className="text-xs text-muted tabular-nums">v{dossier.version} · 来源 {dossier.source_label}</span>
            </div>
            <p className="mt-1.5 text-table leading-relaxed text-secondary">{dossier.thesis.summary}</p>
          </div>
          <div className="flex flex-col gap-2">
            <div className="text-xs font-medium text-muted">核心论点（{primaryPillars.length}/{dossier.thesis.pillars.length}）</div>
            {primaryPillars.map((p, idx) => (
              <div key={p.id} data-pillar-id={p.id} className="rounded-md border border-border bg-canvas/80 p-3">
                <div className="flex flex-wrap items-center justify-between gap-1.5">
                  <span className="text-table font-semibold text-primary">
                    论点 {idx + 1} · {p.title}
                  </span>
                  {p.evidence && p.evidence.length > 0 && (
                    <span className="flex flex-wrap gap-1">
                      {p.evidence.map((eid) => {
                        const resolved = resolveEvidenceLabel(eid)
                        return (
                          <StatusBadge key={eid} tone="neutral" title={resolved.title}>
                            {resolved.label}
                          </StatusBadge>
                        )
                      })}
                    </span>
                  )}
                </div>
                <p className="mt-1 text-table leading-relaxed text-secondary">{p.detail}</p>
              </div>
            ))}
            {extraPillars.length > 0 && (
              <Disclosure ariaLabel="其余论点支柱" label={`其余 ${extraPillars.length} 条论点支柱`} summary={extraPillars.map((p) => p.title).join(' · ')}>
                <div className="flex flex-col gap-2 p-3">
                  {extraPillars.map((p, idx) => (
                    <div key={p.id} data-pillar-id={p.id} className="rounded border border-border bg-canvas p-2.5">
                      <div className="text-table font-semibold text-primary">
                        论点 {primaryPillars.length + idx + 1} · {p.title}
                      </div>
                      <p className="mt-1 text-table text-secondary">{p.detail}</p>
                    </div>
                  ))}
                </div>
              </Disclosure>
            )}
          </div>
          <div className="rounded-md border border-sky-500/30 bg-sky-500/10 p-3">
            <div className="text-xs font-semibold text-info">差异认知（核心预期差）</div>
            <p className="mt-1 text-table leading-relaxed text-primary">{dossier.thesis.variant_perception}</p>
            {live.consensus_gap && (
              <div className="mt-2 flex flex-wrap items-center gap-2 text-xs text-info tabular-nums">
                <span>
                  {live.consensus_gap.driver_label}：作者 <strong className="font-mono text-primary">{live.consensus_gap.author.toFixed(2)}</strong> vs 一致 <strong className="font-mono text-primary">{live.consensus_gap.consensus.toFixed(2)}</strong>（{fmtSignedPct(live.consensus_gap.gap_pct, 1)}）
                </span>
                <StatusBadge tone="info">{live.consensus_gap.source}</StatusBadge>
              </div>
            )}
          </div>
        </div>

        <div className="tb-glass flex flex-col gap-2.5 rounded-xl p-4">
          <div className="flex items-center justify-between border-b border-border pb-2.5">
            <h3 className="text-body font-semibold text-primary">重定价 / 失效触发器 ({orderedTriggers.length})</h3>
            <span className="font-mono text-xs text-muted tabular-nums">截至 {live.as_of ?? '—'}</span>
          </div>
          {orderedTriggers.map((tr) => {
            const eff = EFFECT_META[tr.effect]
            const st = STATE_META[tr.state]
            const spec = triggerSpecById.get(tr.id)
            return (
              <div
                key={tr.id}
                data-trigger-id={tr.id}
                data-trigger-state={tr.state}
                className={cn(
                  'rounded-md border p-3',
                  tr.state === 'fired' && tr.effect === 'invalidate' ? 'border-rose-500/40 bg-rose-500/14' : tr.state === 'fired' ? 'border-rose-500/30 bg-rose-500/8' : tr.state === 'review_due' ? 'border-amber-500/30 bg-amber-500/8' : 'border-border bg-canvas/80',
                )}
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <StatusBadge tone={st.tone}><span aria-hidden="true">{st.icon}</span><span>{st.label}</span></StatusBadge>
                    <StatusBadge tone={eff.tone}>{eff.label}</StatusBadge>
                  </div>
                  <span className="font-mono text-xs text-secondary tabular-nums">
                    {tr.kind === 'metric' ? `现值 ${fmtObs(tr.observed)}${tr.observed_as_of ? ` @${tr.observed_as_of}` : ''}` : spec?.check.kind === 'manual' ? `复核日 ${spec.check.check_by}` : '人工复核'}
                  </span>
                </div>
                <div className="mt-1.5 text-table font-medium text-primary">{tr.label}</div>
                {spec?.check.kind === 'metric' && (
                  <div className="mt-0.5 text-xs text-muted tabular-nums" title={`内部指标键：${spec.check.metric}`}>
                    监测条件：{formatMetricLabel(spec.check.metric)} {OP_LABEL[spec.check.op] ?? spec.check.op}{' '}
                    <span className="font-mono text-secondary">{String(spec.check.value)}</span>
                  </div>
                )}
                <div className="mt-0.5 text-xs text-secondary">复核动作：{tr.review_note}</div>
              </div>
            )
          })}
        </div>
      </div>

      <Disclosure ariaLabel="前瞻跑道与证据索引" label={`前瞻跑道、情景假设与证据索引 (${dossier.evidence.length} 条证据)`} summary={`${METHOD_LABELS[dossier.valuation.method]} · 目标期 ${dossier.valuation.target_horizon} · 跑道 ${dossier.runway.horizon_months} 个月`}>
        <div className="flex flex-col gap-3 p-3.5">
          {dossier.runway.drivers && dossier.runway.drivers.length > 0 && (
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-4 tabular-nums">
              {dossier.runway.drivers.map((drv, idx) => (
                <div key={`${drv.metric}-${idx}`} className="rounded-md border border-border bg-canvas p-2.5">
                  <div className="flex justify-between text-xs text-muted"><span>{drv.label}</span><span>{drv.by}</span></div>
                  <div className="mt-1 font-mono text-body font-semibold text-primary">{drv.current}{drv.unit} → {drv.target}{drv.unit}</div>
                </div>
              ))}
            </div>
          )}
          {dossier.runway.catalysts && dossier.runway.catalysts.length > 0 && (
            <div className="flex flex-col gap-1.5">
              {dossier.runway.catalysts.map((cat, idx) => (
                <div key={`${cat.window_start}-${idx}`} className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-border bg-canvas px-3 py-2 text-xs">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-mono text-muted tabular-nums">{cat.window_start} .. {cat.window_end}</span>
                    <span className="font-medium text-primary">{cat.label}</span>
                    <StatusBadge tone={SKEW_META[cat.skew].tone}>{SKEW_META[cat.skew].label}</StatusBadge>
                  </div>
                  {cat.links && cat.links.length > 0 && <span className="text-muted">关联：{cat.links.join(' / ')}</span>}
                </div>
              ))}
            </div>
          )}
          <div className="grid grid-cols-1 gap-2 md:grid-cols-3">
            {(['bear', 'base', 'bull'] as const).map((k) => {
              const spec = dossier.valuation.scenarios[k]
              return (
                <div key={k} className="rounded-md border border-border bg-canvas p-3">
                  <div className="flex justify-between text-table tabular-nums">
                    <span className="font-semibold text-primary">{k === 'bear' ? '悲观 Bear' : k === 'base' ? '基准 Base' : '乐观 Bull'} ({Math.round(spec.probability * 100)}%)</span>
                    <span className="font-mono font-semibold text-primary">{price(live.targets[k].target_price)}</span>
                  </div>
                  <div className="mt-1 font-mono text-xs text-muted tabular-nums">假设 {spec.multiple}{dossier.valuation.method === 'faded_dcf' ? '%' : 'x'} · {spec.driver_label}: {spec.driver_value}</div>
                  <p className="mt-1 text-xs text-secondary">{spec.narrative}</p>
                </div>
              )
            })}
          </div>
          {dossier.evidence.length > 0 && (
            <ul className="flex flex-col gap-1.5">
              {dossier.evidence.map((ev, idx) => (
                <li key={ev.id} className="flex flex-wrap items-center gap-2 text-xs text-secondary">
                  <StatusBadge tone="neutral">证据 #{idx + 1}</StatusBadge>
                  {isSafeHttpsUrl(ev.url) ? (
                    <a href={ev.url} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1 font-medium text-info hover:underline">
                      <span>{ev.title}</span><ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
                    </a>
                  ) : <span className="font-medium text-primary">{ev.title}</span>}
                  <span className="text-muted">({ev.publisher} · {EVIDENCE_KIND_LABELS[ev.kind] ?? ev.kind} · {ev.as_of})</span>
                </li>
              ))}
            </ul>
          )}
          {dossier.limitations.length > 0 && (
            <ul className="list-disc space-y-0.5 border-t border-border pt-2 pl-4 text-xs text-muted">{dossier.limitations.map((l) => <li key={l}>{l}</li>)}</ul>
          )}
        </div>
      </Disclosure>

      {(prevVersion != null || chronological.length > 0) && (
        <Disclosure
          ariaLabel="版本演进与差异"
          label={`版本演进与差异 (${chronological.length > 1 ? `v${chronological[0]?.version} → v${chronological[chronological.length - 1]?.version}` : `v${dossier.version}`})`}
          summary={`共 ${Math.max(1, chronological.length)} 版 · SHA ${dossier.content_sha256.slice(0, 8)}`}
        >
          <div className="flex flex-col gap-3 p-3.5">
            {prevVersion != null && (
              <section aria-label="版本差异" className="flex flex-col gap-2">
                <div className="flex flex-wrap items-center justify-between gap-2 text-table">
                  <h4 className="font-semibold text-primary">与上一版本差异（v{prevVersion} → v{dossier.version}）</h4>
                  {versionDiff && (
                    <span className="text-xs text-muted tabular-nums">
                      研究日 {versionDiff.prevAsOf} → {versionDiff.currAsOf}{versionDiff.methodChanged ? ` · 方法 ${METHOD_LABELS[versionDiff.prevMethod]} → ${METHOD_LABELS[versionDiff.currMethod]}` : ''}
                    </span>
                  )}
                </div>
                {prevVersionQuery.isPending ? (
                  <p className="text-xs text-muted">正在对比 v{prevVersion} 与 v{dossier.version} 差异…</p>
                ) : !versionDiff ? (
                  <p className="text-xs text-muted">未读取到 v{prevVersion} 历史快照。</p>
                ) : !versionDiff.hasAnyChange ? (
                  <p className="text-xs text-muted">核心估值假设、论点与触发器相对 v{prevVersion} 无实质变动。</p>
                ) : (
                  <>
                    <div className="grid grid-cols-1 gap-2 sm:grid-cols-3 tabular-nums">
                      {versionDiff.targets.map((t) => (
                        <div key={t.caseKey} className={cn('rounded-md border px-3 py-2', t.changed ? 'border-sky-500/30 bg-sky-500/10' : 'border-border bg-canvas')}>
                          <div className="flex justify-between text-xs text-muted">
                            <span className="font-medium text-primary">{t.label} 目标</span>
                            <span className="font-mono">{t.prevMult}{t.prevUnit} → {t.currMult}{t.currUnit}</span>
                          </div>
                          <div className="mt-1 flex items-baseline justify-between gap-2 font-mono text-table">
                            <span className="font-semibold text-primary">{price(t.prevPrice)} → {price(t.currPrice)}</span>
                            {t.priceDeltaPct != null && <span className={cn('text-xs font-medium', changeColor(t.priceDeltaPct))}>{fmtSignedPct(t.priceDeltaPct, 1)}</span>}
                          </div>
                        </div>
                      ))}
                    </div>
                    {diffChips.length > 0 && <div className="flex flex-wrap gap-1.5">{diffChips.map((c) => <StatusBadge key={c.key} tone={c.tone}>{c.text}</StatusBadge>)}</div>}
                  </>
                )}
              </section>
            )}
            {chronological.length > 0 && (
              <ol aria-label="版本演进时间轴" className="flex flex-col gap-2 tabular-nums">
                {chronological.map((ver) => {
                  const unit = ver.method === 'faded_dcf' ? '%' : 'x'
                  const d = ver.method === 'pb' || ver.method === 'ev_sales' ? 2 : 1
                  return (
                    <li key={ver.version} className={cn('rounded-md border px-3 py-2 text-xs', ver.version === dossier.version ? 'border-sky-500/30 bg-sky-500/10' : 'border-border bg-canvas')}>
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-mono font-semibold text-primary">v{ver.version}</span>
                          <StatusBadge tone={ver.status === 'active' ? 'pos' : 'neutral'}>{ver.status === 'active' ? '生效' : ver.status === 'superseded' ? '已替代' : '已归档'}</StatusBadge>
                          <span className="font-medium text-primary">{ver.title}</span>
                        </div>
                        <span className="text-muted">研究日 {ver.research_as_of} · 发布 {ver.published_at.slice(0, 10)}{ver.price_at_publish != null ? ` · 发布价 ${price(ver.price_at_publish)}` : ''}</span>
                      </div>
                      <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-secondary">
                        <span>方法 {METHOD_LABELS[ver.method]}</span>
                        {ver.bear_multiple != null && ver.base_multiple != null && ver.bull_multiple != null && (
                          <span className="font-mono">假设 {ver.bear_multiple.toFixed(d)} / <strong className="text-primary">{ver.base_multiple.toFixed(d)}</strong> / {ver.bull_multiple.toFixed(d)}{unit}</span>
                        )}
                        {ver.base_declared_target != null && <span>Base 声明目标 {price(ver.base_declared_target)}</span>}
                        <span>{ver.pillar_count ?? 0} 论点 · {ver.trigger_count ?? 0} 触发器</span>
                      </div>
                    </li>
                  )
                })}
              </ol>
            )}
          </div>
        </Disclosure>
      )}

      <Disclosure
        ariaLabel="档案指纹与审计元数据"
        label="档案指纹与内部标识（审计元数据）"
        summary={groundingHash ? `tb_data_hash #${groundingHash.slice(0, 8)} · SHA ${dossier.content_sha256.slice(0, 8)}` : `SHA ${dossier.content_sha256.slice(0, 8)}`}
      >
        <div className="flex flex-col gap-2 p-3.5 font-mono text-xs text-muted tabular-nums">
          <div>content_sha256: <span className="text-secondary">{dossier.content_sha256}</span></div>
          {groundingHash && <div>tb_data_hash: <span className="text-pos">{groundingHash}</span></div>}
          <div>
            pillars: <span className="text-secondary">{dossier.thesis.pillars.map((p) => p.id).join(', ') || '—'}</span>
          </div>
          <div>
            triggers:{' '}
            <span className="text-secondary">
              {dossier.triggers.map((t) => (t.check.kind === 'metric' ? `${t.id}(${t.check.metric})` : t.id)).join(', ') || '—'}
            </span>
          </div>
          <div>
            evidence: <span className="text-secondary">{dossier.evidence.map((e) => e.id).join(', ') || '—'}</span>
          </div>
        </div>
      </Disclosure>
    </section>
  )
}
