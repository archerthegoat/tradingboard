import { ArrowRight } from 'lucide-react'
import { useMemo, useState } from 'react'
import { Link } from 'react-router'
import type {
  ExpectedRangeHorizonModel,
  MarketScreen,
  SymbolExpectedRangeModel,
} from '@/api/queries'
import type { components } from '@/api/schema'
import { GraduatedRangeRuler, OpticalOdometer } from '@/components/motion'
import { Segmented, StatusBadge, type StatusBadgeTone } from '@/components/Primitives'
import { cn } from '@/lib/utils'
import { fmtSignedPct, isNum } from '@/pages/market/marketFormat'

type VolatilityScreenModel = components['schemas']['VolatilityScreen']
type GexRegime = components['schemas']['GexSlot']['regime']

const GEX_REGIME_STYLE: Record<GexRegime, { short: string; tone: StatusBadgeTone; bandCls: string }> = {
  positive_dampening: {
    short: '正Gamma压波',
    tone: 'pos',
    bandCls: 'bg-pos/35 border-pos/65',
  },
  negative_amplifying: {
    short: '负Gamma放波',
    tone: 'neg',
    bandCls: 'bg-neg/35 border-neg/65',
  },
  neutral: {
    short: 'Gamma Flip 临界',
    tone: 'warn',
    bandCls: 'bg-warn/35 border-warn/65',
  },
  unavailable: {
    short: '暂不可用',
    tone: 'neutral',
    bandCls: 'bg-info/25 border-info/50',
  },
}

const RANGE_SYMBOLS = ['SPX', 'SPY', 'QQQ'] as const

const RANGE_HORIZON_OPTIONS = [
  { value: '1', label: '1D' },
  { value: '5', label: '5D' },
] as const

function fmtRangePrice(v: number | null | undefined, symbol: string): string {
  if (!isNum(v)) return '—'
  const digits = symbol === 'SPX' ? 0 : 2
  return v.toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits })
}

function fmtSignedBn(val: number | null | undefined): string {
  if (!isNum(val)) return '—'
  return `${val > 0 ? '+' : ''}${val.toFixed(2)}B`
}

function buildRangeCalibrationTooltip(
  symbol: string,
  horizon: ExpectedRangeHorizonModel,
): string {
  const parts: string[] = [
    `${symbol} ${horizon.horizon_days}D`,
    `纯 IV ±1σ ${fmtRangePrice(horizon.raw_1sigma.low, symbol)}–${fmtRangePrice(horizon.raw_1sigma.high, symbol)}`,
  ]
  if (horizon.gex_band_68) {
    parts.push(`GEX 校准 68% ${fmtRangePrice(horizon.gex_band_68.low, symbol)}–${fmtRangePrice(horizon.gex_band_68.high, symbol)}`)
  }
  if (horizon.gex_tail_90) {
    parts.push(`90% 尾部带 ${fmtRangePrice(horizon.gex_tail_90.low, symbol)}–${fmtRangePrice(horizon.gex_tail_90.high, symbol)}`)
  }
  if (horizon.calibrated) {
    if (isNum(horizon.hist_in_1sigma_pct)) {
      parts.push(`1σ 落带率 ${horizon.hist_in_1sigma_pct.toFixed(1)}%`)
    }
    parts.push(`n=${horizon.regime_obs_count}`)
    if (isNum(horizon.z_p68) || isNum(horizon.z_p90)) {
      parts.push(`z_p68 ${isNum(horizon.z_p68) ? horizon.z_p68.toFixed(2) : '—'} · z_p90 ${isNum(horizon.z_p90) ? horizon.z_p90.toFixed(2) : '—'}`)
    }
  } else {
    parts.push(`n=${horizon.regime_obs_count}`)
    parts.push(horizon.calibration_note ?? '样本不足，仅展示纯 IV ±1σ')
  }
  return parts.join(' · ')
}

