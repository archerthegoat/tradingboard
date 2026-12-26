import { ArrowRight, ChevronDown, ExternalLink, Newspaper } from 'lucide-react'
import { useMemo, useState } from 'react'
import { Link } from 'react-router'
import type { BreadthScreen, MarketCard, MarketScreen, RotationPullbacksScreen } from '@/api/queries'
import { ModuleCard } from '@/components/ModuleCard'
import { OpticalOdometer, SmoothDisclosure } from '@/components/motion'
import { StatusBadge, type StatusBadgeTone } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { cn } from '@/lib/utils'
import { fmtFixed, fmtSignedPct, isNum } from '@/pages/market/marketFormat'
import {
  formatPillarLabel,
  type RadarMacroCatalyst,
  type RadarResolvedMarketVerdict,
  safeExternalUrl,
} from './radarContracts'

function provenanceBadge(raw: string | null | undefined): { label: string; tone: StatusBadgeTone } {
  const s = (raw ?? 'fact').trim().toLowerCase()
  if (s === 'attribution_hypothesis') return { label: '归因假设', tone: 'warn' }
  if (s === 'mixed') return { label: '事实+归因', tone: 'info' }
  return { label: '事实', tone: 'neutral' }
}

const WEEKDAY_ZH = ['周日', '周一', '周二', '周三', '周四', '周五', '周六'] as const

const SOURCE_NAME_MAP: Record<string, string> = {
  'macro calendar': '美东日程',
  'longbridge calendar': '长桥日程',
  '美东宏观日程': '美东日程',
  '长桥宏观日程': '长桥日程',
}

function localizeSourceName(raw: string | null | undefined): string {
  const cleaned = (raw ?? '').trim()
  if (!cleaned) return '宏观电报'
  const mapped = SOURCE_NAME_MAP[cleaned.toLowerCase()]
  if (mapped) return mapped
  return cleaned.replace(/\bcalendar\b/gi, '日程').trim()
}

function resolveCalendarBadge(cat: RadarMacroCatalyst): { tone: StatusBadgeTone } | null {
  const tagsLower = (cat.tags ?? []).map((t) => t.trim().toLowerCase())
  const srcLower = (cat.source_name ?? '').trim().toLowerCase()
  const isCalendar =
    srcLower === 'macro calendar' ||
    srcLower === 'longbridge calendar' ||
    srcLower === '美东日程' ||
    srcLower === '长桥日程' ||
    srcLower === '美东宏观日程' ||
    srcLower === '长桥宏观日程' ||
    tagsLower.includes('calendar')
  if (!isCalendar) return null
  if (tagsLower.includes('within_72h')) return { tone: 'info' }
  if (tagsLower.includes('upcoming')) return { tone: 'neutral' }
  return { tone: 'info' }
}

/**
 * Formats an event/wire timestamp into prominent `MM/DD 周X · HH:mm` (Asia/Shanghai) or `MM/DD 周X` for date-only values.
 */
function formatLocalizedEventSchedule(raw: string | null | undefined): string {
  if (!raw || !raw.trim()) return ''
  const clean = raw.trim()
  const dateOnly = /^(\d{4})-(\d{2})-(\d{2})$/.exec(clean)
  if (dateOnly) {
    const dt = new Date(Date.UTC(Number(dateOnly[1]), Number(dateOnly[2]) - 1, Number(dateOnly[3])))
    const wk = WEEKDAY_ZH[dt.getUTCDay()] ?? ''
    return `${dateOnly[2]}/${dateOnly[3]} ${wk}`
  }
  const dt = new Date(clean)
  if (Number.isNaN(dt.getTime())) {
    return clean.slice(5, 16).replace('T', ' ')
  }
  try {
    const parts = new Intl.DateTimeFormat('zh-CN', {
      timeZone: 'Asia/Shanghai',
      month: '2-digit',
      day: '2-digit',
      weekday: 'short',
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
    }).formatToParts(dt)
    const get = (t: string) => parts.find((p) => p.type === t)?.value ?? ''
    const month = get('month')
    const day = get('day')
    const weekday = get('weekday').replace('星期', '周')
    const hour = get('hour')
    const minute = get('minute')
    if (month && day && hour && minute) {
      return `${month}/${day}${weekday ? ` ${weekday}` : ''} · ${hour}:${minute}`
    }
  } catch {
    // Fallback to UTC/ISO slice in environments lacking timezone data.
  }
  const wk = WEEKDAY_ZH[dt.getUTCDay()] ?? ''
  return `${String(dt.getUTCMonth() + 1).padStart(2, '0')}/${String(dt.getUTCDate()).padStart(2, '0')} ${wk} · ${String(dt.getUTCHours()).padStart(2, '0')}:${String(dt.getUTCMinutes()).padStart(2, '0')}`
}

