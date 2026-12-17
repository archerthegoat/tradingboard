import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter } from 'react-router'
import './index.css'
import App from './App'
import { attachQueryPersistence, hydrateQueryClient } from './lib/queryPersist'

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 60_000,
      refetchOnWindowFocus: false,
      retry: (failureCount) => failureCount < 1,
    },
  },
})

const HYDRATE_BOOT_BUDGET_MS = 15

async function boot() {
  await Promise.race([
    hydrateQueryClient(queryClient),
    new Promise<void>((resolve) => {
      globalThis.setTimeout(resolve, HYDRATE_BOOT_BUDGET_MS)
    }),
  ])
  attachQueryPersistence(queryClient)

  createRoot(document.getElementById('root')!).render(
    <StrictMode>
      <QueryClientProvider client={queryClient}>
        <BrowserRouter>
          <App />
        </BrowserRouter>
      </QueryClientProvider>
    </StrictMode>,
  )
}

void boot()
