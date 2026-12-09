import { Check, Copy, Download, Sparkles } from 'lucide-react'
import { useState } from 'react'
import {
  type CalcMethod,
  type DossierViewResponse,
  type ValuationCalcRequest,
  type ValuationFactsRow,
  useValuationCalc,
} from '@/api/queries'
import { changeColor, percent, price } from '@/lib/format'
import { cn } from '@/lib/utils'
import {
  type BandCalcPrefill,
  CALC_METHODS,
  defaultAssumptions,
  defaultMethodFor,
  priceBandPrefillForMethod,
} from './helpers'

function parseFinite(raw: string): number | null {
  const trimmed = raw.trim()
  if (trimmed === '') return null
  const num = Number(trimmed)
  return Number.isFinite(num) ? num : null
}

function driverHintForMethod(row: ValuationFactsRow, method: CalcMethod): { value: number | null; label: string } {
  if (method === 'forward_pe') {
    const val = row.eps_fy1 ?? row.eps_fy2 ?? row.eps_ttm
    const label = row.eps_fy1 != null ? 'FY1 EPS' : row.eps_fy2 != null ? 'FY2 EPS' : 'TTM EPS'
    return { value: val, label }
  }
  if (method === 'pb') {
    return { value: row.book_value_per_share, label: 'BVPS' }
  }
  if (method === 'ev_sales') {
    const val = row.revenue_fy1 ?? row.revenue_ttm
    return { value: val, label: row.revenue_fy1 != null ? 'NTM Revenue' : 'TTM Revenue' }
  }
  if (method === 'ev_ebitda') {
    return { value: row.ebitda_ttm, label: 'TTM EBITDA' }
  }
  return { value: row.fcf_ttm, label: 'TTM FCF' }
}

