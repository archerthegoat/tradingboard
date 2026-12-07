import { useQuery } from '@tanstack/react-query'
import { ExternalLink } from 'lucide-react'
import {
  type DossierViewResponse,
  type LiveTriggerEvalModel,
  dossierVersionsQuery,
} from '@/api/queries'
import { Disclosure } from '@/components/Primitives'
import { price } from '@/lib/format'
import { cn } from '@/lib/utils'
import { METHOD_LABELS, fmtSignedPct, isSafeHttpsUrl } from './helpers'

const EFFECT_META: Record<LiveTriggerEvalModel['effect'], { label: string; cls: string }> = {
  invalidate: { label: '失效', cls: 'border-red-300 bg-red-50 text-red-800' },
  rerate_down: { label: '下修', cls: 'border-amber-300 bg-amber-50 text-amber-900' },
  rerate_up: { label: '上修', cls: 'border-emerald-300 bg-emerald-50 text-emerald-800' },
}

const STATE_META: Record<LiveTriggerEvalModel['state'], { icon: string; label: string; cls: string }> = {
  fired: { icon: '●', label: '已触发', cls: 'bg-red-600 text-white font-medium' },
  armed: { icon: '○', label: '待命', cls: 'border border-neutral-300 bg-background text-neutral-700' },
  unknown: { icon: '◌', label: '未知（数据缺失）', cls: 'border border-dashed border-neutral-300 bg-neutral-50 text-muted-foreground' },
  review_due: { icon: '◷', label: '待复核', cls: 'border border-amber-300 bg-amber-50 text-amber-900 font-medium' },
  manual: { icon: '◇', label: '人工', cls: 'border border-neutral-200 bg-neutral-50 text-neutral-700' },
}

const SKEW_META: Record<'up' | 'down' | 'binary', { label: string; cls: string }> = {
  up: { label: '偏上行', cls: 'border-emerald-200 bg-emerald-50 text-emerald-800' },
  down: { label: '偏下行', cls: 'border-red-200 bg-red-50 text-red-800' },
  binary: { label: '双向事件', cls: 'border-amber-200 bg-amber-50 text-amber-900' },
}

const OP_LABEL: Record<string, string> = {
  gt: '>',
  ge: '≥',
  lt: '<',
  le: '≤',
  eq: '=',
  ne: '≠',
}

function formatObserved(val: number | string | null): string {
  if (val == null) return '数据缺失'
  if (typeof val === 'number') return Number.isFinite(val) ? val.toFixed(2) : '数据缺失'
  return val
}

