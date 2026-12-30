import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, useLocation } from 'react-router'
import { afterEach, describe, expect, test, vi } from 'vitest'
import { AiWorkspaceProvider, useAiWorkspace } from '@/components/AiWorkspaceContext'
import { QuickFactProvider } from '@/components/QuickFactContext'
import type { FactorLabResponse, MathFactorScreenResponse } from './factorLabContracts'
import { FactorLabView } from './FactorLabView'
import { QuantPage } from './QuantPage'
import { ResearchInboxPanel } from './ResearchInboxPanel'

function LocationProbe() {
  const loc = useLocation()
  return <output data-testid="location">{`${loc.pathname}${loc.search}`}</output>
}

function PromptProbe() {
  const { pendingPrompt, drawerOpen } = useAiWorkspace()
  return (
    <output data-testid="copilot-probe" data-open={String(drawerOpen)}>
      {pendingPrompt ?? ''}
    </output>
  )
}

function jsonResponse(payload: unknown, status = 200) {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function renderQuant(initialEntry: string) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: 0 } },
  })
  return render(
    <QueryClientProvider client={client}>
      <AiWorkspaceProvider>
        <QuickFactProvider>
          <MemoryRouter initialEntries={[initialEntry]}>
            <QuantPage />
            <LocationProbe />
            <PromptProbe />
          </MemoryRouter>
        </QuickFactProvider>
      </AiWorkspaceProvider>
    </QueryClientProvider>,
  )
}

const sampleFactorLab: FactorLabResponse = {
  configured: true,
  oos_accessed: false,
  dev_cutoff: '2022-12-01',
  utc_date: '2026-12-22',
  max_daily_candidates: 64,
  daily_screened_count: 18,
  total_factors: 3,
  passed_count: 2,
  rejected_count: 1,
  compiled_strategy_count: 1,
  by_family: [
    { family: 'trend', total: 1, passed: 1, rejected: 0 },
    { family: 'vol_regime', total: 1, passed: 0, rejected: 1 },
    { family: 'cross_sectional', total: 1, passed: 1, rejected: 0 },
  ],
  factors: [
    {
      expr_hash: 'aaaa1111bbbb2222cccc3333',
      expression: 'ts_zscore(roc(63), 126)',
      name: '中期动量 Z 分数',
      family: 'trend',
      economic_hypothesis: '资产中期趋势具备风险补偿与机构再平衡惯性。',
      status: 'passed',
      screened_date: '2026-12-21',
      metrics: {
        rank_ic_mean: 0.0425,
        rank_ic_ir: 0.68,
        ts_ic_mean: 0.0312,
        lag1_autocorr: 0.892,
        max_corr_registry: 0.341,
        hac_alpha_t_stat: 2.94,
        failed_reasons: [],
      },
      compiled_strategy_key: 'trend_mom_z63',
      compiled_strategy_id: 42,
    },
    {
      expr_hash: 'dddd4444eeee5555ffff6666',
      expression: 'clip(-vol(21), -3, 3)',
      name: '短波反转因子',
      family: 'vol_regime',
      economic_hypothesis: '极端高波动后风险厌恶回落可能产生估值修复。',
      status: 'rejected',
      screened_date: '2026-12-22',
      metrics: {
        rank_ic_mean: -0.0081,
        rank_ic_ir: -0.14,
        ts_ic_mean: -0.004,
        lag1_autocorr: 0.512,
        max_corr_registry: 0.785,
        hac_alpha_t_stat: 0.82,
        failed_reasons: ['orthogonality_ok', 'ic_mag_ok'],
      },
      compiled_strategy_key: null,
      compiled_strategy_id: null,
    },
    {
      expr_hash: 'gggg7777hhhh8888iiii9999',
      expression: "cs_rank(rs(63, 'SPY'))",
      name: '横截面相对强弱',
      family: 'cross_sectional',
      economic_hypothesis: '跨 ETF 相对强弱反映资金持续流入领涨风格。',
      status: 'passed',
      screened_date: '2026-12-22',
      metrics: {
        rank_ic_mean: 0.0384,
        rank_ic_ir: 0.59,
        ts_ic_mean: 0.0215,
        lag1_autocorr: 0.845,
        max_corr_registry: 0.412,
        hac_alpha_t_stat: 2.41,
        failed_reasons: [],
      },
      compiled_strategy_key: null,
      compiled_strategy_id: null,
    },
  ],
}

