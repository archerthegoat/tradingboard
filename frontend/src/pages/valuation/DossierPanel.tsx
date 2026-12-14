import { useQuery } from '@tanstack/react-query'
import { ExternalLink, FileSpreadsheet } from 'lucide-react'
import {
  type DossierViewResponse,
  type LiveTriggerEvalModel,
  dossierVersionQuery,
  dossierVersionsQuery,
} from '@/api/queries'
import { Disclosure } from '@/components/Primitives'
import { changeColor, price } from '@/lib/format'
import { cn } from '@/lib/utils'
import {
  type DrawerTab,
  METHOD_LABELS,
  diffDossierVersions,
  fmtSignedPct,
  isSafeHttpsUrl,
} from './helpers'

const EFFECT_META: Record<LiveTriggerEvalModel['effect'], { label: string; cls: string }> = {
  invalidate: { label: '失效', cls: 'border-rose-500/28 bg-rose-500/14 text-rose-300' },
  rerate_down: { label: '下修', cls: 'border-amber-500/28 bg-amber-500/14 text-amber-300' },
  rerate_up: { label: '上修', cls: 'border-emerald-500/25 bg-emerald-500/12 text-emerald-300' },
}

const STATE_META: Record<LiveTriggerEvalModel['state'], { icon: string; label: string; cls: string }> = {
  fired: { icon: '●', label: '已触发', cls: 'border border-rose-500/40 bg-rose-500/25 text-rose-200 font-medium' },
  armed: { icon: '○', label: '待命', cls: 'border border-border-strong bg-surface text-slate-300' },
  unknown: { icon: '◌', label: '未知（数据缺失）', cls: 'border border-dashed border-border-strong bg-inset text-muted-foreground' },
  review_due: { icon: '◷', label: '待复核', cls: 'border border-amber-500/28 bg-amber-500/14 text-amber-300 font-medium' },
  manual: { icon: '◇', label: '人工', cls: 'border border-border bg-inset text-slate-300' },
}

const TRIGGER_STATE_RANK: Record<LiveTriggerEvalModel['state'], number> = {
  fired: 0,
  review_due: 1,
  armed: 2,
  manual: 3,
  unknown: 4,
}

const SKEW_META: Record<'up' | 'down' | 'binary', { label: string; cls: string }> = {
  up: { label: '偏上行', cls: 'border-emerald-500/25 bg-emerald-500/12 text-emerald-300' },
  down: { label: '偏下行', cls: 'border-rose-500/28 bg-rose-500/14 text-rose-300' },
  binary: { label: '双向事件', cls: 'border-amber-500/28 bg-amber-500/14 text-amber-300' },
}

const OP_LABEL: Record<string, string> = { gt: '>', ge: '≥', lt: '<', le: '≤', eq: '=', ne: '≠' }
const formatObserved = (val: number | string | null): string =>
  val == null ? '数据缺失' : typeof val === 'number' ? (Number.isFinite(val) ? val.toFixed(2) : '数据缺失') : val

