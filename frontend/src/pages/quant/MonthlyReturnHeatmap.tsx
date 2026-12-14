import { Calendar } from 'lucide-react'
import { useMemo, useState } from 'react'
import type { TearsheetCalendarReturnRow } from '@/api/queries'
import { darkDivergingCellStyle } from '@/components/charts/chartTheme'
import { Segmented, type SegmentedOption } from '@/components/Primitives'
import { cn } from '@/lib/utils'
import { fmtFinitePct, fmtFinitePp, isFiniteNum } from './v4QuantFormat'

type HeatmapViewMode = 'strategy' | 'active'

const MONTH_LABELS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'] as const

const VIEW_OPTIONS: readonly SegmentedOption<HeatmapViewMode>[] = [
  { value: 'strategy', label: '策略月度收益 (%)' },
  { value: 'active', label: '相对 Bench B 超额 (pp)' },
]

function extractMonthValues(
  raw: Array<number | null> | Record<string, number | null> | null | undefined,
): Array<number | null> {
  if (!raw) return Array.from({ length: 12 }, () => null)
  if (Array.isArray(raw)) {
    return Array.from({ length: 12 }, (_, idx) => {
      const v = raw[idx]
      return isFiniteNum(v) ? v : null
    })
  }
  return Array.from({ length: 12 }, (_, idx) => {
    const m1 = String(idx + 1)
    const m2 = String(idx + 1).padStart(2, '0')
    const key = MONTH_LABELS[idx]!
    const candidate = raw[m1] ?? raw[m2] ?? raw[key] ?? raw[key.toLowerCase()]
    return isFiniteNum(candidate) ? candidate : null
  })
}

type HoveredMonthCell = {
  year: number
  monthIndex: number
  stratVal: number | null
  activeVal: number | null
  ytd: number | null
  benchYtd: number | null
  activeYtd: number | null
}

/**
 * Year × Month Calendar Return Heatmap (Strategy Stage B vs Active vs Benchmark B toggle)
 * with YTD, Bench B, and Active pp summary columns + live hover readout bar.
 */