const sampleScreenResponse: MathFactorScreenResponse = {
  schema_version: 'tb.math.factor_screen/1',
  name: 'sandbox_eval',
  oos_accessed: false,
  dev_cutoff: '2022-12-01',
  embargo_sessions: 21,
  return_basis: 'total_return',
  as_of: '2022-10-31',
  symbols: ['SPY', 'QQQ', 'IWM', 'TLT', 'GLD'],
  result: {
    version: 'factor-screen-v1',
    valid: true,
    passed: true,
    missing_reason: null,
    expression: 'ts_zscore(roc(63), 126)',
    ast_depth: 2,
    ast_nodes: 4,
    dev_cutoff: '2022-12-01',
    embargo_sessions: 21,
    n_sessions_input: 1500,
    n_sessions_used: 1353,
    n_assets: 5,
    start_date: '2018-06-01',
    end_date: '2022-10-31',
    by_horizon: {
      '1d': { horizon: 1, rank_ic_mean: 0.015, rank_ic_std: 0.08, rank_ic_ir: 0.19, rank_ic_n_dates: 1200, ts_ic_mean: 0.01, ts_ic_n_assets: 5 },
      '5d': { horizon: 5, rank_ic_mean: 0.028, rank_ic_std: 0.07, rank_ic_ir: 0.4, rank_ic_n_dates: 1196, ts_ic_mean: 0.02, ts_ic_n_assets: 5 },
      '10d': { horizon: 10, rank_ic_mean: 0.036, rank_ic_std: 0.07, rank_ic_ir: 0.51, rank_ic_n_dates: 1191, ts_ic_mean: 0.025, ts_ic_n_assets: 5 },
      '21d': { horizon: 21, rank_ic_mean: 0.0425, rank_ic_std: 0.06, rank_ic_ir: 0.68, rank_ic_n_dates: 1180, ts_ic_mean: 0.031, ts_ic_n_assets: 5 },
    },
    selected_horizon: 21,
    n_horizons_tested: 4,
    eval_track: 'cross_sectional',
    rank_ic_mean: 0.0425,
    rank_ic_ir: 0.68,
    ts_ic_mean: 0.0312,
    ts_ic_hac_t_stat: null,
    hac_alpha_net_t_stat: null,
    mimic_turnover_ann: null,
    cs_ic_hac_t_stat: null,
    proto_v1_passed: false,
    proto_v1_verdict: null,
    proto_v1_fail_reasons: [],
    ic_decay: { '1d': 0.015, '5d': 0.028, '10d': 0.036, '21d': 0.0425 },
    lag1_autocorr: 0.892,
    max_corr_registry: 0.341,
    hac_alpha_ann_pct: 6.42,
    hac_alpha_t_stat: 2.94,
    hac_alpha_p_value: 0.0033,
    ols_r_squared: 0.184,
    ols_condition_number: 12.6,
    ols_valid: true,
    ols_missing_reason: null,
    checks: {
      ic_mag_ok: true,
      rank_ic_ir_ok: true,
      autocorr_ok: true,
      decay_ok: true,
      orthogonality_ok: true,
      hac_alpha_ok: true,
    },
    failed_reasons: [],
  },
}

