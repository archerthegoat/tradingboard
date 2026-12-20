import { useReportAiContext } from '@/components/AiWorkspaceContext'

/**
 * Minimal Wave 1 placeholder for the v11.0 4-Tab Portfolio & Watchlist workbench (`/portfolio`).
 * Wave 2 (`v11-fe-today-portfolio`) replaces this stub with the full Portfolio & Watchlist workbench.
 */
export function PortfolioPage() {
  useReportAiContext({ page: 'portfolio', subTab: null })

  return (
    <main className="min-h-0 flex-1 overflow-y-auto px-5 py-6 text-primary">
      <section aria-label="持仓与自选工作台" className="tb-plate mx-auto max-w-5xl space-y-2 p-6">
        <h1 className="text-heading font-semibold tracking-tight text-primary">持仓与自选</h1>
        <p className="text-body text-secondary">
          聚合持仓权重分布、自选观察清单与触发提醒视图。
        </p>
      </section>
    </main>
  )
}