function RangeMiniBar({
  symbol,
  close,
  horizon,
  gexRegime,
  anchors,
}: {
  symbol: string
  close: number
  horizon: ExpectedRangeHorizonModel | undefined
  gexRegime: GexRegime
  anchors?: SymbolExpectedRangeModel['anchors']
}) {
  if (!horizon) {
    return <span className="font-mono text-muted">—</span>
  }
  const activeBand = horizon.gex_band_68 ?? horizon.raw_1sigma
  const rawBand = horizon.raw_1sigma
  const tailBand = horizon.gex_tail_90 ?? null
  const lo = Math.min(close, activeBand.low, rawBand.low, tailBand?.low ?? close)
  const hi = Math.max(close, activeBand.high, rawBand.high, tailBand?.high ?? close)
  const style = GEX_REGIME_STYLE[gexRegime] ?? GEX_REGIME_STYLE.unavailable
  const ema20 = isNum(anchors?.ema20) ? anchors!.ema20! : null
  const ma200 = isNum(anchors?.ma200) ? anchors!.ma200! : null
  const calibrationTitle = buildRangeCalibrationTooltip(symbol, horizon)

  return (
    <div className="flex flex-col gap-1.5 tabular-nums">
      <GraduatedRangeRuler
        low={lo}
        high={hi}
        bandLow={activeBand.low}
        bandHigh={activeBand.high}
        tailLow={tailBand?.low ?? null}
        tailHigh={tailBand?.high ?? null}
        spot={close}
        bandClassName={style.bandCls}
        ema20={ema20}
        ma200={ma200}
        title={calibrationTitle}
        leftLabel={`${fmtRangePrice(activeBand.low, symbol)}–${fmtRangePrice(activeBand.high, symbol)}`}
        rightLabel={<OpticalOdometer value={`±${(activeBand.width_pct / 2).toFixed(2)}%`} />}
      />
      {(ema20 != null || ma200 != null) && (
        <div className="flex flex-wrap items-center gap-x-3 gap-y-0.5 font-mono text-xs text-muted/85">
          {ema20 != null && <span>EMA20 {fmtRangePrice(ema20, symbol)}</span>}
          {ma200 != null && <span>200MA {fmtRangePrice(ma200, symbol)}</span>}
        </div>
      )}
    </div>
  )
}

/**
 * SPX GEX/DIX regime header plus 1D/5D expected dispersion rulers for SPX, SPY, and QQQ.
 * Calibration statistics live strictly in hover tooltips to keep the cockpit quiet and legible.
 */
