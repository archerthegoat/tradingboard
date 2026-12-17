import { Check, Copy, ExternalLink } from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'
import type { ShadedZone } from '@/components/charts/chartPrimitives'
import { CHART_COLORS } from '@/components/charts/chartTheme'
import {
  type ChartPriceLine,
  type ChartSeriesConfig,
  LightweightChartWrapper,
} from '@/components/charts/LightweightChartWrapper'
import { MethodologyPopover, Section, Segmented, StatusBadge } from '@/components/Primitives'
import { changeColor, percent, price } from '@/lib/format'
import { cn } from '@/lib/utils'
import {
  type IndexStructure,
  isNum,
  type SpyQqqStructurePayload,
  zipPoints,
} from './marketFormat'

type IndexChoice = 'SPY' | 'QQQ'

function pctDistance(close: number | null, ref: number | null): number | null {
  if (!isNum(close) || !isNum(ref) || ref === 0) return null
  return ((close - ref) / ref) * 100
}

function formatKeyLevelsCopyText(struct: IndexStructure): string {
  const kl = struct.key_levels
  const parts = [
    `${struct.symbol}${struct.as_of ? ` (${struct.as_of})` : ''}`,
    `现价 ${price(kl.close)}`,
    `20DMA ${price(kl.sma20)}`,
    `50DMA ${price(kl.sma50)}`,
    `200DMA ${price(kl.sma200)}`,
    `52W高 ${price(kl.high_52w)}`,
    `52W低 ${price(kl.low_52w)}`,
  ]
  return parts.join(' | ')
}