function normalizeNegZero(text: string): string {
  return text.replace(/^-(0+(?:\.0+)?)(?=\s*(?:%|pp)?$)/i, '$1')
}

function fmtLevel(v: number | null): string {
  if (v == null) return '—'
  if (Math.abs(v) >= 1000) return normalizeNegZero(v.toLocaleString('en-US', { minimumFractionDigits: 1, maximumFractionDigits: 1 }))
  return normalizeNegZero(fmtFixed(v, 2))
}

function extractFxGoldPulse(market: MarketScreen | null | undefined) {
  const cards = new Map<string, MarketCard>()
  for (const g of market?.groups ?? []) {
    for (const c of g.cards ?? []) cards.set(c.key, c)
  }
  const col = market?.collateral_state
  const jpy = market?.fed_pivots_and_carry?.jpy_carry_alert
  const dxy = cards.get('DXY')
  const goldSpot = cards.get('GOLD')
  const gold = goldSpot ?? cards.get('GLD')
  const usdjpy = cards.get('USDJPY')
  return [
    {
      key: 'dxy',
      label: 'DXY 美元',
      val: isNum(dxy?.value) ? dxy.value : null,
      delta5d: isNum(dxy?.change_1w) ? dxy.change_1w : isNum(col?.dxy_5d_pct) ? col.dxy_5d_pct : null,
      tone: (v: number | null, d: number | null) =>
        d != null && d >= 1.5 ? 'text-warn' : d != null && d <= -1.5 ? 'text-pos' : v == null ? 'text-muted' : 'text-secondary',
    },
    {
      key: 'gold',
      label: goldSpot ? '现货黄金 XAU' : '黄金 ETF (GLD)',
      val: isNum(gold?.value) ? gold.value : null,
      delta5d: isNum(gold?.change_1w) ? gold.change_1w : isNum(col?.gld_5d_pct) ? col.gld_5d_pct : null,
      tone: (_v: number | null, d: number | null) =>
        d == null ? 'text-muted' : d > 0 ? 'text-pos' : d < 0 ? 'text-neg' : 'text-secondary',
    },
    {
      key: 'usdjpy',
      label: 'USD/JPY',
      val: isNum(usdjpy?.value) ? usdjpy.value : isNum(jpy?.usdjpy_now) ? jpy.usdjpy_now : null,
      delta5d: isNum(usdjpy?.change_1w) ? usdjpy.change_1w : isNum(jpy?.usdjpy_5d_pct) ? jpy.usdjpy_5d_pct : null,
      tone: (_v: number | null, d: number | null) => (d == null ? 'text-muted' : d <= -2 ? 'text-neg' : 'text-secondary'),
    },
  ]
}

const DEFAULT_CATALYST_COUNT = 6

function cleanText(raw: string | null | undefined): string | null {
  if (typeof raw !== 'string') return null
  const trimmed = raw.trim()
  return trimmed.length > 0 ? trimmed : null
}

/**
 * Row 2 Left (7/12): 宏观重要日程与电报 (Top 6 by default + expand toggle) +
 * SmoothDisclosure English original + inline monospace `前值 / 预期 / 公布值` + compact `广度 · 外汇黄金 · 轮动` footer.
 * Legacy `four_pillars` (`4/4 警戒`) footer removed in v18.
 */
