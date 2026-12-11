import { AlertTriangle, Code2, Sparkles } from 'lucide-react'
import { useMemo, useState } from 'react'
import type { EventRecordModel, StrategyCreateRequest, StrategySpecInput } from '@/api/queries'
import { Inspector } from '@/components/Primitives'
import {
  buildAtrTrailTemplate,
  buildSmaTimingTemplate,
  buildVolManagedTemplate,
} from './strategyHelpers'

export function StrategyCreateDrawer({
  open,
  initialKey,
  initialSpec,
  verifiedEvents,
  submitting,
  serverError,
  onSubmit,
  onClose,
}: {
  open: boolean
  initialKey?: string | null
  initialSpec?: Record<string, unknown> | null
  verifiedEvents: EventRecordModel[]
  submitting: boolean
  serverError: string | null
  onSubmit: (payload: StrategyCreateRequest) => Promise<void>
  onClose: () => void
}) {
  const defaultTemplate = useMemo(() => buildSmaTimingTemplate('SPY'), [])
  const [strategyKey, setStrategyKey] = useState(initialKey ?? defaultTemplate.key)
  const [specText, setSpecText] = useState(() =>
    JSON.stringify(initialSpec ?? defaultTemplate.spec, null, 2),
  )
  const [localError, setLocalError] = useState<string | null>(null)

  if (!open) return null

  const applyTemplate = (tpl: { key: string; spec: StrategySpecInput }) => {
    setLocalError(null)
    if (!initialKey) setStrategyKey(tpl.key)
    setSpecText(JSON.stringify(tpl.spec, null, 2))
  }

  const injectEventCompositionTemplate = (ev: EventRecordModel) => {
    if (!ev.spec_hash) return
    setLocalError(null)
    const cleanKey = `evt_${ev.key.toLowerCase().replace(/[^a-z0-9_.-]/g, '_')}_timing`.slice(0, 60)
    if (!initialKey) setStrategyKey(cleanKey)
    const spec: StrategySpecInput = {
      schema_version: 'strategy/1',
      name: `事件组合 · ${ev.key} v${ev.version}`,
      description: `Merkle 锁定上游事件 ${ev.key} v${ev.version}，与 SPY 200日均线组合为两档暴露阶梯`,
      category: 'event_composition',
      objective_enum: 'drawdown',
      return_basis: 'total_return',
      universe: { symbols: ['SPY'] },
      regime: {
        mode: 'signal',
        signal: {
          type: 'combine',
          op: 'and',
          children: [
            { type: 'primitive', kind: 'close_above_sma', symbol: 'SPY', window: 200 },
            {
              type: 'combine',
              op: 'not',
              children: [
                {
                  type: 'primitive',
                  kind: 'event_ref',
                  event_key: ev.key,
                  event_version: String(ev.version),
                  event_spec_hash: ev.spec_hash,
                  events_version: ev.protocol_version ?? 'v2.1',
                  hold_days: 21,
                },
              ],
            },
          ],
        },
        exposure_ladder: [0.25, 1.0],
      },
      hysteresis: { persist_days: 2, min_hold_days: 5, cooldown_days: 0 },
      sizing: { mode: 'single_asset', max_single_weight: 1.0 },
      stops: { mode: 'none', reentry_policy: 'signal_on_after_cooldown' },
      execution: {
        fill_convention: 'next_open',
        cash_yield: 'US3M',
        commission_bps: 1.0,
        spread_bps: 2.0,
        slippage_bps: 3.0,
      },
    }
    setSpecText(JSON.stringify(spec, null, 2))
  }

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    setLocalError(null)
    const trimmedKey = strategyKey.trim()
    if (!trimmedKey) {
      setLocalError('请填写策略唯一键 key（小写字母/数字开头，允许 a-z0-9_.-）')
      return
    }
    let parsed: unknown
    try {
      parsed = JSON.parse(specText)
    } catch (err) {
      setLocalError(`规格 JSON 语法错误：${err instanceof Error ? err.message : String(err)}`)
      return
    }
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
      setLocalError('规格 JSON 必须为合法对象（schema_version: "strategy/1"）')
      return
    }
    await onSubmit({
      key: trimmedKey,
      spec: parsed as StrategySpecInput,
    })
  }

  return (
    <>
      <div
        aria-hidden="true"
        onClick={onClose}
        className="fixed inset-0 z-20 bg-neutral-900/20 backdrop-blur-[1px]"
      />
      <Inspector
        variant="overlay"
        ariaLabel="新建声明式策略抽屉"
        title={initialKey ? `新建策略版本 (${initialKey})` : '新建声明式策略规格 (strategy/1)'}
        subtitle="封闭 9 原语 · 预注册主目标与全收益口径 · 自动派生规范 spec_hash"
        onClose={onClose}
        className="max-w-[700px]"
      >
        <form onSubmit={(e) => void handleSubmit(e)} className="flex flex-col gap-3 text-xs">
          {/* Quick Presets */}
          <div className="space-y-1.5 rounded-lg border bg-neutral-50/70 p-2.5">
            <div className="flex items-center gap-1 font-medium text-foreground">
              <Sparkles className="h-3.5 w-3.5 text-sky-700" aria-hidden="true" />
              <span>快速填充公开 ETF 声明式模板（严禁写入任何个人账户/下单词）</span>
            </div>
            <div className="flex flex-wrap gap-1.5">
              <button
                type="button"
                onClick={() => applyTemplate(buildSmaTimingTemplate('SPY'))}
                className="rounded border bg-background px-2 py-1 text-[11px] text-foreground hover:bg-neutral-100"
              >
                SPY 200日均线择时
              </button>
              <button
                type="button"
                onClick={() => applyTemplate(buildVolManagedTemplate('SPY'))}
                className="rounded border bg-background px-2 py-1 text-[11px] text-foreground hover:bg-neutral-100"
              >
                EMA(50/200) + 低波控回撤
              </button>
              <button
                type="button"
                onClick={() => applyTemplate(buildAtrTrailTemplate('SPY'))}
                className="rounded border bg-background px-2 py-1 text-[11px] text-foreground hover:bg-neutral-100"
              >
                TSMOM + ATR 追踪止损
              </button>
            </div>

            {verifiedEvents.length > 0 && (
              <div className="pt-1">
                <div className="mb-1 text-[10px] text-muted-foreground">
                  或锁定已校验上游事件生成 Event Composition 模板（自动填充 Merkle event_spec_hash）：
                </div>
                <div className="flex flex-wrap gap-1">
                  {verifiedEvents.slice(0, 6).map((ev) => (
                    <button
                      key={ev.id}
                      type="button"
                      onClick={() => injectEventCompositionTemplate(ev)}
                      className="rounded border border-sky-200 bg-sky-50/80 px-2 py-0.5 font-mono text-[10px] text-sky-950 hover:bg-sky-100"
                    >
                      + event_ref({ev.key} v{ev.version})
                    </button>
                  ))}
                </div>
              </div>
            )}
          </div>

          <label className="flex flex-col gap-1">
            <span className="font-medium text-foreground">策略 Key（同 Key 提交将自动递增只增不改版本号）</span>
            <input
              type="text"
              value={strategyKey}
              onChange={(e) => setStrategyKey(e.target.value)}
              placeholder="例如 etf_sma200_timing"
              aria-label="策略 Key"
              className="h-8 rounded-md border bg-background px-2.5 font-mono text-xs text-foreground outline-none focus:border-neutral-500"
            />
          </label>

          <label className="flex flex-col gap-1">
            <span className="flex items-center justify-between font-medium text-foreground">
              <span className="inline-flex items-center gap-1">
                <Code2 className="h-3.5 w-3.5 text-muted-foreground" aria-hidden="true" />
                <span>声明式规格 JSON（schema_version = &quot;strategy/1&quot;）</span>
              </span>
              <span className="text-[10px] font-normal text-muted-foreground">
                服务端闭集校验 · extra=&quot;forbid&quot; · 暴露阶梯步长 0.05
              </span>
            </span>
            <textarea
              value={specText}
              onChange={(e) => setSpecText(e.target.value)}
              rows={20}
              aria-label="策略规格 JSON"
              spellCheck={false}
              className="w-full rounded-md border bg-neutral-50/40 p-2.5 font-mono text-[11px] leading-relaxed text-foreground outline-none focus:border-neutral-500"
            />
          </label>

          {(localError || serverError) && (
            <div
              role="alert"
              className="flex items-start gap-1.5 rounded-md border border-red-200 bg-red-50/80 px-3 py-2 text-[11px] text-red-950"
            >
              <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-red-700" aria-hidden="true" />
              <span>{localError ?? serverError}</span>
            </div>
          )}

          <div className="flex items-center justify-end gap-2 border-t pt-3">
            <button
              type="button"
              onClick={onClose}
              className="inline-flex h-8 items-center rounded-md border bg-background px-3 text-xs text-muted-foreground hover:text-foreground"
            >
              取消
            </button>
            <button
              type="submit"
              disabled={submitting}
              className="inline-flex h-8 items-center gap-1.5 rounded-md bg-foreground px-3.5 text-xs font-medium text-background transition-opacity hover:opacity-90 disabled:opacity-50"
            >
              <span>{submitting ? '保存中…' : '保存草稿版本'}</span>
            </button>
          </div>
        </form>
      </Inspector>
    </>
  )
}