export function SpyQqqStructureCard({
  structure,
}: {
  structure: SpyQqqStructurePayload | null | undefined
}) {
  const hasSpy = Boolean(structure?.spy && structure.spy.dates.length > 0)
  const hasQqq = Boolean(structure?.qqq && structure.qqq.dates.length > 0)
  const [choice, setChoice] = useState<IndexChoice>('SPY')
  const [copied, setCopied] = useState(false)
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null)

  useEffect(
    () => () => {
      if (timerRef.current !== null) clearTimeout(timerRef.current)
    },
    [],
  )

  const activeChoice: IndexChoice =
    choice === 'QQQ' && hasQqq ? 'QQQ' : hasSpy ? 'SPY' : 'QQQ'
  const active: IndexStructure | null =
    activeChoice === 'QQQ' ? (structure?.qqq ?? null) : (structure?.spy ?? null)

  const series = useMemo<ChartSeriesConfig[]>(() => {
    if (!active) return []
    const fmt = (v: number) => v.toFixed(2)
    const closePts = zipPoints(active.dates, active.closes)
    const sma20Pts = zipPoints(active.dates, active.sma20)
    const sma50Pts = zipPoints(active.dates, active.sma50)
    const sma200Pts = zipPoints(active.dates, active.sma200)
    return [
      ...(closePts.length > 0
        ? [
            {
              id: 'close',
              label: active.symbol,
              kind: 'line' as const,
              color: CHART_COLORS.primaryText,
              glow: true,
              lineWidth: 2 as const,
              data: closePts,
              formatValue: fmt,
            },
          ]
        : []),
      ...(sma20Pts.length > 0
        ? [
            {
              id: 'sma20',
              label: '20DMA',
              kind: 'line' as const,
              color: CHART_COLORS.info,
              lineWidth: 1 as const,
              data: sma20Pts,
              formatValue: fmt,
            },
          ]
        : []),
      ...(sma50Pts.length > 0
        ? [
            {
              id: 'sma50',
              label: '50DMA',
              kind: 'line' as const,
              color: CHART_COLORS.warn,
              lineStyle: 'dashed' as const,
              lineWidth: 1 as const,
              data: sma50Pts,
              formatValue: fmt,
            },
          ]
        : []),
      ...(sma200Pts.length > 0
        ? [
            {
              id: 'sma200',
              label: '200DMA',
              kind: 'line' as const,
              color: CHART_COLORS.neg,
              lineStyle: 'dashed' as const,
              lineWidth: 2 as const,
              data: sma200Pts,
              formatValue: fmt,
            },
          ]
        : []),
    ]
  }, [active])

  const zones = useMemo<ShadedZone[]>(() => {
    const spans = structure?.breadth_extreme_spans ?? []
    return spans
      .filter((s) => Boolean(s.start) && Boolean(s.end))
      .map((s) => ({
        key: `bext-${s.kind}-${s.start}`,
        start: s.start,
        end: s.end,
        fill: s.kind === 'overbought' ? 'rgba(244, 63, 94, 0.14)' : 'rgba(45, 212, 191, 0.14)',
        label: s.kind === 'overbought' ? '广度>80% 过热' : '广度<20% 抄底区',
        labelColor: s.kind === 'overbought' ? 'rgba(251, 113, 133, 0.90)' : 'rgba(45, 212, 191, 0.92)',
      }))
  }, [structure?.breadth_extreme_spans])

  const priceLines = useMemo<ChartPriceLine[]>(() => {
    if (!active) return []
    const lines: ChartPriceLine[] = []
    if (isNum(active.key_levels.high_52w)) {
      lines.push({
        price: active.key_levels.high_52w,
        color: CHART_COLORS.pos,
        title: `52W高 ${active.key_levels.high_52w.toFixed(2)}`,
        lineStyle: 'dotted',
      })
    }
    if (isNum(active.key_levels.low_52w)) {
      lines.push({
        price: active.key_levels.low_52w,
        color: CHART_COLORS.neg,
        title: `52W低 ${active.key_levels.low_52w.toFixed(2)}`,
        lineStyle: 'dotted',
      })
    }
    return lines
  }, [active])

  if (!active || (!hasSpy && !hasQqq)) return null

  const kl = active.key_levels
  const switcherOptions = [
    ...(hasSpy ? [{ value: 'SPY' as const, label: 'SPY' }] : []),
    ...(hasQqq ? [{ value: 'QQQ' as const, label: 'QQQ' }] : []),
  ]
  const tvUrl = `https://www.tradingview.com/chart/?symbol=${encodeURIComponent(active.symbol)}`

  const handleCopy = () => {
    const text = formatKeyLevelsCopyText(active)
    if (typeof navigator !== 'undefined' && navigator.clipboard?.writeText) {
      void navigator.clipboard.writeText(text).catch(() => undefined)
    }
    setCopied(true)
    if (timerRef.current !== null) clearTimeout(timerRef.current)
    timerRef.current = setTimeout(() => {
      timerRef.current = null
      setCopied(false)
    }, 1800)
  }

  const levels = [
    { key: 'sma20', label: '20DMA', val: kl.sma20, dist: pctDistance(kl.close, kl.sma20), accent: 'text-info' },
    { key: 'sma50', label: '50DMA', val: kl.sma50, dist: pctDistance(kl.close, kl.sma50), accent: 'text-warn' },
    { key: 'sma200', label: '200DMA', val: kl.sma200, dist: pctDistance(kl.close, kl.sma200), accent: 'text-neg' },
    { key: 'high52', label: '52W 高', val: kl.high_52w, dist: pctDistance(kl.close, kl.high_52w), accent: 'text-pos' },
    { key: 'low52', label: '52W 低', val: kl.low_52w, dist: pctDistance(kl.close, kl.low_52w), accent: 'text-secondary' },
  ] as const

  return (
    <Section
      ariaLabel="SPY 与 QQQ 自动结构分析图"
      title={`${active.symbol} 指数自动结构分析`}
      subtitle={`${active.label} · 20/50/200DMA 与广度极端温区叠加 · 截至 ${active.as_of ?? '—'}`}
      actions={
        <div className="flex flex-wrap items-center gap-2">
          {switcherOptions.length >= 2 && (
            <Segmented<IndexChoice>
              ariaLabel="结构图指数切换"
              value={activeChoice}
              options={switcherOptions}
              onChange={setChoice}
              size="xs"
            />
          )}
          <button
            type="button"
            onClick={handleCopy}
            className="inline-flex h-7 items-center gap-1.5 rounded-md border border-border-strong bg-canvas/85 px-2.5 text-xs font-medium text-primary transition-colors hover:bg-hover"
          >
            {copied ? (
              <>
                <Check className="h-3.5 w-3.5 text-pos" aria-hidden="true" />
                <span className="text-pos">已复制</span>
              </>
            ) : (
              <>
                <Copy className="h-3.5 w-3.5 text-secondary" aria-hidden="true" />
                <span>复制关键位</span>
              </>
            )}
          </button>
          <a
            href={tvUrl}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex h-7 items-center gap-1 rounded-md border border-sky-500/35 bg-sky-500/14 px-2.5 text-xs font-medium text-info transition-colors hover:bg-sky-500/24"
          >
            <span>在 TradingView 打开 ↗</span>
            <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
          </a>
          <MethodologyPopover
            label="口径"
            title="SPY / QQQ 结构均线与广度极端阴影口径"
            items={[
              {
                label: '自动结构均线',
                detail: '自动叠加 20 / 50 / 200 日简单移动均线与近 52 周高低参考线，距离百分比 = (现价 − 关键位) ÷ 关键位。',
              },
              {
                label: '广度极端背景温区',
                detail: '玫瑰红阴影标示 SP500 站上 20EMA 占比 >80% 过热区，青绿阴影标示 <20% 极冷超卖区，仅作客观结构参考。',
              },
            ]}
          />
        </div>
      }
      glass
    >
      <LightweightChartWrapper
        series={series}
        height={286}
        zones={zones}
        priceLines={priceLines}
        paneTitle={`${active.symbol} · 20/50/200DMA`}
        headerRight={
          <div className="flex flex-wrap items-center gap-2 text-xs tabular-nums">
            <StatusBadge tone="neg">红区 &gt;80% 过热</StatusBadge>
            <StatusBadge tone="pos">青区 &lt;20% 抄底</StatusBadge>
          </div>
        }
        emptyMessage={`暂无 ${active.symbol} 日线结构序列`}
        testId="spy-qqq-structure-chart"
      />

      <div
        role="region"
        aria-label="指数关键位"
        className="grid grid-cols-2 gap-2.5 sm:grid-cols-5"
      >
        {levels.map((lv) => (
          <article
            key={lv.key}
            aria-label={lv.label}
            className="flex flex-col gap-0.5 rounded-lg border border-border bg-canvas/85 px-3 py-2 text-xs tabular-nums"
          >
            <span className={cn('font-medium', lv.accent)}>{lv.label}</span>
            <span className="font-mono text-table font-semibold text-primary">{price(lv.val)}</span>
            <span className={cn('font-mono', changeColor(lv.dist))}>
              {lv.dist == null ? '—' : `现价 ${percent(lv.dist)}`}
            </span>
          </article>
        ))}
      </div>
    </Section>
  )
}