export function RadarMacroCatalystsPanel({
  market = null,
  breadth = null,
  rotationPullbacks = null,
  macroCatalysts = [],
}: {
  marketVerdict?: RadarResolvedMarketVerdict | null
  market?: MarketScreen | null
  breadth?: BreadthScreen | null
  rotationPullbacks?: RotationPullbacksScreen | null
  macroCatalysts?: readonly RadarMacroCatalyst[]
}) {
  const { openQuickFact } = useQuickFact()
  const [expandedId, setExpandedId] = useState<number | null>(null)
  const [showAllCatalysts, setShowAllCatalysts] = useState(false)

  const fxGoldItems = useMemo(() => extractFxGoldPulse(market), [market])
  const ma50 = isNum(breadth?.internal?.above_ma50_pct) ? breadth!.internal.above_ma50_pct! : null
  const ma200 = isNum(breadth?.internal?.above_ma200_pct) ? breadth!.internal.above_ma200_pct! : null
  const breadthStateLabel =
    breadth && breadth.breadth_state !== 'unknown' && breadth.breadth_state_label_zh?.trim()
      ? breadth.breadth_state_label_zh.trim()
      : null
  const breadthTone: StatusBadgeTone =
    breadth?.breadth_state_tone === 'pos' ||
    breadth?.breadth_state_tone === 'warn' ||
    breadth?.breadth_state_tone === 'neg'
      ? breadth.breadth_state_tone
      : 'neutral'

  const pullbackCounts = useMemo(() => {
    if (!rotationPullbacks) return null
    const candidates = rotationPullbacks.candidates ?? []
    return {
      targetSectorCount: rotationPullbacks.target_sectors?.length ?? 0,
      healthyCount: candidates.length,
      leaderDryUpCount: candidates.filter((c) => c.tier === 'leader' && c.volume_contraction === 'dry_up').length,
      overextendedCount: rotationPullbacks.overextended_leaders?.length ?? 0,
    }
  }, [rotationPullbacks])

  const targetSectorTitle = useMemo(() => {
    const items = (rotationPullbacks?.target_sectors ?? [])
      .map((t) => {
        const sym = t.symbol?.trim().toUpperCase()
        if (!sym) return ''
        const grp = t.group === 'themes' ? '主题' : t.group === 'xl' ? '标准' : ''
        return grp ? `${sym}(${grp})` : sym
      })
      .filter(Boolean)
    return items.length > 0 ? `目标板块与主题：${items.join(' · ')}` : undefined
  }, [rotationPullbacks?.target_sectors])

  const allMacroCatalysts = useMemo(() => {
    const macroOnly = macroCatalysts.filter((c) => c.scope === 'macro')
    return macroOnly.length > 0 ? macroOnly : macroCatalysts
  }, [macroCatalysts])
  const hiddenCatalystCount = Math.max(0, allMacroCatalysts.length - DEFAULT_CATALYST_COUNT)
  const topCatalysts = useMemo(
    () => (showAllCatalysts ? allMacroCatalysts : allMacroCatalysts.slice(0, DEFAULT_CATALYST_COUNT)),
    [allMacroCatalysts, showAllCatalysts],
  )

  return (
    <ModuleCard
      moduleId="radar:macro-catalysts"
      kind="macro_catalysts"
      title="宏观重要日程与电报"
      subtitle={
        <span className="inline-flex items-center gap-1.5 font-mono text-xs text-muted tabular-nums">
          <Newspaper className="h-3.5 w-3.5 shrink-0 text-info" aria-hidden="true" />
          <span>{topCatalysts.length > 0 ? `(${macroCatalysts.length})` : ''}</span>
        </span>
      }
      route="/radar"
      getContext={() => ({
        count: macroCatalysts.length,
        top_titles: topCatalysts
          .slice(0, 3)
          .map((c) => c.title)
          .join(' | '),
      })}
      testId="radar-macro-catalysts-card"
      bodyClassName="flex flex-col gap-4 p-4 sm:p-5"
    >
      {/* Tier 2 Porcelain Reading Well: Schedule & News Wire Rows */}
      <div
        aria-label="宏观重要日程与电报"
        data-testid="radar-macro-catalysts"
        className="tb-porcelain overflow-hidden"
      >
        {topCatalysts.length === 0 ? (
          <div className="px-4 py-6 text-center text-xs text-muted">近 72 小时暂无高优宏观催化</div>
        ) : (
          <ul className="divide-y divide-border">
            {topCatalysts.map((cat) => {
              const prov = provenanceBadge(cat.provenance)
              const calendarBadge = resolveCalendarBadge(cat)
              const pillarLabel = formatPillarLabel(cat.pillar)
              const extUrl = safeExternalUrl(cat.source_url)
              const sym = cat.symbol?.trim().toUpperCase()
              const prev = cleanText(cat.previous)
              const est = cleanText(cat.estimate)
              const act = cleanText(cat.actual)
              const hasMetrics = prev != null || est != null || act != null
              const titleEn = cleanText(cat.title_en)
              const summaryEn = cleanText(cat.summary_en)
              const summaryZh = cleanText(cat.summary)
              const showTitleEn = titleEn != null && titleEn !== cat.title.trim()
              const showSummaryEn = summaryEn != null && summaryEn !== summaryZh
              const hasDisclosureBody =
                showTitleEn || showSummaryEn || (summaryZh != null && !calendarBadge) || extUrl != null
              const isOpen = expandedId === cat.id
              const sourceLabel = localizeSourceName(cat.source_name)
              const scheduleChip = formatLocalizedEventSchedule(cat.published_at)

              return (
                <li
                  key={cat.id}
                  data-testid={`macro-wire-row-${cat.id}`}
                  className="tb-editorial-row px-4 py-3 text-xs transition-colors hover:bg-hover/65"
                >
                  <div className="flex flex-col gap-1.5">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex min-w-0 flex-1 flex-wrap items-center gap-2">
                        {scheduleChip && (
                          <span
                            data-testid={`macro-wire-time-${cat.id}`}
                            className="inline-flex shrink-0 items-center rounded border border-border-strong bg-elevated px-2 py-0.5 font-mono text-xs font-medium text-primary tabular-nums"
                          >
                            {scheduleChip}
                          </span>
                        )}
                        <StatusBadge tone={calendarBadge ? calendarBadge.tone : prov.tone}>
                          {calendarBadge ? '宏观日历' : prov.label}
                        </StatusBadge>
                        {pillarLabel && <span className="text-muted">{pillarLabel}</span>}
                        {sym && (
                          <button
                            type="button"
                            onClick={() => openQuickFact(sym)}
                            aria-label={`打开 ${sym} 标的速览`}
                            className="font-mono font-semibold text-info hover:underline"
                          >
                            {sym}
                          </button>
                        )}
                      </div>
                      <div className="flex shrink-0 items-center gap-2">
                        <span className="text-xs text-muted">{sourceLabel}</span>
                        {extUrl && (
                          <a
                            href={extUrl}
                            target="_blank"
                            rel="noopener noreferrer"
                            aria-label={`打开原文 ${cat.title}`}
                            className="shrink-0 text-info transition-colors hover:text-primary"
                          >
                            <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
                          </a>
                        )}
                      </div>
                    </div>

                    <button
                      type="button"
                      aria-expanded={hasDisclosureBody ? isOpen : undefined}
                      onClick={() => {
                        if (!hasDisclosureBody) return
                        setExpandedId((curr) => (curr === cat.id ? null : cat.id))
                      }}
                      className={cn(
                        'flex w-full items-start justify-between gap-2 text-left',
                        hasDisclosureBody ? 'cursor-pointer' : 'cursor-default',
                      )}
                    >
                      <span className="line-clamp-2 min-w-0 flex-1 font-medium leading-snug text-primary" title={cat.title}>
                        {cat.title}
                      </span>
                      {hasDisclosureBody && (
                        <ChevronDown
                          className={cn(
                            'mt-0.5 h-3.5 w-3.5 shrink-0 text-muted transition-transform duration-200',
                            isOpen && 'rotate-180 text-info',
                          )}
                          aria-hidden="true"
                        />
                      )}
                    </button>

                    {calendarBadge && summaryZh && (
                      <p className="line-clamp-1 text-xs text-secondary" title={summaryZh}>{summaryZh}</p>
                    )}

                    {hasMetrics && (
                      <div
                        data-testid={`macro-wire-metrics-${cat.id}`}
                        className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-md border border-border bg-elevated/90 px-2.5 py-1 font-mono text-xs tabular-nums"
                      >
                        <span className="text-secondary">
                          前值 <strong className="font-semibold text-primary">{prev ?? '—'}</strong>
                        </span>
                        <span aria-hidden="true" className="text-border-strong">·</span>
                        <span className="text-secondary">
                          预期 <strong className="font-semibold text-primary">{est ?? '—'}</strong>
                        </span>
                        <span aria-hidden="true" className="text-border-strong">·</span>
                        <span className="text-secondary">
                          公布值{' '}
                          <strong className={cn('font-semibold', act != null ? 'text-info' : 'text-muted')}>
                            {act ?? '—'}
                          </strong>
                        </span>
                      </div>
                    )}

                    {hasDisclosureBody && (
                      <SmoothDisclosure open={isOpen}>
                        <div className="mt-2 space-y-2 rounded-lg border border-border bg-elevated/85 px-3 py-2.5 text-xs leading-relaxed">
                          {summaryZh && !calendarBadge && (
                            <p className="text-secondary">{summaryZh}</p>
                          )}
                          {(showTitleEn || showSummaryEn) && (
                            <div
                              data-testid={`macro-wire-en-${cat.id}`}
                              className={cn('space-y-1', summaryZh && !calendarBadge && 'border-t border-border pt-2')}
                            >
                              <div className="flex items-center gap-1.5 text-xs text-muted">
                                <span className="rounded border border-border bg-surface px-1.5 py-0.5 font-mono text-xs text-secondary">
                                  EN 原文
                                </span>
                              </div>
                              {showTitleEn && <p className="font-medium text-secondary">{titleEn}</p>}
                              {showSummaryEn && <p className="text-muted">{summaryEn}</p>}
                            </div>
                          )}
                          {extUrl && (
                            <div className="pt-0.5">
                              <a
                                href={extUrl}
                                target="_blank"
                                rel="noopener noreferrer"
                                className="inline-flex items-center gap-1 font-medium text-info hover:text-primary hover:underline"
                              >
                                <span>查看安全来源原文</span>
                                <ExternalLink className="h-3 w-3" aria-hidden="true" />
                              </a>
                            </div>
                          )}
                        </div>
                      </SmoothDisclosure>
                    )}
                  </div>
                </li>
              )
            })}
          </ul>
        )}
        {hiddenCatalystCount > 0 && (
          <div className="border-t border-border bg-elevated/40 px-4 py-2 text-center">
            <button
              type="button"
              data-testid="macro-catalysts-expand-toggle"
              aria-expanded={showAllCatalysts}
              onClick={() => setShowAllCatalysts((prev) => !prev)}
              className="inline-flex items-center gap-1 rounded-md px-2.5 py-1 text-xs font-medium text-info transition-colors hover:bg-hover hover:text-primary"
            >
              <span>{showAllCatalysts ? '收起' : `展开更多 (${hiddenCatalystCount})`}</span>
              <ChevronDown
                className={cn('h-3.5 w-3.5 transition-transform', showAllCatalysts && 'rotate-180')}
                aria-hidden="true"
              />
            </button>
          </div>
        )}
      </div>

      {/* Compact 标普广度 · 外汇黄金 · 轮动回调 Footer (legacy four_pillars removed in v18) */}
      <div className="tb-porcelain flex flex-col gap-2.5 px-4 py-3 text-xs tabular-nums">
        <div
          data-testid="war-room-breadth-summary"
          className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1.5"
        >
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <span className="font-medium text-muted">标普广度</span>
            <span className="text-secondary">
              50MA{' '}
              <strong className="font-mono font-semibold text-primary">
                <OpticalOdometer value={ma50 != null ? `${ma50.toFixed(1)}%` : '—'} />
              </strong>
            </span>
            <span className="text-secondary">
              200MA{' '}
              <strong className="font-mono font-semibold text-primary">
                <OpticalOdometer value={ma200 != null ? `${ma200.toFixed(1)}%` : '—'} />
              </strong>
            </span>
            {breadthStateLabel ? (
              <StatusBadge tone={breadthTone}>{breadthStateLabel}</StatusBadge>
            ) : (
              <span className="text-muted">状态暂缺</span>
            )}
          </div>
          <Link to="/market?tab=sectors" className="inline-flex shrink-0 items-center gap-1 font-medium text-info hover:text-primary">
            <span>广度与板块</span>
            <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
          </Link>
        </div>

        <div
          data-testid="war-room-fx-gold-pulse"
          className="flex flex-wrap items-center gap-x-4 gap-y-1 border-t border-border pt-2"
        >
          {fxGoldItems.map((item) => (
            <span key={item.key} className="inline-flex items-baseline gap-1.5">
              <span className="text-muted">{item.label}</span>
              <OpticalOdometer value={fmtLevel(item.val)} className="font-mono font-semibold text-primary" />
              <span className={cn('font-mono text-xs', item.tone(item.val, item.delta5d))}>
                5D {normalizeNegZero(fmtSignedPct(item.delta5d, 2))}
              </span>
            </span>
          ))}
        </div>

        <div
          data-testid="war-room-rotation-pullbacks-line"
          title={targetSectorTitle}
          className="flex flex-wrap items-center justify-between gap-2 border-t border-border pt-2"
        >
          {pullbackCounts ? (
            <span className="text-secondary">
              轮动回调：目标板块 <strong className="font-mono font-semibold text-primary">{pullbackCounts.targetSectorCount}</strong>
              {' · '}健康回调 <strong className="font-mono font-semibold text-primary">{pullbackCounts.healthyCount}</strong>
              （龙头缩量 <strong className="font-mono font-semibold text-pos">{pullbackCounts.leaderDryUpCount}</strong>）· 过热{' '}
              <strong className="font-mono font-semibold text-warn">{pullbackCounts.overextendedCount}</strong>
            </span>
          ) : (
            <span className="text-muted">轮动回调：扫描数据暂缺</span>
          )}
          <Link
            to="/market?tab=sectors&view=pullbacks"
            className="inline-flex shrink-0 items-center gap-1 font-medium text-info hover:text-primary"
          >
            <span>查看扫描</span>
            <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
          </Link>
        </div>
      </div>
    </ModuleCard>
  )
}