const sampleStrategiesPayload = {
  engine_version: 'strategy-v1.3',
  protocol_version: 'strategy-proto-v1.3',
  oos_start: '2022-12-01',
  chain_valid: true,
  chain_errors: [],
  fdr_m_families: 1,
  fdr_passing_families: 1,
  items: [
    {
      id: 42,
      key: 'trend_mom_z63',
      version: 1,
      spec_hash: 'aaaa1111bbbb2222cccc33334444555566667777888899990000aaaabbbbcccc',
      status: 'promoted',
      definition: { schema_version: 'strategy/3', name: '中期动量策略', universe: { symbols: ['SPY', 'QQQ'] } },
      objective_enum: 'risk_adjusted',
      return_basis: 'total_return',
      data_tier: 'tradeable_etf',
      survivorship_unverified: false,
      hypothesis_family: 'trend',
      promotable_trial_id: 1,
      latest_trial: null,
      latest_report: null,
      live_fdr_passed: true,
      live_fdr_q: 0.01,
      lineage_peeks_used: 1,
      oos_peeks_remaining: 2,
      promote_eligible: false,
      promote_block_code: null,
      promote_block_reason: null,
      promote_recheck_after: null,
      created_at: '2026-12-01T00:00:00Z',
      updated_at: '2026-12-01T00:00:00Z',
    },
  ],
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('FactorLabView & 3-tab /quant integration', () => {
  test('supports 3-tab switching, verdict ribbon counts, funnel & family/status filters, row expansion, jump to compiled strategy, and sandbox evaluation', async () => {
    const user = userEvent.setup()
    const requests: string[] = []

    vi.stubGlobal(
      'fetch',
      vi.fn(async (request: Request) => {
        expect(request.method).toBe('GET')
        const url = new URL(request.url)
        requests.push(`${url.pathname}${url.search}`)
        if (url.pathname === '/api/screens/factor-lab') return jsonResponse(sampleFactorLab)
        if (url.pathname === '/api/strategies') return jsonResponse(sampleStrategiesPayload)
        if (url.pathname === '/api/strategies/trials') {
          return jsonResponse({
            engine_version: 'strategy-v1.3',
            protocol_version: 'strategy-proto-v1.3',
            oos_start: '2022-12-01',
            chain_valid: true,
            chain_errors: [],
            fdr_m_families: 1,
            fdr_passing_families: 1,
            families: [],
            trials: [],
          })
        }
        if (url.pathname === '/api/screens/research-inbox') {
          return jsonResponse({
            configured: true,
            as_of: '2026-12-22',
            days: [],
            promote_ready_cards: [
              {
                utc_date: '2026-12-22',
                kind: 'strategy',
                name: '待解封策略 A',
                strategy_id: 99,
                event_id: null,
                hypothesis_family: 'trend',
                metrics: null,
                critic: null,
                human_next_command: null,
              },
            ],
          })
        }
        if (url.pathname === '/api/math/factor-screen') {
          const expr = url.searchParams.get('expression') ?? ''
          if (expr.includes('BAD_OP')) {
            return jsonResponse({ detail: 'Unknown AST operator: BAD_OP' }, 422)
          }
          return jsonResponse({
            ...sampleScreenResponse,
            result: { ...sampleScreenResponse.result, expression: expr },
          })
        }
        return jsonResponse({}, 404)
      }),
    )

    renderQuant('/quant?tab=factors')

    // 3 tabs & verdict ribbon
    const tabs = await screen.findByRole('group', { name: '量化验证子视图' })
    expect(within(tabs).getAllByRole('button')).toHaveLength(3)
    await waitFor(() => {
      expect(within(tabs).getByRole('button', { name: '策略库 (1)' })).toBeInTheDocument()
      expect(within(tabs).getByRole('button', { name: '因子实验室 (3)' })).toHaveAttribute('aria-pressed', 'true')
    })

    // Redundant verdict ribbon removed (tabs carry counts; ribbon shows anomaly alert only)
    expect(screen.queryByLabelText('量化验证状态摘要')).toBeNull()

    // Plate 1 funnel (+ clickable failed_reasons histogram chips)
    const funnel = await screen.findByRole('region', { name: 'Stage-0 因子挖掘漏斗' })
    expect(within(funnel).getByRole('progressbar', { name: '今日候选筛选配额' })).toHaveAttribute('aria-valuenow', '18')
    expect(funnel).toHaveTextContent('离线研究 · 已计入 v1.4 DSR 账本')
    expect(funnel).toHaveTextContent('Dev 封存 (< 2022-12-01) · OOS 零访问')
    expect(within(funnel).getByTestId('factor-fail-reason-histogram')).toBeInTheDocument()

    // Plate 3 filters by family & status (names disambiguated with expr_hash[:6])
    const registry = screen.getByRole('region', { name: '已挖掘因子榜单' })
    expect(within(registry).getByText(/中期动量 Z 分数/)).toBeInTheDocument()
    expect(within(registry).getByText(/短波反转因子/)).toBeInTheDocument()
    expect(within(registry).getByText(/横截面相对强弱/)).toBeInTheDocument()

    await user.click(within(registry).getByRole('button', { name: '波动体制' }))
    expect(within(registry).getByText(/短波反转因子/)).toBeInTheDocument()
    expect(within(registry).queryByText(/中期动量 Z 分数/)).toBeNull()

    // Expand rejected row -> shows economic_hypothesis & failed_reasons
    await user.click(within(registry).getByRole('button', { name: /展开因子 短波反转因子/ }))
    expect(within(registry).getByText(/极端高波动后风险厌恶回落可能产生估值修复/)).toBeInTheDocument()
    expect(within(registry).getByText('与已注册因子相关性过高 (≥0.70)')).toBeInTheDocument()
    expect(within(registry).getByText('IC 幅度未达阈值 (Rank ≥0.03 / TS ≥0.025)')).toBeInTheDocument()

    // Reset filter to all, filter passed, expand trend row -> load into sandbox & jump to compiled strategy
    await user.click(within(registry).getByRole('button', { name: '全部族类' }))
    await user.click(within(registry).getByRole('button', { name: '通过' }))
    expect(within(registry).queryByText(/短波反转因子/)).toBeNull()
    await user.click(within(registry).getByRole('button', { name: /展开因子 中期动量 Z 分数/ }))
    expect(within(registry).getByText(/资产中期趋势具备风险补偿与机构再平衡惯性/)).toBeInTheDocument()

    // Sandbox stays idle until triggered
    expect(requests.some((r) => r.startsWith('/api/math/factor-screen'))).toBe(false)

    // Load factor into sandbox -> triggers GET /api/math/factor-screen & renders IC Decay + HAC + checks
    await user.click(within(registry).getByRole('button', { name: '载入沙盒试跑' }))
    const result = await screen.findByTestId('factor-sandbox-result')
    expect(result).toHaveTextContent('通过 Stage-0')
    expect(result).toHaveTextContent('OOS 零访问')
    expect(result).toHaveTextContent('+6.42%')
    expect(result).toHaveTextContent('t=+2.94')
    expect(within(result).getByTestId('ic-decay-1d')).toHaveTextContent('+0.0150')
    expect(within(result).getByTestId('ic-decay-5d')).toHaveTextContent('+0.0280')
    expect(within(result).getByTestId('ic-decay-10d')).toHaveTextContent('+0.0360')
    expect(within(result).getByTestId('ic-decay-21d')).toHaveTextContent('+0.0425')
    expect(within(result).getByLabelText('Stage-0 检验清单')).toHaveTextContent('6/6 通过')
    expect(within(result).getByLabelText('Stage-0 检验清单')).toHaveTextContent('HAC Alpha 显著性 (t > 1.5)')
    expect(within(result).getByLabelText('Stage-0 检验清单')).not.toHaveTextContent('hac_alpha_ok')

    // DSH explain button opens drawer with concise prompt
    await user.click(within(result).getByRole('button', { name: '问 DSH' }))
    const probe = screen.getByTestId('copilot-probe')
    expect(probe).toHaveAttribute('data-open', 'true')
    expect(probe).toHaveTextContent('ts_zscore(roc(63), 126)')
    expect(probe).toHaveTextContent('+6.42%')

    // Invalid AST 422 alert in sandbox
    const sandbox = screen.getByRole('region', { name: '交互式 Stage-0 因子沙盒' })
    const exprInput = within(sandbox).getByLabelText('因子表达式')
    await user.clear(exprInput)
    await user.type(exprInput, 'BAD_OP(63)')
    await user.click(within(sandbox).getByRole('button', { name: '试跑筛选' }))
    const alert = await within(sandbox).findByRole('alert')
    expect(alert).toHaveTextContent('Unknown AST operator: BAD_OP')

    // Jump to compiled strategy updates URL cleanly to ?tab=strategies&strategy=42
    await user.click(within(registry).getByRole('button', { name: '查看编译策略 →' }))
    await waitFor(() => {
      expect(screen.getByTestId('location')).toHaveTextContent('/quant?tab=strategies&strategy=42')
    })
  })

  test('renders clean unconfigured empty state with sandbox jump CTA', async () => {
    const user = userEvent.setup()
    vi.stubGlobal(
      'fetch',
      vi.fn(async (request: Request) => {
        expect(request.method).toBe('GET')
        const url = new URL(request.url)
        if (url.pathname === '/api/screens/factor-lab') {
          return jsonResponse({
            configured: false,
            oos_accessed: false,
            dev_cutoff: '2022-12-01',
            utc_date: null,
            max_daily_candidates: 64,
            daily_screened_count: 0,
            total_factors: 0,
            passed_count: 0,
            rejected_count: 0,
            compiled_strategy_count: 0,
            by_family: [],
            factors: [],
          } satisfies FactorLabResponse)
        }
        return jsonResponse({}, 404)
      }),
    )

    renderQuant('/quant?tab=factors')

    const banner = await screen.findByTestId('factor-lab-empty-banner')
    expect(banner).toHaveTextContent('configured: false')

    await user.click(within(banner).getByRole('button', { name: '前往交互沙盒试跑' }))
    const exprInput = screen.getByLabelText('因子表达式')
    expect(exprInput).toHaveFocus()
  })

  test('handles null metrics/decay, omitted optional fields, and ResearchInboxPanel 0-card vs unconfigured states', async () => {
    const user = userEvent.setup()
    vi.stubGlobal(
      'fetch',
      vi.fn(async (request: Request) => {
        const url = new URL(request.url)
        if (url.pathname === '/api/screens/factor-lab') {
          return jsonResponse({
            configured: true,
            oos_accessed: false,
            dev_cutoff: '2022-12-01',
            utc_date: '2026-12-22',
            max_daily_candidates: 64,
            daily_screened_count: 1,
            total_factors: 1,
            passed_count: 0,
            rejected_count: 1,
            compiled_strategy_count: 0,
            by_family: [{ family: 'trend', total: 1, passed: 0, rejected: 1 }],
            factors: [
              {
                expr_hash: 'nullhash1234',
                expression: 'roc(21)',
                name: '空值边界因子',
                family: 'trend',
                economic_hypothesis: '',
                status: 'rejected',
                metrics: {
                  rank_ic_mean: null,
                  rank_ic_ir: null,
                  ts_ic_mean: null,
                  lag1_autocorr: null,
                  max_corr_registry: null,
                  hac_alpha_t_stat: null,
                },
              },
            ],
          } satisfies FactorLabResponse)
        }
        if (url.pathname === '/api/math/factor-screen') {
          return jsonResponse({
            ...sampleScreenResponse,
            result: {
              ...sampleScreenResponse.result,
              passed: false,
              ic_decay: { '1d': null, '5d': null, '10d': null, '21d': null },
              by_horizon: {},
              failed_reasons: ['invalid_expression: bad syntax'],
            },
          })
        }
        return jsonResponse({}, 404)
      }),
    )

    renderQuant('/quant?tab=factors')
    const registry = await screen.findByRole('region', { name: '已挖掘因子榜单' })
    await user.click(await within(registry).findByRole('button', { name: /展开因子 空值边界因子/ }))
    expect(within(registry).getByText('全部 Stage-0 检验项均已通过')).toBeInTheDocument()

    await user.click(within(registry).getByRole('button', { name: '载入沙盒试跑' }))
    const result = await screen.findByTestId('factor-sandbox-result')
    expect(within(result).getAllByText('数据不足')).toHaveLength(4)
    expect(result).toHaveTextContent('非法因子表达式：bad syntax')

    cleanup()

    // ResearchInboxPanel: configured with 0 cards & 0 days renders compact 1-line pill
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        jsonResponse({
          configured: true,
          as_of: '2026-12-22',
          days: [],
          promote_ready_cards: [],
        }),
      ),
    )
    const qc1 = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } })
    render(
      <QueryClientProvider client={qc1}>
        <ResearchInboxPanel onSelectStrategyById={() => {}} />
      </QueryClientProvider>,
    )
    expect(await screen.findByText('夜间研发收件箱')).toBeInTheDocument()
    expect(screen.getByText('待人工解封 OOS · 0 项')).toBeInTheDocument()

    cleanup()

    // ResearchInboxPanel: configured with 0 cards & non-empty days renders collapsible 7-day funnel
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        jsonResponse({
          configured: true,
          as_of: '2026-12-24',
          days: [
            {
              utc_date: '2026-12-24',
              status: 'degraded',
              run_count: 1,
              counts: { queued: 6, stage1_passed: 0, promote_ready: 0 },
            },
          ],
          promote_ready_cards: [],
        }),
      ),
    )
    const qcDays = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } })
    render(
      <QueryClientProvider client={qcDays}>
        <ResearchInboxPanel onSelectStrategyById={() => {}} />
      </QueryClientProvider>,
    )
    const inboxToggle = await screen.findByRole('button', { name: /夜间研发收件箱/ })
    expect(inboxToggle).toHaveTextContent('近 1 日漏斗 · 最近 2026-12-24')
    await user.click(inboxToggle)
    expect(await screen.findByLabelText('近 7 日夜间研发漏斗')).toHaveTextContent('12-24')
    expect(screen.getByText('近 7 日尚无通过全部 Dev 门槛的待解封候选。')).toBeInTheDocument()

    cleanup()

    // ResearchInboxPanel: unconfigured renders nothing
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        jsonResponse({
          configured: false,
          as_of: null,
          days: [],
          promote_ready_cards: [],
        }),
      ),
    )
    const qc2 = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } })
    const { container } = render(
      <QueryClientProvider client={qc2}>
        <ResearchInboxPanel onSelectStrategyById={() => {}} />
      </QueryClientProvider>,
    )
    await waitFor(() => {
      expect(container).toBeEmptyDOMElement()
    })
  })

  test('disambiguates duplicate Volatility Compression Regime factor titles with outer operator and sign', () => {
    const baseMetrics = {
      rank_ic_mean: 0.02,
      rank_ic_ir: 0.3,
      hac_alpha_t_stat: 1.5,
      lag1_autocorr: 0.8,
      max_corr_registry: 0.2,
      failed_reasons: ['low_ir'],
    }
    const labData: FactorLabResponse = {
      configured: true,
      oos_accessed: false,
      dev_cutoff: '2022-12-01',
      utc_date: '2026-12-28',
      max_daily_candidates: 64,
      daily_screened_count: 3,
      total_factors: 3,
      passed_count: 0,
      rejected_count: 3,
      compiled_strategy_count: 0,
      by_family: [{ family: 'vol_regime', total: 3, passed: 0, rejected: 3 }],
      factors: [
        {
          expr_hash: 'aaa111222333',
          name: 'Volatility Compression Regime',
          expression: 'cs_rank(-vol(21) / vol(126))',
          family: 'vol_regime',
          status: 'rejected',
          economic_hypothesis: 'test',
          metrics: baseMetrics,
        },
        {
          expr_hash: 'bbb111222333',
          name: 'Volatility Compression Regime',
          expression: 'cs_rank(vol(21) / vol(126))',
          family: 'vol_regime',
          status: 'rejected',
          economic_hypothesis: 'test',
          metrics: baseMetrics,
        },
        {
          expr_hash: 'ccc111222333',
          name: 'Volatility Compression Regime',
          expression: 'ts_zscore(-vol(21) / vol(126), 126)',
          family: 'vol_regime',
          status: 'rejected',
          economic_hypothesis: 'test',
          metrics: baseMetrics,
        },
      ],
    }
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={qc}>
        <FactorLabView data={labData} isPending={false} isError={false} onInspectStrategy={() => {}} />
      </QueryClientProvider>,
    )
    const table = screen.getByRole('table', { name: '已挖掘因子榜单表格' })
    expect(table).toHaveTextContent('cs_rank(-vol(21,126))')
    expect(table).toHaveTextContent('cs_rank(vol(21,126))')
    expect(table).toHaveTextContent('ts_zscore(-vol(21,126,126))')
  })
})