export function RadarExpectedRangesSection({
  volatility = null,
  market = null,
  onSelectSymbol,
}: {
  volatility?: VolatilityScreenModel | null
  market?: MarketScreen | null
  onSelectSymbol: (symbol: string) => void
}) {
  const [rangeHorizon, setRangeHorizon] = useState<1 | 5>(1)

  const volGex = volatility?.gex
  const mktGex = market?.spx_gex
  const hasVolGex = Boolean(volGex?.available) && isNum(volGex?.value)
  const hasMktGex = Boolean(mktGex?.available) && isNum(mktGex?.value_bn)
  const gexValueBn = hasVolGex ? volGex!.value! : hasMktGex ? mktGex!.value_bn! : null
  const gexRegime: GexRegime = hasVolGex
    ? volGex!.regime
    : hasMktGex
      ? mktGex!.regime
      : 'unavailable'
  const gexPct1y = hasVolGex && isNum(volGex?.pct_1y)
    ? volGex!.pct_1y!
    : hasMktGex && isNum(mktGex?.pct_1y)
      ? mktGex!.pct_1y!
      : null
  const dixPct = isNum(volGex?.dix_pct)
    ? volGex!.dix_pct!
    : isNum(mktGex?.dix_pct)
      ? mktGex!.dix_pct!
      : null
  const dixPct1y = isNum(volGex?.dix_pct_1y) ? volGex!.dix_pct_1y! : null
  const gexStyle = GEX_REGIME_STYLE[gexRegime] ?? GEX_REGIME_STYLE.unavailable

  const rangeRows = useMemo<SymbolExpectedRangeModel[]>(() => {
    const bySym = new Map<string, SymbolExpectedRangeModel>()
    for (const item of volatility?.expected_ranges?.symbols ?? []) {
      const sym = item.symbol.trim().toUpperCase()
      if ((RANGE_SYMBOLS as readonly string[]).includes(sym)) {
        bySym.set(sym, item)
      }
    }
    return RANGE_SYMBOLS
      .map((sym) => bySym.get(sym))
      .filter((it): it is SymbolExpectedRangeModel => Boolean(it))
  }, [volatility?.expected_ranges?.symbols])

  return (
    <div
      data-testid="war-room-gex-expected-ranges"
      className="flex flex-col gap-3"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2.5">
          <h3 className="text-xs font-medium uppercase tracking-[0.08em] text-muted">
            Gamma 与预期波动区间
          </h3>
          <StatusBadge tone={gexStyle.tone}>{gexStyle.short}</StatusBadge>
        </div>
        <div className="flex items-center gap-3">
          <div data-testid="war-room-range-horizon-toggle">
            <Segmented<'1' | '5'>
              ariaLabel="预期波动区间周期切换"
              value={String(rangeHorizon) as '1' | '5'}
              options={RANGE_HORIZON_OPTIONS}
              onChange={(next) => setRangeHorizon(next === '5' ? 5 : 1)}
              size="xs"
              className="font-mono"
            />
          </div>
          <Link
            to="/market?tab=volatility"
            className="inline-flex items-center gap-1 text-xs font-medium text-info transition-colors hover:text-primary"
          >
            <span>波动详情</span>
            <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
          </Link>
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-x-5 gap-y-1 font-mono text-xs tabular-nums">
        <span className="text-secondary">
          SPX GEX{' '}
          <strong className="font-semibold text-primary">
            <OpticalOdometer value={fmtSignedBn(gexValueBn)} />
          </strong>
          {gexPct1y != null && (
            <span className="ml-1.5 text-muted/85">1Y P{Math.round(gexPct1y)}</span>
          )}
        </span>
        <span className="text-secondary">
          DIX{' '}
          <strong className="font-semibold text-primary">
            <OpticalOdometer value={dixPct != null ? `${dixPct.toFixed(1)}%` : '—'} />
          </strong>
          {dixPct1y != null && (
            <span className="ml-1.5 text-muted/85">1Y P{Math.round(dixPct1y)}</span>
          )}
        </span>
      </div>

      {rangeRows.length > 0 ? (
        <div className="divide-y divide-white/[0.06] border-t border-white/[0.06]">
          <div className="grid grid-cols-[56px_1fr_36px] gap-3 py-1.5 text-xs text-muted">
            <span>标的</span>
            <span>{rangeHorizon}D 预期区间</span>
            <span className="text-right">昨日</span>
          </div>
          {rangeRows.map((item) => {
            const sym = item.symbol.trim().toUpperCase()
            const activeHorizon = item.horizons.find((h) => h.horizon_days === rangeHorizon)
            const prior = item.prior_1d_check
            const priorTitle = prior
              ? `${prior.prior_as_of} 实际 ${fmtSignedPct(prior.realized_return_pct, 2)} · 区间 ${fmtRangePrice(prior.band_low, sym)}–${fmtRangePrice(prior.band_high, sym)}`
              : undefined
            return (
              <div
                key={sym}
                data-testid={`expected-range-row-${sym}`}
                className="grid grid-cols-[56px_1fr_36px] items-center gap-3 py-2.5 tabular-nums"
              >
                <button
                  type="button"
                  onClick={() => onSelectSymbol(sym === 'SPX' ? 'SPY' : sym)}
                  className="text-left font-mono font-semibold text-primary transition-colors hover:text-info"
                >
                  {sym}
                </button>
                <RangeMiniBar
                  symbol={sym}
                  close={item.close}
                  horizon={activeHorizon}
                  gexRegime={item.gex_regime}
                  anchors={item.anchors}
                />
                <div className="flex justify-end" title={priorTitle}>
                  {!prior ? (
                    <span className="font-mono text-muted">—</span>
                  ) : prior.status === 'in_band' ? (
                    <span
                      aria-label={`${sym} 昨日落在校准带内`}
                      className="font-mono font-semibold text-pos"
                    >
                      ✓
                    </span>
                  ) : (
                    <span
                      aria-label={`${sym} 昨日${prior.status === 'upper_exceed' ? '向上' : '向下'}越界`}
                      className={cn(
                        'font-mono font-semibold',
                        prior.status === 'upper_exceed' ? 'text-warn' : 'text-neg',
                      )}
                    >
                      ✗
                    </span>
                  )}
                </div>
              </div>
            )
          })}
        </div>
      ) : (
        <div className="border-t border-white/[0.06] pt-2 text-xs text-muted">
          预期波动区间暂缺
        </div>
      )}
    </div>
  )
}
