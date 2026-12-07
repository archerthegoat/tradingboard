# 设计参考

只记录对本项目有直接影响的做法。

## 产品与界面

| 参考 | 借鉴 | 不借鉴 |
| --- | --- | --- |
| [fibenchi](https://github.com/jvanmelckebeke/fibenchi)：自托管名单 + K 线指标 + 主题篮子 | 名单分组、图上日期标注、每个标的的笔记；同样使用 FastAPI + React + lightweight-charts v5 | 实时报价、移动端、伪 ETF |
| [TradingView 名单](https://www.tradingview.com/support/solutions/43000745825-mastering-the-tradingview-watchlists/) | 名单分段、点击标的后详情就在名单下方或旁边，可按列排序 | 新闻、期权等大量附加信息 |
| [Koyfin Compact Table](https://www.koyfin.com/help/release-notes/v3-90-compact-table/) | 紧凑密度、分组共享同一组列、数字右对齐 | 可拖拽的自由看板 |
| [数据密集看板的经验](https://www.pixel-show.com/blog/designing-data-dense-dashboards) | 详情用侧拉抽屉而不跳页，名单的筛选和滚动位置保留；重复出现的涨跌颜色降低饱和度 | — |
| [Lightweight Charts v5](https://tradingview.github.io/lightweight-charts/docs/migrations/from-v4-to-v5) | 事件用 `createSeriesMarkers`，关键位用 `createPriceLine`；复杂图形再用 series primitive | 自己实现绘图 |

## 架构

| 参考 | 借鉴 |
| --- | --- |
| [Max Chernyak：别给自己的前端做通用 API](https://max.engineer/server-informed-ui) | 一个页面一个读接口，返回页面实际渲染的内容 |
| [Jimmy Bogard：纵向切片 API](https://www.jimmybogard.com/composite-uis-for-microservices-vertical-slice-apis/) | 页面和接口一起设计、一起修改，互不牵连 |
| [FastAPI → OpenAPI → TypeScript](https://fernando-gomez-graciani.vercel.app/blog/fastapi-to-typescript-types) | 前端类型从后端模型生成，不手写；CI 检查生成物是否最新 |
| fibenchi 的 CI | 指标契约加标准答案测试数据；重新导出后有任何差异即失败 |

## 风险指标

| 参考 | 结论 |
| --- | --- |
| [Can Macroeconomic Data Predict Equity Drawdowns?](https://agreeableinvestments.substack.com/p/can-macroeconomic-data-predict-equity) | HY OAS 是对回撤提前量最稳定的单一指标，约 6 个月窗口表现最好；VIX 和信用压力是短期预警 |
| [The Regime Atlas](https://quanterlab.com/research/the-regime-atlas-ten-ways-to-read-the-market-twenty-years-one-scoreboard) | VIX 按 16/25 分档最能区分后续波动；200 日均线最能区分后续 63 日回撤深度；这类分档是风险工具，不能用来预测收益 |
| [VIX 期限结构倒挂研究](https://flashalpha.com/articles/vix-term-structure-inversions-since-2018-data-study) | 倒挂预示下月波动区间变宽约 60%，方向不确定；适合用来减小仓位，不适合用来清仓 |

这些是外部研究的结论，在本项目数据上复核后才用于设定阈值（见 [大盘与风险](modules/market.md)）。

## LLM 分析

| 参考 | 结论 |
| --- | --- |
| [DeepSeek API](https://api-docs.deepseek.com/) | OpenAI 兼容接口；模型为 `deepseek-flash`（V4.1）和 `deepseek-v4-pro`；支持 [JSON 输出](https://api-docs.deepseek.com/guides/json_mode.md)，但可能返回空内容，需要处理并重试 |
| [Glasserman & Lin：GPT 收益预测的前视偏差](https://arxiv.org/html/2309.17322) | 训练期内回测会受前视偏差影响；隐去公司名可以缓解，并减少模型凭对公司的印象分心 |
| [Sarkar & Vafa：预训练模型的前视偏差](https://conference.nber.org/conf_papers/f205530.pdf) | 隐去名称后，模型仍能约 70% 猜出是哪家公司；可靠做法只有用训练截止之后的数据评估 |
| [Detecting Lookahead Bias in LLM Forecasts](https://arxiv.org/html/2512.23847) | 现有缓解手段都只是部分有效；只用截止后数据评估最干净，但样本期短 |

因此本项目不对 LLM 分析做历史回测，以保存后的往后跟踪记录评估；算法规则则正常做历史回测。

## 开源交易代理

看过的是研究框架，不是可以接上就用的交易系统。

| 项目 | 它在做什么 | 这块板不拿来用的 | 还值得看的 |
| --- | --- | --- | --- |
| [TradingAgents](https://github.com/TauricResearch/TradingAgents/) | 分析、多空辩论、交易员、风控，最后给一个模拟下单 | 辩论、下单、新闻和估值。这些在 Grokbot | 它把行情按日期切开，避免用到当天之后的数据 |
| [ai-hedge-fund](https://github.com/virattt/ai-hedge-fund) | 一串投资人角色并行给观点，再汇总成组合 | 角色扮演和回测平台 | 没有。观点汇总回答不了开盘前那一句 |
| [OpenBB](https://github.com/OpenBB-finance/OpenBB) | 把很多行情源收成一层，给人和代理读 | 再包一层数据平台 | 没有。这里已经是 FMP、长桥、FRED 三个来源 |
| [Qlib](https://github.com/microsoft/qlib) | 因子、模型、回测的研究平台 | 因子挖掘和机器学习。PRD 写明不做 | 没有 |

下一步如果要扩展，仍然是这两页上的读数：只有会改开盘前那句态度的数才加，并且先有测试。不在这个仓库里做交易代理。

## 来自旧项目的教训

- 规划先于页面，后端建了大量前端用不到的模型和状态。
- 版本保护、恢复、资格状态层层叠加，界面被说明文字淹没。
- 每一步都要记录授权和证据，文档量远大于代码价值。
- 旧的 LLM 看图模块约 3500 行，大部分是认证、预算和进程监管。新版只做"组装输入 → 调用 → 核对 → 保存"四步。
