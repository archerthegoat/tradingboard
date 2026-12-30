import { FlaskConical, ShieldAlert } from 'lucide-react'
import { Link, useLocation } from 'react-router'
import { cn } from '@/lib/utils'

const QUANT_TABS = [
  {
    key: 'radar',
    label: '风险雷达',
    to: '/quant',
    icon: ShieldAlert,
    isActive: (pathname: string) => !pathname.startsWith('/quant/lab'),
  },
  {
    key: 'lab',
    label: '研究实验室',
    to: '/quant/lab',
    icon: FlaskConical,
    isActive: (pathname: string) => pathname.startsWith('/quant/lab'),
  },
] as const

export function QuantSubNav() {
  const location = useLocation()
  return (
    <nav
      aria-label="风险信号子导航"
      data-testid="quant-sub-nav"
      className="inline-flex w-fit items-center gap-1 rounded-xl border border-border bg-elevated/75 p-1"
    >
      {QUANT_TABS.map((tab) => {
        const active = tab.isActive(location.pathname)
        const Icon = tab.icon
        return (
          <Link
            key={tab.key}
            to={tab.to}
            data-testid={`quant-subnav-${tab.key}`}
            aria-current={active ? 'page' : undefined}
            className={cn(
              'inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium whitespace-nowrap transition-colors',
              active
                ? 'bg-surface text-primary shadow-sm ring-1 ring-border'
                : 'text-secondary hover:bg-hover/70 hover:text-primary',
            )}
          >
            <Icon className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span>{tab.label}</span>
          </Link>
        )
      })}
    </nav>
  )
}