export function DossierPanel({
  symbol,
  view,
  isLoading = false,
  error = null,
  onOpenCalc,
}: {
  symbol: string
  view: DossierViewResponse | null
  isLoading?: boolean
  error?: unknown
  onOpenCalc: () => void
}) {
  const versionsQuery = useQuery({
    ...dossierVersionsQuery(symbol),
    enabled: view != null,
  })

  if (isLoading) {
    return (
      <section aria-label="研究档案" className="rounded-lg border bg-background p-5 text-xs text-muted-foreground">
        正在读取 {symbol} 研究档案…
      </section>
    )
  }

  if (error) {
    return (
      <section aria-label="研究档案" role="alert" className="rounded-lg border border-red-200 bg-red-50 p-4 text-xs text-red-800">
        {error instanceof Error ? error.message : `读取 ${symbol} 研究档案失败`}
      </section>
    )
  }

  if (!view) {
    return (
      <section
        aria-label="研究档案"
        className="flex flex-col items-start gap-2.5 rounded-lg border border-dashed bg-background p-5 text-xs"
      >
        <h3 className="text-sm font-semibold text-foreground">{symbol} 尚无已发布研究档案</h3>
        <p className="max-w-2xl leading-relaxed text-muted-foreground">
          研究实验、纪要分析与多轮推演在 <code className="rounded bg-neutral-100 px-1 py-0.5">trading-assistant</code> 中完成；定稿后的结构化结论通过{' '}
          <code className="rounded bg-neutral-100 px-1 py-0.5">PUT /api/valuation/dossiers/{symbol}</code> 发布至本地运行库，TradingBoard 每日按实时现价与财报事实确定性重算空间、触发器与复核新鲜度（不调用 LLM，也不保存个人持仓/价格梯）。
        </p>
        <button
          type="button"
          onClick={onOpenCalc}
          className="rounded bg-foreground px-3 py-1.5 text-xs font-medium text-background hover:opacity-90"
        >
          前往情景草稿反算 →
        </button>
      </section>
    )
  }

  const { dossier, live } = view
  const triggerSpecById = new Map(dossier.triggers.map((t) => [t.id, t]))

  return (
    <section aria-label="研究档案" className="flex flex-col gap-3 text-xs">
      {live.warnings.length > 0 && (
        <div role="alert" className="rounded-md border border-amber-300 bg-amber-50 px-3 py-2 text-amber-950">
          <div className="font-medium">实时评估提示</div>
          <ul className="mt-0.5 list-disc pl-4">
            {live.warnings.map((w) => (
              <li key={w}>{w}</li>
            ))}
          </ul>
        </div>
      )}

      {/* Row 1: Thesis (left) + Triggers Ledger (right) */}
      <div className="grid grid-cols-1 gap-3 lg:grid-cols-[minmax(0,1.15fr)_minmax(0,1fr)]">
        <div className="flex flex-col gap-2.5 rounded-lg border bg-background p-3.5">
          <div className="border-b pb-2">
            <h3 className="text-sm font-semibold text-foreground">{dossier.title}</h3>
            <p className="mt-1 leading-relaxed text-neutral-800">{dossier.thesis.summary}</p>
          </div>

          <div className="flex flex-col gap-2">
            <div className="text-[11px] font-medium text-muted-foreground">论点支柱 ({dossier.thesis.pillars.length})</div>
            {dossier.thesis.pillars.map((p) => (
              <div key={p.id} className="rounded-md border bg-neutral-50/70 p-2.5">
                <div className="flex flex-wrap items-center justify-between gap-1">
                  <span className="font-semibold text-foreground">
                    {p.id} · {p.title}
                  </span>
                  {p.evidence && p.evidence.length > 0 && (
                    <span className="flex flex-wrap gap-1">
                      {p.evidence.map((eid) => (
                        <span
                          key={eid}
                          className="rounded border border-neutral-300 bg-background px-1 py-0 text-[10px] text-muted-foreground"
                        >
                          {eid}
                        </span>
                      ))}
                    </span>
                  )}
                </div>
                <p className="mt-1 leading-relaxed text-neutral-700">{p.detail}</p>
              </div>
            ))}
          </div>

          <div className="rounded-md border border-sky-200 bg-sky-50/50 p-2.5">
            <div className="text-[11px] font-medium text-sky-900">差异认知（Variant Perception）</div>
            <p className="mt-1 leading-relaxed text-sky-950">{dossier.thesis.variant_perception}</p>
            {live.consensus_gap && (
              <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-[11px] text-sky-900 tabular-nums">
                <span>
                  {live.consensus_gap.driver_label}：作者 <strong>{live.consensus_gap.author.toFixed(2)}</strong> vs 一致{' '}
                  <strong>{live.consensus_gap.consensus.toFixed(2)}</strong>（{fmtSignedPct(live.consensus_gap.gap_pct, 1)}）
                </span>
                <span className="rounded border border-sky-300 bg-background px-1 py-0 text-[10px]">
                  {live.consensus_gap.source}
                </span>
              </div>
            )}
          </div>
        </div>

        {/* Triggers Ledger */}
        <div className="flex flex-col gap-2 rounded-lg border bg-background p-3.5">
          <div className="flex items-center justify-between border-b pb-2">
            <h3 className="text-sm font-semibold text-foreground">重定价 / 失效触发器 ({live.triggers.length})</h3>
            <span className="text-[11px] text-muted-foreground tabular-nums">实时截至 {live.as_of ?? '—'}</span>
          </div>

          <div className="flex flex-col gap-2">
            {live.triggers.map((tr) => {
              const eff = EFFECT_META[tr.effect]
              const st = STATE_META[tr.state]
              const spec = triggerSpecById.get(tr.id)
              const isInvalidateFired = tr.state === 'fired' && tr.effect === 'invalidate'
              return (
                <div
                  key={tr.id}
                  data-trigger-id={tr.id}
                  data-trigger-state={tr.state}
                  className={cn(
                    'rounded-md border p-2.5',
                    isInvalidateFired
                      ? 'border-red-400 bg-red-50/70'
                      : tr.state === 'fired'
                        ? 'border-red-300 bg-red-50/30'
                        : tr.state === 'review_due'
                          ? 'border-amber-300 bg-amber-50/40'
                          : 'bg-neutral-50/50',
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
                    <span className="text-[11px] text-muted-foreground tabular-nums">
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
                  <div className="mt-0.5 text-[11px] text-neutral-600">复核动作：{tr.review_note}</div>
                </div>
              )
            })}
          </div>
        </div>
      </div>

      {/* Row 2: Runway (Drivers + Catalysts) */}
      <div className="flex flex-col gap-2.5 rounded-lg border bg-background p-3.5">
        <div className="flex items-center justify-between border-b pb-2">
          <h3 className="text-sm font-semibold text-foreground">前瞻跑道 · {dossier.runway.horizon_months} 个月</h3>
          <span className="text-[11px] text-muted-foreground">
            估值方法：{METHOD_LABELS[dossier.valuation.method]} · 目标期 {dossier.valuation.target_horizon} · 股本口径{' '}
            {dossier.valuation.capital_structure === 'pinned' ? '档案钉住' : 'TB 实时'}
          </span>
        </div>

        {dossier.runway.drivers && dossier.runway.drivers.length > 0 && (
          <div>
            <div className="mb-1.5 text-[11px] font-medium text-muted-foreground">核心经营驱动</div>
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-4">
              {dossier.runway.drivers.map((drv, idx) => (
                <div key={`${drv.metric}-${idx}`} className="rounded-md border bg-neutral-50/70 p-2.5 tabular-nums">
                  <div className="flex items-center justify-between gap-1 text-[11px] text-muted-foreground">
                    <span>{drv.label}</span>
                    <span>{drv.by}</span>
                  </div>
                  <div className="mt-1 text-sm font-semibold text-foreground">
                    {drv.current}
                    {drv.unit} → {drv.target}
                    {drv.unit}
                  </div>
                  {drv.evidence && drv.evidence.length > 0 && (
                    <div className="mt-1 flex flex-wrap gap-1">
                      {drv.evidence.map((eid) => (
                        <span key={eid} className="rounded border bg-background px-1 text-[10px] text-muted-foreground">
                          {eid}
                        </span>
                      ))}
                    </div>
                  )}
                </div>
              ))}
            </div>
          </div>
        )}

        {dossier.runway.catalysts && dossier.runway.catalysts.length > 0 && (
          <div>
            <div className="mb-1.5 text-[11px] font-medium text-muted-foreground">催化剂窗口</div>
            <div className="flex flex-col gap-1.5">
              {dossier.runway.catalysts.map((cat, idx) => {
                const skew = SKEW_META[cat.skew]
                return (
                  <div
                    key={`${cat.window_start}-${idx}`}
                    className="flex flex-wrap items-center justify-between gap-2 rounded-md border bg-neutral-50/50 px-2.5 py-1.5"
                  >
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-mono text-[11px] text-muted-foreground tabular-nums">
                        {cat.window_start} .. {cat.window_end}
                      </span>
                      <span className="font-medium text-foreground">{cat.label}</span>
                      <span className={cn('rounded border px-1.5 py-0 text-[10px]', skew.cls)}>{skew.label}</span>
                    </div>
                    <div className="flex items-center gap-1.5 text-[10px] text-muted-foreground">
                      {cat.links && cat.links.length > 0 && <span>关联：{cat.links.join(' / ')}</span>}
                      {cat.evidence?.map((eid) => (
                        <span key={eid} className="rounded border bg-background px-1">
                          {eid}
                        </span>
                      ))}
                    </div>
                  </div>
                )
              })}
            </div>
          </div>
        )}

        {/* Bear / Base / Bull Valuation Assumption Narratives */}
        <div className="grid grid-cols-1 gap-2 md:grid-cols-3">
          {(['bear', 'base', 'bull'] as const).map((k) => {
            const spec = dossier.valuation.scenarios[k]
            const liveT = live.targets[k]
            const label = k === 'bear' ? '悲观 Bear' : k === 'base' ? '基准 Base' : '乐观 Bull'
            return (
              <div key={k} className="rounded-md border bg-neutral-50/50 p-2.5">
                <div className="flex items-center justify-between text-[11px] tabular-nums">
                  <span className="font-semibold text-foreground">
                    {label} ({Math.round(spec.probability * 100)}%)
                  </span>
                  <span className="font-semibold">{price(liveT.target_price)}</span>
                </div>
                <div className="mt-1 text-[11px] text-muted-foreground tabular-nums">
                  假设 {spec.multiple}
                  {dossier.valuation.method === 'faded_dcf' ? '%' : 'x'} · {spec.driver_label}: {spec.driver_value}
                </div>
                <p className="mt-1 leading-snug text-neutral-700">{spec.narrative}</p>
              </div>
            )
          })}
        </div>
      </div>

      {/* Row 3: Evidence + Limitations + Version History */}
      <div className="flex flex-col gap-2 rounded-lg border bg-background p-3.5">
        <div className="text-[11px] font-medium text-muted-foreground">
          证据索引 ({dossier.evidence.length})
        </div>
        {dossier.evidence.length > 0 ? (
          <ul className="flex flex-col gap-1">
            {dossier.evidence.map((ev) => (
              <li key={ev.id} className="flex flex-wrap items-center gap-1.5 text-[11px] text-neutral-800">
                <span className="rounded border bg-neutral-50 px-1 font-mono text-[10px] text-muted-foreground">
                  {ev.id}
                </span>
                {isSafeHttpsUrl(ev.url) ? (
                  <a
                    href={ev.url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex items-center gap-0.5 font-medium text-sky-700 hover:underline"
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
        ) : (
          <p className="text-[11px] text-muted-foreground">无外部证据条目</p>
        )}

        {dossier.limitations.length > 0 && (
          <div className="mt-1 border-t pt-2">
            <div className="text-[11px] font-medium text-muted-foreground">局限性与声明</div>
            <ul className="mt-1 list-disc pl-4 text-[11px] text-muted-foreground">
              {dossier.limitations.map((lim) => (
                <li key={lim}>{lim}</li>
              ))}
            </ul>
          </div>
        )}

        {versionsQuery.data && versionsQuery.data.versions.length > 0 && (
          <Disclosure
            ariaLabel="版本历史"
            label={`版本历史 (${versionsQuery.data.versions.length})`}
            summary={`当前 v${dossier.version} · SHA ${dossier.content_sha256.slice(0, 8)}`}
            className="mt-1"
          >
            <div className="px-3 py-2">
              <table className="w-full border-collapse text-[11px] tabular-nums">
                <thead>
                  <tr className="border-b text-left text-muted-foreground">
                    <th className="py-1 pr-2 font-medium">版本</th>
                    <th className="py-1 px-2 font-medium">状态</th>
                    <th className="py-1 px-2 font-medium">研究截止</th>
                    <th className="py-1 px-2 font-medium">发布时间</th>
                    <th className="py-1 px-2 text-right font-medium">发布时价</th>
                    <th className="py-1 pl-2 font-medium">摘要</th>
                  </tr>
                </thead>
                <tbody>
                  {versionsQuery.data.versions.map((ver) => (
                    <tr key={ver.version} className="border-b last:border-b-0">
                      <td className="py-1 pr-2 font-medium">v{ver.version}</td>
                      <td className="py-1 px-2">{ver.status}</td>
                      <td className="py-1 px-2">{ver.research_as_of}</td>
                      <td className="py-1 px-2 text-muted-foreground">{ver.published_at.slice(0, 10)}</td>
                      <td className="py-1 px-2 text-right">{price(ver.price_at_publish)}</td>
                      <td className="py-1 pl-2 text-muted-foreground">{ver.title}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Disclosure>
        )}
      </div>
    </section>
  )
}
