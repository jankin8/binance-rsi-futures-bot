# Changelog

## Unreleased — 维护改进（2026-12-13）
- 新增模拟模式（dry-run，`DRY_RUN=1` 或代码内 `DRY_RUN=True`）：真实行情驱动内存模拟账户成交（市价按标记价、限价止盈触价按限价、STOP_MARKET 按标记价触发），信号/反手/止盈止损/冷却全流程照常；不需要币安密钥，签名请求在代码层被硬拦截，任何路径都发不出真实请求；TG 消息带 `🧪[模拟]` 前缀；模拟资金 `DRY_RUN_BALANCE`（默认 $10,000）随盈亏增减。手续费近似（市价/止损 0.05%、限价 0.02%），不模拟滑点/资金费/强平，结果偏乐观，仅供验证信号与流程
- 新增服务器时间同步：启动与每小时与币安服务器对时（`sync_server_time`，往返中点估算偏移），签名请求时间戳经偏移校正；遇 -1021（时间戳超出 recvWindow）自动校时重试一次。本地时钟漂移不再导致整批拒单
- 修复：签名请求改为每次尝试重新生成 timestamp+signature（旧版重试共用同一签名，多次重试后时间戳过期）；不再修改调用方传入的 params 字典
- 限流分级退避：429 按 Retry-After/指数退避重试，418（IP 被封）等待 60 秒后放弃本次请求避免延长封禁，5xx/网络异常指数退避（1→2→4→8s）；公共行情接口 5xx/异常时重试一次，减少漏轮询
- 新增启动配置校验（`validate_config`）：密钥缺失、杠杆/RSI 阈值/名义金额/止损区间/轮询间隔等不合理时，启动即列出全部问题并退出（旧版密钥为空也会“带病运行”且 init 误报成功）；TG 未配置时显眼警告（BTC 止损提醒依赖 TG）
- init() 杠杆设置结果如实汇报：设置失败时打印 ⚠️ 并提示查日志真因，不再无条件打印“已设置”
- 日志改为轮转文件（5MB × 3 份），长期运行不再无限增长
- 测试：新增 `tests/test_robustness.py`（时间偏移、退避策略、配置校验、签名请求重试 mock 测试）与 `tests/test_dry_run.py`（模拟成交数学、挂单触发、安全拦截），全套 47 个测试通过

## Unreleased — 维护改进（2026-10-23）
- 修复：止盈挂单改按"实际成交持仓"而非"请求数量"下单（新增 `_tp_sl_qty_s`）：市价单部分成交时，reduceOnly 止盈单数量若超过实际持仓会被币安 -2022 拒单，导致仓位失去止盈保护；持仓查询失败时回退到请求数量（旧行为）
- 持仓跟踪（`_btc_last_known_pos` / `_eth_last_known_pos` / `_doge_last_known_pos`）同步改用实际成交量，归零检测更准确
- 测试：补 `_tp_sl_qty_s` 单元测试（部分成交 / 全额成交 / 持仓未知回退 / 反手余量 / 零精度）

## Unreleased — 维护改进（2026-10-22）
- 修复：BTC 防多开与信号判断改用灰尘仓位阈值（`BTC_DUST_QTY=0.0005`），残留灰尘仓位不再锁死信号、也不再刷屏"防爆拦截"告警；新增 `_btc_has_position` 并补单元测试
- 修复：`_eth_open` 补零数量下单保护（与 BTC / DOGE 一致），数量截断为 0 时直接跳过并记日志
- 文档：README 项目结构章节补全 tests / .env.example / CHANGELOG / .github 说明

## Unreleased — 维护改进（2026-10-21）
- 配置：`BINANCE_API_KEY` / `BINANCE_SECRET_KEY` / `TG_BOT_TOKEN` / `TG_CHAT_ID` / `ENABLE_TG` 现在也支持环境变量（见 `.env.example`），代码内填写方式保持兼容
- 新增 `tests/test_indicators.py`：RSI（Wilder / EMA）、ATR、数量/价格格式化的单元测试，不连网、不需要密钥
- `requirements.txt` 补最低版本下限（requests>=2.31.0, pandas>=2.0.0）
- 新增 Dependabot 配置（pip 与 GitHub Actions 月度检查）

## V3.3 — 初始开源版本（2026-10-21）
- BTC：15m RSI ≤20 做多 / ≥80 做空，名义=余额×2.5，限价止盈 ±0.5%，止损仅 TG 提醒
- ETH：15m RSI <17 做多 / >83 做空，恒定 $10,000，ATR 动态 STOP_MARKET 止损，支持反手
- DOGE：15m+1h 双周期 RSI 确认，止盈/止损/反手与 ETH 一致，可切换仅预警
- 公共：Telegram 推送降级、文件日志含失败真因、24h 心跳、签名请求 3 次重试、精度自动拉取