export function DossierPanel({
  symbol,
  view,
  isLoading = false,
  error = null,
  onOpenDrawer,
}: {
  symbol: string
  view: DossierViewResponse | null
  isLoading?: boolean
  error?: unknown
  onOpenDrawer: (tab: DrawerTab) => void
}) {
  const prevVersion = view && view.dossier.version > 1 ? view.dossier.version - 1 : null
  const versionsQuery = useQuery({ ...dossierVersionsQuery(symbol), enabled: view != null })
  const prevVersionQuery = useQuery({
    ...dossierVersionQuery(symbol, prevVersion ?? 1),
    enabled: view != null && prevVersion != null,
  })

  if (isLoading) {
    return (
      <section aria-label="研究档案" className="rounded-lg border border-border bg-surface p-5 text-xs text-muted-foreground">
        正在读取 {symbol} 研究档案…
      </section>
    )
  }
  if (error) {
    return (
      <section
        aria-label="研究档案"
        role="alert"
        className="rounded-lg border border-rose-500/28 bg-rose-500/14 p-4 text-xs text-rose-300"
      >
        {error instanceof Error ? error.message : `读取 ${symbol} 研究档案失败`}
      </section>
    )
  }
  if (!view) {
    return (
      <section
        aria-label="研究档案"
        className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-dashed border-border-strong bg-inset px-4 py-3 text-xs"
      >
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="text-xs font-semibold text-foreground">{symbol} 尚无已发布研究档案</h3>
            <span className="rounded border border-border bg-surface px-1.5 py-0 text-[10px] text-muted-foreground">
              可选 · 仅建议为少数高确信标的建档
            </span>
          </div>
          <p className="mt-1 max-w-2xl leading-relaxed text-[11px] text-muted-foreground">
            上方「零人工客观体检」与 5Y 历史带已自动覆盖事实数据；如需挂出深度论点与触发器，可在外部研究工作区校验后经{' '}
            <code className="rounded border border-border bg-surface px-1 py-0.5 font-mono text-slate-300">
              PUT /api/valuation/dossiers/{symbol}
            </code>{' '}
            发布。
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => onOpenDrawer('facts')}
            className="inline-flex items-center gap-1.5 rounded-md bg-sky-500 px-2.5 py-1 text-xs font-medium text-canvas transition-colors hover:bg-sky-400"
          >
            <FileSpreadsheet className="h-3.5 w-3.5" aria-hidden="true" />
            <span>查看财务详情与同业对标</span>
          </button>
        </div>
      </section>
    )
  }

  const { dossier, live } = view
  const triggerSpecById = new Map(dossier.triggers.map((t) => [t.id, t]))
  const primaryPillars = dossier.thesis.pillars.slice(0, 3)
  const extraPillars = dossier.thesis.pillars.slice(3)
  const orderedTriggers = [...live.triggers].sort((a, b) => TRIGGER_STATE_RANK[a.state] - TRIGGER_STATE_RANK[b.state])
  const versionDiff = prevVersion != null && prevVersionQuery.data ? diffDossierVersions(prevVersionQuery.data, view) : null

  const diffChips: { key: string; text: string; cls: string }[] = versionDiff
    ? [
        ...(versionDiff.summaryChanged
          ? [{ key: 'sum', text: '论点摘要已更新', cls: 'border-sky-500/28 bg-sky-500/14 text-sky-300' }]
          : []),
        ...versionDiff.pillarsAdded.map((p) => ({
          key: `pa-${p}`,
          text: `+ 论点 ${p}`,
          cls: 'border-emerald-500/25 bg-emerald-500/12 text-emerald-300',
        })),
        ...versionDiff.pillarsChanged.map((p) => ({
          key: `pc-${p}`,
          text: `~ 论点 ${p}`,
          cls: 'border-sky-500/28 bg-sky-500/14 text-sky-300',
        })),
        ...versionDiff.pillarsRemoved.map((p) => ({
          key: `pr-${p}`,
          text: `− 论点 ${p}`,
          cls: 'border-rose-500/28 bg-rose-500/14 text-rose-300',
        })),
        ...versionDiff.triggersAdded.map((t) => ({
          key: `ta-${t}`,
          text: `+ 触发器 ${t}`,
          cls: 'border-emerald-500/25 bg-emerald-500/12 text-emerald-300',
        })),
        ...versionDiff.triggersChanged.map((t) => ({
          key: `tc-${t}`,
          text: `~ 触发器 ${t}`,
          cls: 'border-amber-500/28 bg-amber-500/14 text-amber-300',
        })),
        ...versionDiff.triggersRemoved.map((t) => ({
          key: `tr-${t}`,
          text: `− 触发器 ${t}`,
          cls: 'border-rose-500/28 bg-rose-500/14 text-rose-300',
        })),
      ]
    : []

  return (
    <section aria-label="研究档案" className="flex flex-col gap-3 text-xs">
      {live.warnings.length > 0 && (
        <div role="alert" className="rounded-md border border-amber-500/28 bg-amber-500/14 px-3 py-2 text-amber-300">
          <div className="font-medium">实时评估提示</div>
          <ul className="mt-0.5 list-disc pl-4">
            {live.warnings.map((w) => (
              <li key={w}>{w}</li>
            ))}
          </ul>
        </div>
      )}

      {/* Primary Row: 3-Bullet Core Thesis + Fired-First Triggers Ledger */}
      <div className="grid grid-cols-1 gap-3 lg:grid-cols-[minmax(0,1.15fr)_minmax(0,1fr)]">
        <div className="flex flex-col gap-2.5 rounded-lg border border-border bg-surface p-3.5">
          <div className="border-b border-border pb-2">
            <h3 className="text-sm font-semibold text-foreground">{dossier.title}</h3>
            <p className="mt-1 leading-relaxed text-slate-200">{dossier.thesis.summary}</p>
          </div>
          <div className="flex flex-col gap-2">
            <div className="text-[11px] font-medium text-muted-foreground">
              核心论点（{primaryPillars.length}/{dossier.thesis.pillars.length}）
            </div>
            {primaryPillars.map((p) => (
              <div key={p.id} className="rounded-md border border-border bg-inset p-2.5">
                <div className="flex flex-wrap items-center justify-between gap-1">
                  <span className="font-semibold text-foreground">
                    {p.id} · {p.title}
                  </span>
                  {p.evidence && p.evidence.length > 0 && (
                    <span className="flex flex-wrap gap-1">
                      {p.evidence.map((eid) => (
                        <span
                          key={eid}
                          className="rounded border border-border-strong bg-surface px-1 py-0 font-mono text-[10px] text-muted-foreground"
                        >
                          {eid}
                        </span>
                      ))}
                    </span>
                  )}
                </div>
                <p className="mt-1 leading-relaxed text-slate-300">{p.detail}</p>
              </div>
            ))}
            {extraPillars.length > 0 && (
              <Disclosure
                ariaLabel="其余论点支柱"
                label={`其余 ${extraPillars.length} 条论点支柱`}
                summary={extraPillars.map((p) => p.title).join(' · ')}
              >
                <div className="flex flex-col gap-2 p-2.5">
                  {extraPillars.map((p) => (
                    <div key={p.id} className="rounded border border-border bg-inset p-2">
                      <div className="font-semibold text-foreground">
                        {p.id} · {p.title}
                      </div>
                      <p className="mt-0.5 leading-relaxed text-slate-300">{p.detail}</p>
                    </div>
                  ))}
                </div>
              </Disclosure>
            )}
          </div>
          <div className="rounded-md border border-sky-500/28 bg-sky-500/10 p-2.5">
            <div className="text-[11px] font-medium text-sky-300">差异认知（Variant Perception）</div>
            <p className="mt-1 leading-relaxed text-slate-200">{dossier.thesis.variant_perception}</p>
            {live.consensus_gap && (
              <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-[11px] text-sky-300 tabular-nums">
                <span>
                  {live.consensus_gap.driver_label}：作者{' '}
                  <strong className="font-mono text-foreground">{live.consensus_gap.author.toFixed(2)}</strong> vs 一致{' '}
                  <strong className="font-mono text-foreground">{live.consensus_gap.consensus.toFixed(2)}</strong>（
                  {fmtSignedPct(live.consensus_gap.gap_pct, 1)}）
                </span>
                <span className="rounded border border-sky-500/28 bg-surface px-1 py-0 text-[10px]">
                  {live.consensus_gap.source}
                </span>
              </div>
            )}
          </div>
        </div>

        <div className="flex flex-col gap-2 rounded-lg border border-border bg-surface p-3.5">
          <div className="flex items-center justify-between border-b border-border pb-2">
            <h3 className="text-sm font-semibold text-foreground">重定价 / 失效触发器 ({orderedTriggers.length})</h3>
            <span className="font-mono text-[11px] text-muted-foreground tabular-nums">实时截至 {live.as_of ?? '—'}</span>
          </div>
          <div className="flex flex-col gap-2">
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
                    'rounded-md border p-2.5',
                    tr.state === 'fired' && tr.effect === 'invalidate'
                      ? 'border-rose-500/40 bg-rose-500/14'
                      : tr.state === 'fired'
                        ? 'border-rose-500/28 bg-rose-500/8'
                        : tr.state === 'review_due'
                          ? 'border-amber-500/28 bg-amber-500/8'
                          : 'border-border bg-inset',
                  )}
                >
                  <div className="flex flex-wrap items-center justify-between gap-1.5">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className={cn('inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[10px]', st.cls)}>
                        <span aria-hidden="true">{st.icon}</span>
                        <span>{st.label}</span>
                      </span>
                      <span className={cn('rounded border px-1.5 py-0.5 text-[10px] font-medium', eff.cls)}>
                        {eff.label}
                      </span>
                      <span className="font-mono text-[10px] text-muted-foreground">{tr.id}</span>
                    </div>
                    <span className="font-mono text-[11px] text-muted-foreground tabular-nums">
                      {tr.kind === 'metric'
                        ? `现值 ${formatObserved(tr.observed)}${tr.observed_as_of ? ` @${tr.observed_as_of}` : ''}`
                        : spec?.check.kind === 'manual'
                          ? `复核日 ${spec.check.check_by}`
                          : '人工复核'}
                    </span>
                  </div>
                  <div className="mt-1 font-medium text-foreground">{tr.label}</div>
                  {spec?.check.kind === 'metric' && (
                    <div className="mt-0.5 font-mono text-[10px] text-muted-foreground">
                      规则：{spec.check.metric} {OP_LABEL[spec.check.op] ?? spec.check.op} {String(spec.check.value)}
                    </div>
                  )}
                  <div className="mt-0.5 text-[11px] text-slate-300">复核动作：{tr.review_note}</div>
                </div>
              )
            })}
          </div>
        </div>
      </div>

      {/* Version Diff vs v{version - 1} */}
      {prevVersion != null && (
        <section aria-label="版本差异" className="flex flex-col gap-2 rounded-lg border border-border bg-surface p-3.5">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border pb-2">
            <h3 className="text-sm font-semibold text-foreground">
              与上一版本差异（v{prevVersion} → v{dossier.version}）
            </h3>
            {versionDiff && (
              <span className="text-[11px] text-muted-foreground tabular-nums">
                研究日 {versionDiff.prevAsOf} → {versionDiff.currAsOf}
                {versionDiff.methodChanged
                  ? ` · 方法 ${METHOD_LABELS[versionDiff.prevMethod]} → ${METHOD_LABELS[versionDiff.currMethod]}`
                  : ''}
              </span>
            )}
          </div>
          {prevVersionQuery.isPending ? (
            <p className="text-[11px] text-muted-foreground">正在对比 v{prevVersion} 与 v{dossier.version} 差异…</p>
          ) : !versionDiff ? (
            <p className="text-[11px] text-muted-foreground">未读取到 v{prevVersion} 历史快照，暂不展示差异。</p>
          ) : !versionDiff.hasAnyChange ? (
            <p className="text-[11px] text-muted-foreground">核心估值假设、论点与触发器相对 v{prevVersion} 无实质变动。</p>
          ) : (
            <div className="flex flex-col gap-2">
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-3 tabular-nums">
                {versionDiff.targets.map((t) => (
                  <div
                    key={t.caseKey}
                    className={cn(
                      'rounded-md border px-2.5 py-2',
                      t.changed ? 'border-sky-500/28 bg-sky-500/10' : 'border-border bg-inset',
                    )}
                  >
                    <div className="flex items-center justify-between text-[11px] text-muted-foreground">
                      <span className="font-medium text-foreground">{t.label} 目标</span>
                      <span className="font-mono">
                        {t.prevMult}
                        {t.prevUnit} → {t.currMult}
                        {t.currUnit}
                      </span>
                    </div>
                    <div className="mt-0.5 flex items-baseline justify-between gap-2 font-mono text-xs">
                      <span className="font-semibold text-foreground">
                        {price(t.prevPrice)} → {price(t.currPrice)}
                      </span>
                      {t.priceDeltaPct != null && (
                        <span className={cn('text-[11px] font-medium', changeColor(t.priceDeltaPct))}>
                          {fmtSignedPct(t.priceDeltaPct, 1)}
                        </span>
                      )}
                    </div>
                  </div>
                ))}
              </div>
              {diffChips.length > 0 && (
                <div className="flex flex-wrap gap-1.5 text-[11px]">
                  {diffChips.map((c) => (
                    <span key={c.key} className={cn('rounded border px-1.5 py-0.5', c.cls)}>
                      {c.text}
                    </span>
                  ))}
                </div>
              )}
            </div>
          )}
        </section>
      )}

      {/* Collapsible Secondary Details */}
      <Disclosure
        ariaLabel="前瞻跑道与证据索引"
        label={`前瞻跑道、情景假设与证据索引 (${dossier.evidence.length} 条证据)`}
        summary={`${METHOD_LABELS[dossier.valuation.method]} · 目标期 ${dossier.valuation.target_horizon} · 跑道 ${dossier.runway.horizon_months} 个月`}
      >
        <div className="flex flex-col gap-3 p-3">
          {dossier.runway.drivers && dossier.runway.drivers.length > 0 && (
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-4 tabular-nums">
              {dossier.runway.drivers.map((drv, idx) => (
                <div key={`${drv.metric}-${idx}`} className="rounded-md border border-border bg-inset p-2.5">
                  <div className="flex items-center justify-between text-[11px] text-muted-foreground">
                    <span>{drv.label}</span>
                    <span>{drv.by}</span>
                  </div>
                  <div className="mt-1 font-mono text-sm font-semibold text-foreground">
                    {drv.current}
                    {drv.unit} → {drv.target}
                    {drv.unit}
                  </div>
                </div>
              ))}
            </div>
          )}
          {dossier.runway.catalysts && dossier.runway.catalysts.length > 0 && (
            <div className="flex flex-col gap-1.5">
              {dossier.runway.catalysts.map((cat, idx) => (
                <div
                  key={`${cat.window_start}-${idx}`}
                  className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-border bg-inset px-2.5 py-1.5"
                >
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-mono text-[11px] text-muted-foreground tabular-nums">
                      {cat.window_start} .. {cat.window_end}
                    </span>
                    <span className="font-medium text-foreground">{cat.label}</span>
                    <span className={cn('rounded border px-1.5 py-0 text-[10px]', SKEW_META[cat.skew].cls)}>
                      {SKEW_META[cat.skew].label}
                    </span>
                  </div>
                  {cat.links && cat.links.length > 0 && (
                    <span className="text-[10px] text-muted-foreground">关联：{cat.links.join(' / ')}</span>
                  )}
                </div>
              ))}
            </div>
          )}
          <div className="grid grid-cols-1 gap-2 md:grid-cols-3">
            {(['bear', 'base', 'bull'] as const).map((k) => {
              const spec = dossier.valuation.scenarios[k]
              const label = k === 'bear' ? '悲观 Bear' : k === 'base' ? '基准 Base' : '乐观 Bull'
              return (
                <div key={k} className="rounded-md border border-border bg-inset p-2.5">
                  <div className="flex items-center justify-between text-[11px] tabular-nums">
                    <span className="font-semibold text-foreground">
                      {label} ({Math.round(spec.probability * 100)}%)
                    </span>
                    <span className="font-mono font-semibold text-foreground">{price(live.targets[k].target_price)}</span>
                  </div>
                  <div className="mt-1 font-mono text-[11px] text-muted-foreground tabular-nums">
                    假设 {spec.multiple}
                    {dossier.valuation.method === 'faded_dcf' ? '%' : 'x'} · {spec.driver_label}: {spec.driver_value}
                  </div>
                  <p className="mt-1 leading-snug text-slate-300">{spec.narrative}</p>
                </div>
              )
            })}
          </div>
          {dossier.evidence.length > 0 && (
            <ul className="flex flex-col gap-1">
              {dossier.evidence.map((ev) => (
                <li key={ev.id} className="flex flex-wrap items-center gap-1.5 text-[11px] text-slate-200">
                  <span className="rounded border border-border bg-inset px-1 font-mono text-[10px] text-muted-foreground">
                    {ev.id}
                  </span>
                  {isSafeHttpsUrl(ev.url) ? (
                    <a
                      href={ev.url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex items-center gap-0.5 font-medium text-info hover:underline"
                    >
                      <span>{ev.title}</span>
                      <ExternalLink className="h-3 w-3" aria-hidden="true" />
                    </a>
                  ) : (
                    <span className="font-medium">{ev.title}</span>
                  )}
                  <span className="text-muted-foreground">
                    ({ev.publisher} · {ev.kind} · {ev.as_of})
                  </span>
                </li>
              ))}
            </ul>
          )}
          {dossier.limitations.length > 0 && (
            <ul className="border-t border-border pt-2 list-disc pl-4 text-[11px] text-muted-foreground">
              {dossier.limitations.map((lim) => (
                <li key={lim}>{lim}</li>
              ))}
            </ul>
          )}
        </div>
      </Disclosure>

      {versionsQuery.data &&
        versionsQuery.data.versions.length > 0 &&
        (() => {
          const chronological = [...versionsQuery.data.versions].sort((a, b) => a.version - b.version)
          const latestVer = chronological[chronological.length - 1]
          const firstVer = chronological[0]
          return (
            <section
              aria-label="版本演进时间轴"
              className="flex flex-col gap-2 rounded-lg border border-border bg-surface p-3.5"
            >
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border pb-2">
                <div className="flex flex-wrap items-center gap-2">
                  <h3 className="text-sm font-semibold text-foreground">
                    版本演进时间轴（
                    {chronological.length > 1 ? `v${firstVer?.version} → v${latestVer?.version}` : `v${dossier.version}`}
                    ）
                  </h3>
                  <span className="rounded border border-border bg-inset px-1.5 py-0 text-[10px] text-muted-foreground">
                    只增不改版本派生 · dossier/1
                  </span>
                </div>
                <span className="font-mono text-[11px] text-muted-foreground tabular-nums">
                  共 {chronological.length} 版 · 当前 SHA {dossier.content_sha256.slice(0, 8)}
                </span>
              </div>
              <ol className="flex flex-col gap-2 tabular-nums">
                {chronological.map((ver, idx) => {
                  const prev = idx > 0 ? chronological[idx - 1] : null
                  const unit = ver.method === 'faded_dcf' ? '%' : 'x'
                  const multDigits = ver.method === 'pb' || ver.method === 'ev_sales' ? 2 : 1
                  const priceChg =
                    prev?.price_at_publish != null &&
                    ver.price_at_publish != null &&
                    prev.price_at_publish > 0
                      ? ((ver.price_at_publish - prev.price_at_publish) / prev.price_at_publish) * 100
                      : null
                  const baseMultChanged =
                    prev != null &&
                    (prev.method !== ver.method ||
                      (prev.base_multiple != null &&
                        ver.base_multiple != null &&
                        Math.abs(ver.base_multiple - prev.base_multiple) > 1e-4))
                  return (
                    <li
                      key={ver.version}
                      className={cn(
                        'rounded-md border px-3 py-2',
                        ver.version === dossier.version
                          ? 'border-sky-500/28 bg-sky-500/10'
                          : 'border-border bg-inset',
                      )}
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="font-mono font-semibold text-foreground">v{ver.version}</span>
                          <span className="rounded border border-border bg-surface px-1 py-0 text-[10px] text-muted-foreground">
                            {ver.status === 'active' ? '生效' : ver.status === 'superseded' ? '已替代' : '已归档'}
                          </span>
                          <span className="font-medium text-foreground">{ver.title}</span>
                        </div>
                        <div className="flex flex-wrap items-center gap-2 text-[11px] text-muted-foreground">
                          <span>研究日 {ver.research_as_of}</span>
                          <span>发布 {ver.published_at.slice(0, 10)}</span>
                          {ver.price_at_publish != null && <span>发布价 {price(ver.price_at_publish)}</span>}
                        </div>
                      </div>
                      <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-muted-foreground">
                        <span>方法 {METHOD_LABELS[ver.method]}</span>
                        {ver.bear_multiple != null && ver.base_multiple != null && ver.bull_multiple != null && (
                          <span>
                            假设 {ver.bear_multiple.toFixed(multDigits)} /{' '}
                            <strong className="font-mono text-foreground">{ver.base_multiple.toFixed(multDigits)}</strong>{' '}
                            / {ver.bull_multiple.toFixed(multDigits)}
                            {unit}
                          </span>
                        )}
                        {ver.base_declared_target != null && (
                          <span>Base 声明目标 {price(ver.base_declared_target)}</span>
                        )}
                        <span>
                          {ver.pillar_count ?? 0} 论点 · {ver.trigger_count ?? 0} 触发器
                        </span>
                        {prev && (
                          <span className="flex flex-wrap items-center gap-1">
                            {prev.method !== ver.method && (
                              <span className="rounded border border-sky-500/28 bg-sky-500/14 px-1 py-0 text-[10px] text-sky-300">
                                方法 {METHOD_LABELS[prev.method]} → {METHOD_LABELS[ver.method]}
                              </span>
                            )}
                            {baseMultChanged &&
                              prev.method === ver.method &&
                              prev.base_multiple != null &&
                              ver.base_multiple != null && (
                                <span className="rounded border border-sky-500/28 bg-sky-500/14 px-1 py-0 text-[10px] text-sky-300">
                                  Base {prev.base_multiple.toFixed(multDigits)}
                                  {unit} → {ver.base_multiple.toFixed(multDigits)}
                                  {unit}
                                </span>
                              )}
                            {priceChg != null && (
                              <span
                                className={cn(
                                  'rounded border border-border bg-surface px-1 py-0 font-mono text-[10px]',
                                  changeColor(priceChg),
                                )}
                              >
                                发布价 {fmtSignedPct(priceChg, 1)}
                              </span>
                            )}
                          </span>
                        )}
                      </div>
                    </li>
                  )
                })}
              </ol>
            </section>
          )
        })()}
    </section>
  )
}