export function MonthlyReturnHeatmap({
  rows,
  isPending,
}: {
  rows: readonly TearsheetCalendarReturnRow[] | undefined
  isPending?: boolean
}) {
  const [mode, setMode] = useState<HeatmapViewMode>('strategy')
  const [hovered, setHovered] = useState<HoveredMonthCell | null>(null)

  const sortedRows = useMemo(() => {
    if (!rows || rows.length === 0) return []
    return [...rows]
      .sort((a, b) => b.year - a.year)
      .map((r) => ({
        ...r,
        stratMonths: extractMonthValues(r.months),
        activeMonths: extractMonthValues(r.active_months),
      }))
  }, [rows])

  const summary = useMemo(() => {
    if (sortedRows.length === 0) return null
    let posMonths = 0
    let totalMonths = 0
    let posYears = 0
    let totalYears = 0
    for (const r of sortedRows) {
      const arr = mode === 'strategy' ? r.stratMonths : r.activeMonths
      for (const v of arr) {
        if (v != null) {
          totalMonths += 1
          if (v > 0) posMonths += 1
        }
      }
      const yrVal = mode === 'strategy' ? r.ytd_pct : r.active_ytd_pp
      if (isFiniteNum(yrVal)) {
        totalYears += 1
        if (yrVal > 0) posYears += 1
      }
    }
    return {
      posMonths,
      totalMonths,
      monthWinRate: totalMonths > 0 ? (posMonths / totalMonths) * 100 : null,
      posYears,
      totalYears,
    }
  }, [mode, sortedRows])

  if (isPending) {
    return (
      <section
        aria-label="月度收益日历热力图"
        className="flex flex-col gap-2 rounded-lg border border-border bg-surface p-3 text-xs"
      >
        <div className="flex items-center justify-between">
          <span className="font-semibold text-foreground">年度 × 月度收益日历矩阵</span>
          <span className="text-[11px] text-muted-foreground">加载中…</span>
        </div>
        <div className="h-56 animate-pulse rounded border border-border bg-inset" />
      </section>
    )
  }

  if (sortedRows.length === 0) {
    return (
      <section
        aria-label="月度收益日历热力图"
        className="flex flex-col gap-1.5 rounded-lg border border-dashed border-border-strong bg-surface p-4 text-xs text-muted-foreground"
      >
        <div className="flex items-center gap-1.5 font-semibold text-foreground">
          <Calendar className="h-4 w-4 text-info" aria-hidden="true" />
          <span>年度 × 月度收益日历矩阵</span>
        </div>
        <p>暂无月度日历收益拆解序列。</p>
      </section>
    )
  }

  return (
    <section
      aria-label="月度收益日历热力图"
      className="flex flex-col gap-2.5 rounded-lg border border-border bg-surface p-3 text-xs"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border pb-2">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="flex items-center gap-1.5 font-semibold text-foreground">
            <Calendar className="h-4 w-4 text-info" aria-hidden="true" />
            <span>年度 × 月度收益日历（Stage B）</span>
          </h3>
          {summary && summary.monthWinRate != null && (
            <span className="rounded border border-border bg-inset px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground tabular-nums">
              正收益月 {summary.posMonths}/{summary.totalMonths} ({summary.monthWinRate.toFixed(0)}%) · 正收益年{' '}
              {summary.posYears}/{summary.totalYears}
            </span>
          )}
        </div>
        <Segmented
          ariaLabel="月度日历收益口径"
          value={mode}
          options={VIEW_OPTIONS}
          onChange={setMode}
          size="xs"
        />
      </div>

      <div className="max-h-[340px] overflow-auto">
        <table className="w-full border-separate border-spacing-[2px] font-mono text-[10.5px] tabular-nums">
          <thead className="sticky top-0 z-10 bg-surface text-[10px] text-muted-foreground">
            <tr>
              <th className="sticky left-0 z-20 bg-surface px-1.5 py-1 text-left font-normal">年份</th>
              {MONTH_LABELS.map((m) => (
                <th key={m} className="px-1 py-1 text-center font-normal">
                  {m}
                </th>
              ))}
              <th className="px-1.5 py-1 text-right font-medium text-foreground">YTD</th>
              <th className="px-1.5 py-1 text-right font-normal">Bench B</th>
              <th className="px-1.5 py-1 text-right font-normal">Active</th>
            </tr>
          </thead>
          <tbody>
            {sortedRows.map((row) => {
              const displayMonths = mode === 'strategy' ? row.stratMonths : row.activeMonths
              const ytdStyle = darkDivergingCellStyle(row.ytd_pct, 24)
              return (
                <tr key={row.year}>
                  <th
                    scope="row"
                    className="sticky left-0 z-10 bg-surface px-1.5 py-1 text-left font-semibold text-foreground"
                  >
                    {row.year}
                  </th>
                  {displayMonths.map((val, mIdx) => {
                    const style = darkDivergingCellStyle(val, mode === 'strategy' ? 8 : 5)
                    const isActiveHover = hovered?.year === row.year && hovered?.monthIndex === mIdx
                    return (
                      <td key={`${row.year}-${mIdx}`} className="p-0">
                        <button
                          type="button"
                          onMouseEnter={() =>
                            setHovered({
                              year: row.year,
                              monthIndex: mIdx,
                              stratVal: row.stratMonths[mIdx] ?? null,
                              activeVal: row.activeMonths[mIdx] ?? null,
                              ytd: row.ytd_pct,
                              benchYtd: row.bench_b_ytd_pct,
                              activeYtd: row.active_ytd_pp,
                            })
                          }
                          onFocus={() =>
                            setHovered({
                              year: row.year,
                              monthIndex: mIdx,
                              stratVal: row.stratMonths[mIdx] ?? null,
                              activeVal: row.activeMonths[mIdx] ?? null,
                              ytd: row.ytd_pct,
                              benchYtd: row.bench_b_ytd_pct,
                              activeYtd: row.active_ytd_pp,
                            })
                          }
                          style={style}
                          className={cn(
                            'flex h-6 w-full min-w-[38px] items-center justify-center rounded-[3px] px-1 text-[10px] transition-shadow',
                            isActiveHover && 'ring-1 ring-sky-400',
                          )}
                        >
                          {val != null ? `${val > 0 ? '+' : ''}${val.toFixed(1)}` : '—'}
                        </button>
                      </td>
                    )
                  })}
                  <td
                    style={ytdStyle}
                    className="rounded-[3px] px-1.5 py-1 text-right font-semibold whitespace-nowrap"
                  >
                    {fmtFinitePct(row.ytd_pct, 1, true)}
                  </td>
                  <td className="px-1.5 py-1 text-right text-muted-foreground whitespace-nowrap">
                    {fmtFinitePct(row.bench_b_ytd_pct, 1, true)}
                  </td>
                  <td
                    className={cn(
                      'px-1.5 py-1 text-right font-medium whitespace-nowrap',
                      !isFiniteNum(row.active_ytd_pp)
                        ? 'text-muted-foreground'
                        : row.active_ytd_pp > 0
                          ? 'text-pos'
                          : row.active_ytd_pp < 0
                            ? 'text-neg'
                            : 'text-foreground',
                    )}
                  >
                    {isFiniteNum(row.active_ytd_pp)
                      ? `${row.active_ytd_pp > 0 ? '+' : ''}${row.active_ytd_pp.toFixed(1)}`
                      : '—'}
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>

      {/* Hover Readout Strip */}
      <div
        role="status"
        aria-live="polite"
        data-testid="monthly-heatmap-readout"
        className="flex flex-wrap items-center justify-between gap-2 rounded border border-border bg-inset px-2.5 py-1.5 font-mono text-[10.5px] text-muted-foreground tabular-nums"
      >
        {hovered ? (
          <>
            <span className="font-semibold text-foreground">
              {hovered.year}-{String(hovered.monthIndex + 1).padStart(2, '0')} ({MONTH_LABELS[hovered.monthIndex]})
            </span>
            <span>
              策略 <strong className="text-foreground">{fmtFinitePct(hovered.stratVal, 2, true)}</strong> · 相对 Bench B{' '}
              <strong className="text-foreground">{fmtFinitePp(hovered.activeVal, 2, true)}</strong> · 全年 YTD{' '}
              <strong className="text-foreground">{fmtFinitePct(hovered.ytd, 2, true)}</strong> (Bench{' '}
              {fmtFinitePct(hovered.benchYtd, 2, true)} / Active {fmtFinitePp(hovered.activeYtd, 2, true)})
            </span>
          </>
        ) : (
          <span>悬停或聚焦任意月份单元格查看策略与相对 Bench B 超额明细</span>
        )}
      </div>
    </section>
  )
}
