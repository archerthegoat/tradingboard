import { useQuery } from '@tanstack/react-query'
import { type StatusResponse, statusQuery } from '@/api/queries'

export type FreshnessItemState = 'ok' | 'stale' | 'quarantined' | 'missing'

export type StaleStatus = {
  stale: boolean
  state: FreshnessItemState
  asOf: string | null
  shortDate: string | null
  lagSessions: number | null
  slaSessions: number | null
  source: string | null
  lastError: string | null
  reason: string | null
}

/** Format `YYYY-MM-DD` -> `MM-DD` for compact freshness marks. */
export function formatShortDate(iso: string | null | undefined): string | null {
  if (!iso || iso.length < 10) return null
  return iso.slice(5, 10)
}

/** Extract `HH:MM` from an ISO-8601 timestamp without local-timezone drift in tests. */
export function formatGeneratedTime(iso: string | null | undefined): string | null {
  if (!iso) return null
  const match = iso.match(/T(\d{2}:\d{2})/)
  return match?.[1] ?? null
}

const WEEKDAYS = ['周日', '周一', '周二', '周三', '周四', '周五', '周六'] as const

/** Format `YYYY-MM-DD` -> `MM-DD 周X` without local-timezone date shifting. */
export function formatSessionLabel(iso: string | null | undefined): string | null {
  if (!iso || !/^\d{4}-\d{2}-\d{2}$/.test(iso)) return null
  const parts = iso.split('-').map(Number)
  const y = parts[0]
  const m = parts[1]
  const d = parts[2]
  if (y == null || m == null || d == null) return null
  const weekday = WEEKDAYS[new Date(Date.UTC(y, m - 1, d)).getUTCDay()] ?? ''
  return `${iso.slice(5, 10)} ${weekday}`
}

/**
 * Tier-1 fallback stale check:
 * Compares a daily reading's `as_of` against the authoritative session date (`expected_session`
 * or `status.as_of`, falling back to screen `as_of`). Weekly series are never flagged by daily lag.
 */
export function isReadingStale(
  asOf: string | null | undefined,
  referenceAsOf: string | null | undefined,
  cadence: 'daily' | 'weekly' = 'daily',
): StaleStatus {
  const shortDate = formatShortDate(asOf)
  if (cadence !== 'daily' || !asOf || !referenceAsOf) {
    return {
      stale: false,
      state: 'ok',
      asOf: asOf ?? null,
      shortDate,
      lagSessions: null,
      slaSessions: null,
      source: null,
      lastError: null,
      reason: null,
    }
  }
  const stale = asOf < referenceAsOf
  return {
    stale,
    state: stale ? 'stale' : 'ok',
    asOf,
    shortDate,
    lagSessions: null,
    slaSessions: null,
    source: null,
    lastError: null,
    reason: stale
      ? `截至 ${shortDate ?? asOf}（落后于主基准 ${formatShortDate(referenceAsOf) ?? referenceAsOf}）`
      : null,
  }
}

/**
 * Tier-2 freshness resolver (v2.4.3b):
 * Authoritatively checks `status.freshness.stale[]` (covering weekly SLAs, missing datasets, and
 * quarantined series), and falls back to daily `as_of < expected_session` comparison for derived
 * ratios or lagging daily readings still inside SLA grace.
 */
export function resolveStaleStatus(
  key: string,
  asOf: string | null | undefined,
  cadence: 'daily' | 'weekly',
  statusData: StatusResponse | undefined,
  fallbackReferenceAsOf?: string | null,
): StaleStatus {
  const staleList = statusData?.freshness?.stale ?? []
  const matched =
    staleList.find((it) => it.key === key) ?? staleList.find((it) => it.key === `CBOE_${key}`)

  if (matched) {
    const resolvedAsOf = matched.as_of ?? asOf ?? null
    const shortDate = formatShortDate(resolvedAsOf)
    const stateLabel =
      matched.state === 'quarantined' ? '已隔离' : matched.state === 'missing' ? '缺失' : '超 SLA 滞后'
    const lagPart =
      matched.lag_sessions != null ? `滞后 ${matched.lag_sessions} 交易日（SLA ${matched.sla_sessions}）` : ''
    const parts = [
      stateLabel,
      shortDate ? `截至 ${shortDate}` : null,
      lagPart || null,
      matched.last_error ?? null,
    ].filter(Boolean)
    return {
      stale: true,
      state: matched.state,
      asOf: resolvedAsOf,
      shortDate,
      lagSessions: matched.lag_sessions ?? null,
      slaSessions: matched.sla_sessions,
      source: matched.source,
      lastError: matched.last_error ?? null,
      reason: parts.join(' · '),
    }
  }

  const reference = statusData?.freshness?.expected_session ?? statusData?.as_of ?? fallbackReferenceAsOf ?? null
  return isReadingStale(asOf, reference, cadence)
}

export function useStale(
  key: string,
  asOf: string | null | undefined,
  cadence: 'daily' | 'weekly' = 'daily',
  fallbackReferenceAsOf?: string | null,
): StaleStatus {
  const { data } = useQuery(statusQuery)
  return resolveStaleStatus(key, asOf, cadence, data, fallbackReferenceAsOf)
}
