# Binance RSI Futures Bot V3.3

币安合约 RSI 多标的自动交易机器人 —— BTC / ETH / DOGE 三标的，15m RSI 极值触发，免费开源（MIT）。

> ⚠️ **风险提示（务必先读）**
> - 本项目仅供学习与研究，不构成任何投资建议。合约交易带杠杆，可能导致本金全部损失甚至强平。
> - 代码中的名义金额、杠杆（尤其 DOGE 的 $2,000 / 10x）为占位默认值，运行前务必按你的账户余额与风险偏好调整，并先用小额或测试网验证。
> - BTC 的止损仅为 Telegram 提醒参考价、需人工手动止损；ETH/DOGE 止损挂单失败时仓位会保留且缺少自动保护，请保持对告警的关注。
> - **绝不要把填了真实 API Key 的文件提交到 GitHub**。建议为 API Key 开启 IP 白名单且不要开启提现权限。
- 强烈建议先用下方的**模拟模式（dry-run）**试跑几天，确认信号与告警符合预期后再考虑实盘。

## 策略概览

### BTC（BTCUSDT 永续）
- 15m RSI ≤ 20 → 做多；≥ 80 → 做空
- 名义金额 = 账户余额 × 2.5，杠杆 10x
- 止盈：限价单 ±0.5%，3 次重试，失败保留仓位并告警
- 止损：仅 Telegram 提醒参考价（±5%），人工手动处理
- 持仓归零 → 冷却 1 小时；正常交易后冷却 30 分钟

### ETH（ETHUSDT 永续）
- 15m RSI < 17 → 做多；> 83 → 做空；名义恒定 $10,000，20x
- 止盈：限价单 ±0.5%，3 次重试
- 止损：自动 STOP_MARKET（ATR 动态 1%~3%，标记价触发）
- 反手：反向信号先平旧仓再开新仓
- 持仓归零 → 撤残单 + 冷却 1 小时

### DOGE（DOGEUSDT 永续，双周期确认）
- 15m RSI < 15 且 1h RSI < 20 → 做多；15m > 85 且 1h > 80 → 做空
- 止盈 / 止损 / 反手与 ETH 一致；`DOGE_ENABLE_TRADE=False` 可切回仅预警模式

### 公共能力
- Telegram 推送（Markdown 失败自动降级纯文本）
- 文件日志 `rsi_bot_v3.log`（含挂单失败时币安返回的真实 code+msg；5MB 自动轮转，保留 3 份）
- 24 小时心跳播报（三标的持仓状态）
- 签名请求重试+退避：5xx/网络异常指数退避、429 按 Retry-After 退避、418（IP 被封）等待 60 秒降频，失败原因落盘
- 服务器时间同步：启动与每小时自动对时，遇 -1021（时间戳超窗）自动校时重试，本地时钟漂移不再导致拒单
- 启动配置校验：密钥缺失或参数不合理（杠杆/阈值/止损区间等）时直接列出问题并退出，不再带病运行
- 优雅停机：Ctrl+C 或 SIGTERM（systemd / docker stop / 服务器关机）都会先发 Telegram 停机通知、写日志再退出，不再被直接杀掉无声无息
- 模拟模式（dry-run）：真实行情驱动模拟成交，不需要密钥、绝不真实下单（见下方专节）
- 数量 / 价格精度启动时从交易所自动拉取

## 模拟模式（dry-run，先试跑再实盘）

```bash
DRY_RUN=1 python rsi_bot_v3.py
# 可选：DRY_RUN_BALANCE=5000 指定模拟初始资金（默认 $10,000）
```

- 不需要币安 API 密钥：签名请求在代码层被硬拦截，任何路径都发不出真实请求；行情（K 线、标记价）仍是币安真实数据。
- 信号、开仓/反手/止盈/止损/冷却全流程照常运行，成交在内存模拟账户里结算：市价单按标记价成交，限价止盈单触价按限价成交，STOP_MARKET 按标记价触发成交；模拟资金随盈亏增减，BTC 仓位按模拟余额计算。
- Telegram 消息会带 `🧪[模拟]` 前缀，启动横幅与上线消息也会明确标注模拟模式。
- 近似说明：手续费按市价/止损 0.05%、限价 0.02% 估算；不模拟滑点、资金费与强平，模拟收益会比实盘乐观——它适合验证信号频率、告警与流程，不适合当作收益预期。

## 快速开始

```bash
pip install -r requirements.txt
# 先模拟试跑（不需要密钥，绝不真实下单）：
DRY_RUN=1 python rsi_bot_v3.py
# 实盘：编辑 rsi_bot_v3.py 顶部的必填配置：BINANCE_API_KEY / BINANCE_SECRET_KEY / TG_BOT_TOKEN / TG_CHAT_ID
python rsi_bot_v3.py
```

## 配置说明
全部参数都在 `rsi_bot_v3.py` 顶部按标的分组（BTC / ETH / DOGE / 全局），注释齐全，改完保存重启即可生效。

## 项目结构
```
rsi_bot_v3.py      # 主程序（单文件，V3.3）
requirements.txt   # requests, pandas
tests/             # 指标 / 格式化 / 稳健性（时间同步、退避、配置校验、重试、优雅停机、查询失败处理）/ 模拟模式的单元测试（不连网）
.env.example       # 环境变量模板（不要提交填了真实密钥的文件）
CHANGELOG.md       # 版本更新记录
.github/           # CI（语法检查+单元测试）与 Dependabot 配置
```

## 环境变量（推荐）
不想把密钥写进代码文件时，可以用环境变量（见 `.env.example`）：
`BINANCE_API_KEY`、`BINANCE_SECRET_KEY`、`TG_BOT_TOKEN`、`TG_CHAT_ID`、`ENABLE_TG`、`DRY_RUN`、`DRY_RUN_BALANCE`。
环境变量优先于代码顶部的同名配置，两种方式选其一即可。

## 测试
```bash
python -m unittest discover -s tests -v
```
覆盖 RSI / ATR 计算、数量与价格格式化、时间同步偏移、退避策略、启动配置校验、签名请求重试、SIGTERM 优雅停机与模拟模式成交数学（mock，不连网、不需要密钥）。

## 参与贡献

欢迎提 issue 和 PR，流程见 [CONTRIBUTING.md](CONTRIBUTING.md)。提 PR 前请跑通全部单元测试；策略改动请先用 dry-run 模拟模式验证。

## License
MIT — 见 [LICENSE](LICENSE)