export function StatelessCalcPanel({
  row,
  dossierView,
  prefill,
}: {
  row: ValuationFactsRow
  dossierView?: DossierViewResponse | null
  prefill?: BandCalcPrefill | null
}) {
  const initialMethod = prefill?.method ?? defaultMethodFor(row.active_model)
  const initAssump = prefill
    ? { bear: prefill.bear, base: prefill.base, bull: prefill.bull }
    : defaultAssumptions(row, initialMethod)
  const [method, setMethod] = useState<CalcMethod>(initialMethod)
  const [bear, setBear] = useState(initAssump.bear)
  const [base, setBase] = useState(initAssump.base)
  const [bull, setBull] = useState(initAssump.bull)
  const [discountRate, setDiscountRate] = useState(row.discount_rate_pct?.toFixed(2) ?? '10.0')
  const [formError, setFormError] = useState<string | null>(null)
  const [copyNote, setCopyNote] = useState<{ tone: 'emerald' | 'amber'; text: string } | null>(
    prefill ? { tone: 'emerald', text: `已从 ${prefill.sourceLabel} 预填假设` } : null,
  )
  const calc = useValuationCalc()
  const activeMethodBandPrefill = priceBandPrefillForMethod(row, method)
  const missingNetDebtForMethod =
    row.net_debt == null && (method === 'ev_sales' || method === 'ev_ebitda' || method === 'faded_dcf')

  const handleMethodChange = (next: CalcMethod) => {
    setMethod(next)
    const defaults = defaultAssumptions(row, next)
    setBear(defaults.bear)
    setBase(defaults.base)
    setBull(defaults.bull)
    setFormError(null)
    setCopyNote(null)
    calc.reset()
  }

  const handlePrefillFrom5YBand = () => {
    if (!activeMethodBandPrefill) return
    setBear(activeMethodBandPrefill.bear)
    setBase(activeMethodBandPrefill.base)
    setBull(activeMethodBandPrefill.bull)
    setFormError(null)
    setCopyNote({ tone: 'emerald', text: `已从 ${activeMethodBandPrefill.sourceLabel} 预填假设` })
    calc.reset()
  }

  const handleLoadFromDossier = () => {
    if (!dossierView) return
    const val = dossierView.dossier.valuation
    setMethod(val.method)
    const digits = val.method === 'pb' ? 2 : 1
    setBear(val.scenarios.bear.multiple.toFixed(digits))
    setBase(val.scenarios.base.multiple.toFixed(digits))
    setBull(val.scenarios.bull.multiple.toFixed(digits))
    if (val.method === 'faded_dcf' && val.discount_rate != null) {
      setDiscountRate(val.discount_rate.toFixed(2))
    }
    setFormError(null)
    setCopyNote({ tone: 'emerald', text: `已从档案 v${dossierView.dossier.version} 载入假设` })
    calc.reset()
  }

  const handleCopyDraftJson = async () => {
    const bearNum = parseFinite(bear)
    const baseNum = parseFinite(base)
    const bullNum = parseFinite(bull)
    if (bearNum == null || baseNum == null || bullNum == null) {
      setCopyNote(null)
      setFormError('请先填写有效的悲观、基准与乐观数值后再复制草稿 JSON')
      return
    }
    const hint = driverHintForMethod(row, method)
    const matchingDossier = dossierView?.dossier.valuation.method === method ? dossierView.dossier.valuation : null
    const calcMatches = calc.data != null && calc.data.method === method
    const calcByCase = calcMatches ? new Map(calc.data.scenarios.map((s) => [s.case, s.target_price])) : new Map()
    const horizonDate = new Date()
    horizonDate.setFullYear(horizonDate.getFullYear() + 1)
    const draft = {
      schema_version: 'dossier/1',
      symbol: row.symbol,
      valuation: {
        method,
        target_horizon: matchingDossier?.target_horizon ?? horizonDate.toISOString().slice(0, 10),
        capital_structure: 'live',
        ...(method === 'faded_dcf' && parseFinite(discountRate) != null
          ? { discount_rate: parseFinite(discountRate) }
          : {}),
        terminal_growth: 3.0,
        years: 5,
        scenarios: {
          bear: {
            probability: 0.25,
            multiple: bearNum,
            driver_value: matchingDossier?.scenarios.bear.driver_value ?? hint.value,
            driver_label: matchingDossier?.scenarios.bear.driver_label ?? hint.label,
            narrative: matchingDossier?.scenarios.bear.narrative ?? '',
            ...(calcByCase.get('bear') != null ? { declared_target: Number(calcByCase.get('bear')!.toFixed(2)) } : {}),
          },
          base: {
            probability: 0.5,
            multiple: baseNum,
            driver_value: matchingDossier?.scenarios.base.driver_value ?? hint.value,
            driver_label: matchingDossier?.scenarios.base.driver_label ?? hint.label,
            narrative: matchingDossier?.scenarios.base.narrative ?? '',
            ...(calcByCase.get('base') != null ? { declared_target: Number(calcByCase.get('base')!.toFixed(2)) } : {}),
          },
          bull: {
            probability: 0.25,
            multiple: bullNum,
            driver_value: matchingDossier?.scenarios.bull.driver_value ?? hint.value,
            driver_label: matchingDossier?.scenarios.bull.driver_label ?? hint.label,
            narrative: matchingDossier?.scenarios.bull.narrative ?? '',
            ...(calcByCase.get('bull') != null ? { declared_target: Number(calcByCase.get('bull')!.toFixed(2)) } : {}),
          },
        },
      },
    }
    const text = JSON.stringify(draft, null, 2)
    try {
      if (typeof navigator !== 'undefined' && navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(text)
        setFormError(null)
        setCopyNote({ tone: 'emerald', text: '已复制档案草稿 JSON（未写库）' })
      } else {
        setCopyNote({ tone: 'amber', text: '当前环境不支持剪贴板 API' })
      }
    } catch {
      setCopyNote({ tone: 'amber', text: '剪贴板写入失败，请检查浏览器权限' })
    }
  }

  const methodUnit = CALC_METHODS.find((m) => m.key === method)?.unit ?? 'x'

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault()
    const bearNum = parseFinite(bear)
    const baseNum = parseFinite(base)
    const bullNum = parseFinite(bull)
    if (bearNum == null || baseNum == null || bullNum == null) {
      setFormError('请输入有效的悲观、基准与乐观数值')
      return
    }
    if (!(bearNum <= baseNum && baseNum <= bullNum)) {
      setFormError('假设必须满足：悲观 ≤ 基准 ≤ 乐观')
      return
    }
    if (method !== 'faded_dcf' && bearNum <= 0) {
      setFormError('估值倍数假设必须大于 0')
      return
    }
    let waccNum: number | undefined
    if (method === 'faded_dcf') {
      const parsed = parseFinite(discountRate)
      if (parsed == null || parsed <= 3.0) {
        setFormError('衰退 DCF 折现率（WACC）必须大于永续增速 3.0%')
        return
      }
      waccNum = parsed
    }

    setFormError(null)
    const payload: ValuationCalcRequest = {
      method,
      symbol: row.symbol,
      bear: bearNum,
      base: baseNum,
      bull: bullNum,
      terminal_growth: 3.0,
      years: 5,
      bear_fcf_haircut: 0.85,
      ...(waccNum != null ? { discount_rate: waccNum } : {}),
    }
    calc.mutate(payload)
  }

  const activeError = formError ?? (calc.error ? (calc.error instanceof Error ? calc.error.message : '情景计算失败') : null)

  return (
    <section
      aria-label="无状态情景计算器"
      className="flex flex-col gap-3 rounded-lg border border-dashed border-neutral-300 bg-background p-3.5"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-dashed pb-2.5">
        <div>
          <h3 className="text-sm font-semibold">无状态情景计算器 · {row.symbol}</h3>
          <p className="mt-0.5 text-[11px] text-muted-foreground">
            纯函数即时反算，绝不写入数据库或保存个人假设 / 价格梯
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          {activeMethodBandPrefill && (
            <button
              type="button"
              onClick={handlePrefillFrom5YBand}
              className="inline-flex items-center gap-1 rounded border border-sky-300 bg-sky-50/70 px-2 py-0.5 text-[11px] font-medium text-sky-900 hover:bg-sky-100"
            >
              <Sparkles className="h-3 w-3" aria-hidden="true" />
              <span>用 5Y 倍数带预填</span>
            </button>
          )}
          {dossierView && (
            <button
              type="button"
              onClick={handleLoadFromDossier}
              className="inline-flex items-center gap-1 rounded border border-neutral-300 bg-background px-2 py-0.5 text-[11px] font-medium text-foreground hover:bg-neutral-100"
            >
              <Download className="h-3 w-3" aria-hidden="true" />
              <span>从档案载入假设</span>
            </button>
          )}
          <button
            type="button"
            onClick={() => void handleCopyDraftJson()}
            className="inline-flex items-center gap-1 rounded border border-neutral-300 bg-background px-2 py-0.5 text-[11px] font-medium text-foreground hover:bg-neutral-100"
          >
            {copyNote?.tone === 'emerald' && copyNote.text.startsWith('已复制') ? (
              <Check className="h-3 w-3 text-emerald-700" aria-hidden="true" />
            ) : (
              <Copy className="h-3 w-3" aria-hidden="true" />
            )}
            <span>复制为档案草稿 JSON</span>
          </button>
          <span className="rounded border border-dashed border-neutral-300 px-1.5 py-0.5 text-[10px] text-muted-foreground">
            你的假设·不入库
          </span>
        </div>
      </div>

      {copyNote && !activeError && (
        <div
          role={copyNote.tone === 'amber' ? 'alert' : 'status'}
          className={cn(
            'rounded border px-2.5 py-1 text-[11px]',
            copyNote.tone === 'amber'
              ? 'border-amber-300 bg-amber-50 text-amber-950'
              : 'border-emerald-200 bg-emerald-50/70 text-emerald-900',
          )}
        >
          {copyNote.text}
        </div>
      )}

      <form onSubmit={handleSubmit} noValidate className="flex flex-col gap-3 text-xs">
        <div className="flex flex-wrap gap-1" role="group" aria-label="估值方法">
          {CALC_METHODS.map((m) => (
            <button
              key={m.key}
              type="button"
              onClick={() => handleMethodChange(m.key)}
              className={cn(
                'rounded border px-2 py-1 text-[11px] transition-colors',
                method === m.key
                  ? 'border-foreground bg-foreground text-background'
                  : 'border-neutral-200 bg-background text-neutral-700 hover:bg-neutral-100',
              )}
            >
              {m.label}
            </button>
          ))}
        </div>

        {missingNetDebtForMethod && (
          <div className="rounded border border-amber-300 bg-amber-50 px-2.5 py-1.5 text-[11px] text-amber-950">
            当前标的缺少净债务（net_debt）数据；EV 与 DCF 估值严禁补零，提交计算将返回缺失提示，请先补齐财报或改用 PE / PB 视角。
          </div>
        )}

        <div className="grid grid-cols-3 gap-2">
          <label className="flex flex-col gap-1">
            <span className="text-[11px] text-muted-foreground">悲观 ({methodUnit})</span>
            <input
              type="number"
              step="any"
              required
              aria-label="悲观假设"
              value={bear}
              onChange={(e) => {
                setBear(e.target.value)
                setFormError(null)
                setCopyNote(null)
                calc.reset()
              }}
              className="rounded border px-2 py-1 text-xs tabular-nums"
            />
          </label>
          <label className="flex flex-col gap-1">
            <span className="text-[11px] text-muted-foreground">基准 ({methodUnit})</span>
            <input
              type="number"
              step="any"
              required
              aria-label="基准假设"
              value={base}
              onChange={(e) => {
                setBase(e.target.value)
                setFormError(null)
                setCopyNote(null)
                calc.reset()
              }}
              className="rounded border px-2 py-1 text-xs tabular-nums"
            />
          </label>
          <label className="flex flex-col gap-1">
            <span className="text-[11px] text-muted-foreground">乐观 ({methodUnit})</span>
            <input
              type="number"
              step="any"
              required
              aria-label="乐观假设"
              value={bull}
              onChange={(e) => {
                setBull(e.target.value)
                setFormError(null)
                setCopyNote(null)
                calc.reset()
              }}
              className="rounded border px-2 py-1 text-xs tabular-nums"
            />
          </label>
        </div>

        {method === 'faded_dcf' && (
          <label className="flex items-center gap-2 text-[11px] text-muted-foreground">
            <span>折现率 WACC (%)</span>
            <input
              type="number"
              step="any"
              required
              aria-label="折现率"
              value={discountRate}
              onChange={(e) => {
                setDiscountRate(e.target.value)
                setFormError(null)
                setCopyNote(null)
                calc.reset()
              }}
              className="w-24 rounded border px-2 py-1 text-xs text-foreground tabular-nums"
            />
          </label>
        )}

        <button
          type="submit"
          disabled={calc.isPending}
          className="rounded bg-foreground px-3 py-1.5 text-xs font-medium text-background hover:opacity-90 disabled:opacity-50"
        >
          {calc.isPending ? '计算中…' : '计算情景区间'}
        </button>
      </form>

      {activeError && (
        <div role="alert" className="rounded border border-red-200 bg-red-50 px-2.5 py-1.5 text-xs text-red-700">
          {activeError}
        </div>
      )}

      {calc.data && (
        <div className="flex flex-col gap-3 border-t pt-3">
          <div className="flex items-center justify-between text-xs">
            <span className="text-muted-foreground">{calc.data.implied_metric_name}</span>
            <span className="font-semibold tabular-nums">
              {calc.data.implied_metric_value != null
                ? `${calc.data.implied_metric_value.toFixed(2)}${calc.data.implied_metric_unit}`
                : '—'}
            </span>
          </div>

          <div role="group" aria-label="情景目标价" className="grid grid-cols-3 gap-2">
            {calc.data.scenarios.map((s) => (
              <div key={s.case} className="rounded-md border bg-neutral-50/70 p-2.5 text-center">
                <div className="text-[11px] text-muted-foreground">
                  {s.label} ({s.assumption.toFixed(calc.data.method === 'pb' ? 2 : 1)}
                  {s.assumption_unit})
                </div>
                <div className="mt-0.5 text-base font-semibold tabular-nums">{price(s.target_price)}</div>
                <div className={cn('text-[11px] font-medium tabular-nums', changeColor(s.upside_pct))}>
                  {percent(s.upside_pct)}
                </div>
              </div>
            ))}
          </div>

          {calc.data.sensitivity.length > 0 && (
            <div>
              <div className="mb-1 text-[11px] font-medium text-muted-foreground">
                敏感性矩阵（{calc.data.sensitivity_row_axis} × {calc.data.sensitivity_col_axis}）
              </div>
              <table className="w-full border-collapse text-[11px] tabular-nums">
                <thead>
                  <tr className="border-b text-muted-foreground">
                    <th className="py-1 pr-2 text-left font-medium">{calc.data.sensitivity_row_axis}</th>
                    <th className="py-1 px-2 text-right font-medium">悲观</th>
                    <th className="py-1 px-2 text-right font-medium">基准</th>
                    <th className="py-1 pl-2 text-right font-medium">乐观</th>
                  </tr>
                </thead>
                <tbody>
                  {calc.data.sensitivity.map((sr) => (
                    <tr key={sr.row_label} className="border-b last:border-b-0">
                      <td className="py-1 pr-2 text-left">{sr.row_label}</td>
                      <td className="py-1 px-2 text-right">{price(sr.bear_price)}</td>
                      <td className="py-1 px-2 text-right font-medium">{price(sr.base_price)}</td>
                      <td className="py-1 pl-2 text-right">{price(sr.bull_price)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          <p className="text-[11px] text-muted-foreground">{calc.data.stateless_notice}</p>
        </div>
      )}
    </section>
  )
}
