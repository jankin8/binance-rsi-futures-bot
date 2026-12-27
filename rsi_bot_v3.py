"""
╔══════════════════════════════════════════════════════════════════════╗
║         币安合约 RSI 多标的交易机器人  V3.3                            ║
║                                                                      ║
║  BTC 自动交易（BTCUSDT 永续合约）：                                    ║
║   · 15m RSI ≤ 20 → 做多，名义金额 = 账户余额 × 2.5 倍                  ║
║   · 15m RSI ≥ 80 → 做空，名义金额 = 账户余额 × 2.5 倍                  ║
║   · 止盈：限价单，开仓价 ±0.5%，3次重试；失败→保留仓位（不再紧急平仓）    ║
║   · 止损：仅 Telegram 提醒参考价（开仓价 ±5%），需人工手动止损            ║
║   · 持仓归零检测 → 冷却1小时；正常交易后冷却30分钟                        ║
║                                                                      ║
║  ETH 自动交易（ETHUSDT 永续合约）：                                    ║
║   · 15m RSI < 17 → 做多，名义金额恒定 $10,000                          ║
║   · 15m RSI > 83 → 做空，名义金额恒定 $10,000                          ║
║   · 止盈：限价单，开仓价 ±0.5%，3次重试；失败→保留仓位（不再紧急平仓）    ║
║   · 止损：自动挂 STOP_MARKET 单（ATR 动态 1%~3%，标记价触发）           ║
║          失败→记录真因+告警，仓位保留（绝不因挂单失败而平仓）            ║
║   · 反手逻辑：反向信号 → 先平旧仓 → 再开新仓                             ║
║   · 持仓归零检测 → 撤残单 + 冷却1小时；正常交易后冷却30分钟               ║
║                                                                      ║
║  DOGE 自动交易（DOGEUSDT 永续合约，可用开关关闭回到仅预警）：            ║
║   · 15m RSI < 15 且 1h RSI < 20 → 做多（双周期确认）                   ║
║   · 15m RSI > 85 且 1h RSI > 80 → 做空（双周期确认）                   ║
║   · 止盈/止损/反手逻辑与 ETH 完全一致                                   ║
║   · ⚠️ 名义金额与杠杆为占位默认值，务必按账户余额与风险偏好调整          ║
║                                                                      ║
║  核心原则：指标触发即开仓；止盈/止损挂单失败只告警、不平仓               ║
║                                                                      ║
║  公共能力：                                                            ║
║   · Telegram 推送（Markdown 失败自动降级纯文本）                        ║
║   · 文件日志 rsi_bot_v3.log（含挂单失败的币安返回真因）                  ║
║   · 24 小时心跳播报（含 BTC/ETH/DOGE 三仓状态）                         ║
║   · 签名请求重试+退避（5xx/429/418 分级处理），失败原因落盘               ║
║   · 下单幂等保护：结果未知时先查单再决定重发，防断网重试重复开仓          ║
║   · 反手安全：平仓确认成功前不撤原止盈/止损，平后验平仓再开新仓          ║
║   · 防多开复查：三币种下单前最后一刻再确认持仓，未知不开、已有仓不叠加    ║
║   · 失败冷却：开仓/反手失败进 5 分钟冷却，持久性拒单不刷屏不锤接口       ║
║   · 响应解析防御：接口结构异常按查询失败处理，不抛错中断挂单流程          ║
║   · 故障隔离：单标的检查异常只跳过它自己，不连累其他标的与心跳          ║
║   · 行情新鲜度守卫：K 线过期（冻结/缓存旧数据）时本轮跳过，不按旧信号交易 ║
║   · 公共接口限流冷却：行情接口 429/418 后全局暂停公共请求，不延长封禁     ║
║   · 数值有限性防御：行情/余额/持仓中的 NaN/Inf 一律按查询失败处理       ║
║   · 撤单结果如实处理：撤残单失败不误报已撤销，开新仓前撤单失败则中止   ║
║   · 订单状态确认：撤单后回读确认撤净，TP/SL 重试前先查单防重复挂单    ║
║   · 启动设置如实汇报：持仓模式/保证金模式没切换成功当场告警（无害码除外）║
║   · TG 长消息自动截断到上限内，异常堆栈类长告警不再整条被拒收        ║
║   · 凭据脱敏：异常信息进日志/终端/TG 前抹掉 TG token、密钥与签名     ║
║   · 环境变量防误读：DRY_RUN=on 等写法正确识别，识别不了按模拟运行   ║
║   · 布尔开关防误读：代码里写 "false" 字符串启动即报错，不会反着执行  ║
║   · 服务器时间同步（启动+每小时，-1021 自动校时重试）                       ║
║   · 启动配置校验（密钥/参数不合理直接说清并退出）                           ║
║   · 模拟模式 dry-run（DRY_RUN=1：真实行情+模拟成交，签名请求硬拦截）       ║
║   · 优雅停机：Ctrl+C / SIGTERM（systemd、docker stop）均发 TG 通知后退出   ║
║   · 精度启动时从交易所自动拉取；日志自动轮转（5MB×3）                      ║
╚══════════════════════════════════════════════════════════════════════╝

依赖安装：pip install requests pandas
运行方式：python rsi_bot_v3.py
模拟试跑：DRY_RUN=1 python rsi_bot_v3.py（不需要密钥，绝不真实下单）
"""

import hashlib
import hmac
import logging
import math
import os
import re
import signal
import time
import traceback
import uuid
from datetime import datetime, timedelta, timezone
from logging.handlers import RotatingFileHandler
from urllib.parse import urlencode

import pandas as pd
import requests

# ══════════════════════════════════════════════════════════════════════
#  🔐 必填配置
# ══════════════════════════════════════════════════════════════════════
BINANCE_API_KEY    = ""          # 币安 API Key（需要合约交易权限）
BINANCE_SECRET_KEY = ""          # 币安 Secret Key
BASE_URL           = "https://fapi.binance.com"

TG_BOT_TOKEN = ""                # @BotFather 获取
TG_CHAT_ID   = ""                # @userinfobot 获取
ENABLE_TG    = True

def _env_bool(name: str) -> bool | None:
    """解析布尔型环境变量；未设置/为空返回 None，无法识别也返回 None 并警告。

    旧版 DRY_RUN 只认 1/true/yes：写成 DRY_RUN=on（或 y/t）的人本意是
    开模拟模式，却会被当成实盘运行、真金白银下单。ENABLE_TG 则相反，
    写 off 反而仍开启。现统一识别常见写法（大小写/首尾空白不敏感），
    识别不了的由调用方决定安全侧默认值，绝不静默按危险侧解释。
    """
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return None
    v = raw.strip().lower()
    if v in ("1", "true", "yes", "on", "y", "t"):
        return True
    if v in ("0", "false", "no", "off", "n", "f"):
        return False
    print(f"  ⚠️ 环境变量 {name}={raw!r} 不是可识别的布尔值"
          f"（可用 1/true/yes/on 或 0/false/no/off）")
    return None


# 也可改用环境变量提供密钥（推荐：避免把真实密钥写进代码文件，见 .env.example）
# 首尾空白一并去掉：从网页/聊天复制密钥常带空格或换行，币安会直接拒单
BINANCE_API_KEY    = os.environ.get("BINANCE_API_KEY", BINANCE_API_KEY).strip()
BINANCE_SECRET_KEY = os.environ.get("BINANCE_SECRET_KEY", BINANCE_SECRET_KEY).strip()
TG_BOT_TOKEN       = os.environ.get("TG_BOT_TOKEN", TG_BOT_TOKEN).strip()
TG_CHAT_ID         = os.environ.get("TG_CHAT_ID", TG_CHAT_ID).strip()
_env_enable_tg = _env_bool("ENABLE_TG")
if _env_enable_tg is not None:
    ENABLE_TG = _env_enable_tg

# 🧪 模拟模式（dry-run）：True = 真实行情驱动模拟成交，绝不真实下单
#    · 不需要币安密钥；签名请求被硬拦截，任何路径都发不出真实请求
#    · 模拟资金从 DRY_RUN_BALANCE 起步，随模拟盈亏增减（BTC 仓位按模拟余额算）
#    · 手续费按市价/止损 0.05%、限价 0.02% 近似；不含资金费与强平，结果偏乐观
DRY_RUN         = False
DRY_RUN_BALANCE = 10_000.0
_env_dry_run = _env_bool("DRY_RUN")
if _env_dry_run is not None:
    DRY_RUN = _env_dry_run
elif os.environ.get("DRY_RUN", "").strip():
    # 写了值却识别不了：按模拟模式处理（安全侧），绝不冒实盘下单的风险
    DRY_RUN = True
    print("  ⚠️ DRY_RUN 无法识别，已按模拟模式（dry-run）运行，不会真实下单；"
          "确认要实盘请改成 DRY_RUN=0")
if os.environ.get("DRY_RUN_BALANCE"):
    try:
        DRY_RUN_BALANCE = float(os.environ["DRY_RUN_BALANCE"])
    except ValueError:
        # 写错（如带千分位逗号）时显眼提示，而不是静默用默认值跑偏
        print(f"  ⚠️ 环境变量 DRY_RUN_BALANCE={os.environ['DRY_RUN_BALANCE']!r} 不是有效数字，"
              f"已忽略，模拟资金使用默认值 ${DRY_RUN_BALANCE:,.0f}")

# ══════════════════════════════════════════════════════════════════════
#  📈 BTC 交易参数
# ══════════════════════════════════════════════════════════════════════
BTC_SYMBOL          = "BTCUSDT"
BTC_INTERVAL        = "15m"
BTC_RSI_BUY         = 20          # RSI ≤ 此值 → 做多
BTC_RSI_SELL        = 80          # RSI ≥ 此值 → 做空
BTC_LEVERAGE_MULT   = 2.5         # 开仓名义 = 账户余额 × 此倍数
BTC_LEVERAGE        = 10          # ⬅ 新增：BTC 账户杠杆（原版漏设，跑在遗留值上）
                                  #    名义=余额×2.5（≈2.5x 有效），设 10x 仅为让强平距离可控
                                  #    不想改 BTC 现状可注释掉 init() 里对应那行
BTC_TAKE_PROFIT_PCT = 0.005       # 止盈比例（0.5%）
BTC_STOP_LOSS_PCT   = 0.05        # 止损提醒价位（开仓价 ±5%），仅发 TG 提醒，不挂单
BTC_SL_COOLDOWN     = 3600        # 持仓归零后冷却秒数（1小时）
BTC_TRADE_COOLDOWN  = 1800        # 正常交易后冷却秒数（30分钟）
BTC_MAX_TP_RETRY    = 3           # 止盈挂单最大重试次数
BTC_DUST_QTY        = 0.0005      # 持仓判零阈值：小于此数量视为无仓，避免灰尘仓位锁死信号
RECV_WINDOW         = 10000       # API 时间戳容忍窗口（毫秒）

# 精度（启动时自动获取）
_BTC_QTY_PREC   = 3
_BTC_PRICE_PREC = 1

# ══════════════════════════════════════════════════════════════════════
#  📈 ETH 交易参数
# ══════════════════════════════════════════════════════════════════════
ETH_SYMBOL          = "ETHUSDT"
ETH_INTERVAL        = "15m"
ETH_RSI_PERIOD      = 14
ETH_RSI_OVERSELL    = 17             # RSI < 此值 → 做多
ETH_RSI_OVERBUY     = 83             # RSI > 此值 → 做空
ETH_TRADE_USDT      = 10_000.0       # 每笔恒定名义金额（美元）
ETH_LEVERAGE        = 20             # ETH 杠杆倍数
ETH_TAKE_PROFIT_PCT = 0.005          # 止盈比例（0.5%）
# —— 止损改为 ATR 动态：止损距离 = ATR × 倍数，再夹在 [MIN, MAX] 区间内 ——
ETH_ATR_PERIOD      = 14             # ATR 周期（与 RSI 同用 15m K 线）
ETH_SL_ATR_MULT     = 2.0            # 止损距离 = ATR × 此倍数
ETH_SL_MIN_PCT      = 0.01           # 止损距离下限（1%）：防行情过静时被噪音扫损
ETH_SL_MAX_PCT      = 0.03           # 止损距离上限（3%）：20x 下务必远离强平线（≈4.5%）
ETH_SL_COOLDOWN     = 3600           # 持仓归零后冷却秒数（1小时）
ETH_TRADE_COOLDOWN  = 1800           # 正常交易后冷却秒数（30分钟）
ETH_MAX_TP_RETRY    = 3              # 止盈/止损挂单最大重试次数

# 精度（启动时自动获取）
_ETH_QTY_PREC   = 2
_ETH_PRICE_PREC = 2

# ══════════════════════════════════════════════════════════════════════
#  📡 DOGE 参数（双周期 RSI；可交易，也可仅预警）
# ══════════════════════════════════════════════════════════════════════
DOGE_SYMBOL      = "DOGEUSDT"
DOGE_TF_FAST     = "15m"
DOGE_TF_SLOW     = "1h"
DOGE_RSI_PERIOD  = 14
DOGE_RSI_OB_FAST = 85
DOGE_RSI_OB_SLOW = 80
DOGE_RSI_OS_FAST = 15
DOGE_RSI_OS_SLOW = 20
DOGE_COOLDOWN_MIN = 30            # 仅预警模式下的预警冷却（分钟）

# —— DOGE 自动交易开关与参数（新增：从“仅预警”升级为“可交易”）——
DOGE_ENABLE_TRADE   = True            # True=自动交易；False=仅预警（保留旧行为）
# ⚠️⚠️ 下面两项是我替你填的占位默认值，直接关系到下单大小与强平距离，务必自行确认！
DOGE_TRADE_USDT     = 2_000.0         # 每笔恒定名义金额（美元）。ETH 是 1 万，DOGE 默认给小一些
DOGE_LEVERAGE       = 10              # DOGE 波动大于 ETH，默认杠杆设低于 ETH（10x，强平≈9%）
# —— 其余与 ETH 一致 ——
DOGE_TAKE_PROFIT_PCT = 0.005          # 止盈 0.5%
DOGE_ATR_PERIOD      = 14
DOGE_SL_ATR_MULT     = 2.0
DOGE_SL_MIN_PCT      = 0.01           # 止损下限 1%
DOGE_SL_MAX_PCT      = 0.03           # 止损上限 3%（10x 强平≈9%，留足安全垫）
DOGE_SL_COOLDOWN     = 3600           # 持仓归零后冷却（1小时）
DOGE_TRADE_COOLDOWN  = 1800           # 正常交易后冷却（30分钟）
DOGE_MAX_TP_RETRY    = 3

# 精度（启动时自动获取）
_DOGE_QTY_PREC   = 0
_DOGE_PRICE_PREC = 5

# ══════════════════════════════════════════════════════════════════════
#  ⚙️ 全局运行参数
# ══════════════════════════════════════════════════════════════════════
POLL_INTERVAL    = 2              # 主循环轮询间隔（秒），与 BTC 原版一致
RSI_KLINE_LIMIT  = 250            # 拉取 K 线数量
HEARTBEAT_HOURS  = 24             # 心跳间隔（小时）
OPEN_FAIL_COOLDOWN = 300          # 开仓/反手失败后冷却（秒）：持久性拒单时防每轮刷屏重试

# ══════════════════════════════════════════════════════════════════════
#  📝 日志
# ══════════════════════════════════════════════════════════════════════
_log_handler = RotatingFileHandler(
    "rsi_bot_v3.log", maxBytes=5 * 1024 * 1024, backupCount=3,
    encoding="utf-8", delay=True,
)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
    handlers=[_log_handler],
)
logger = logging.getLogger(__name__)


def _redact_secrets(text) -> str:
    """把文本里的真实凭据抹掉后再进日志/终端/TG。

    requests 的连接异常会把完整 URL 拼进异常信息：TG 的 URL 里嵌着
    bot token（/bot<token>/sendMessage），签名请求的 URL 里带
    signature 参数。旧版把异常原样打进日志文件与终端——日志一旦被
    分享出去排查问题，token 就等于公开，任何人都能冒充机器人发消息。
    现按当前配置的真实值精确替换（短占位值不替换，防误伤正常文本），
    再兜底抹掉 bot<token> 与 signature= 两种形态。
    """
    s = str(text)
    for secret in (TG_BOT_TOKEN, BINANCE_API_KEY, BINANCE_SECRET_KEY):
        if secret and len(str(secret)) >= 8:
            s = s.replace(str(secret), "***")
    s = re.sub(r"bot\d+:[A-Za-z0-9_-]+", "bot***", s)
    s = re.sub(r"signature=[0-9a-fA-F]+", "signature=***", s)
    return s


def _log_exception_redacted(label: str):
    """记录当前异常堆栈（脱敏后）。logger.exception 会原样附上异常
    文本，里面若嵌着带 token 的 URL 照样泄漏，故手动格式化再脱敏。"""
    logger.error(_redact_secrets(f"{label}\n{traceback.format_exc()}"))


# ══════════════════════════════════════════════════════════════════════
#  📡 Telegram（Markdown 失败自动降级纯文本）
# ══════════════════════════════════════════════════════════════════════
def send_tg(msg: str):
    if DRY_RUN:
        msg = "🧪[模拟] " + msg
    # Telegram 单条消息上限 4096 字符：异常信息拼出的长告警超限会被
    # 整条拒收（Markdown 与纯文本降级都一样），关键告警反而送不到。
    # 截断并注明，完整内容在日志里。
    if len(msg) > 4096:
        msg = msg[:4000] + "\n…（消息过长已截断，详见日志）"
    if not ENABLE_TG or not TG_BOT_TOKEN or not TG_CHAT_ID:
        return
    url     = f"https://api.telegram.org/bot{TG_BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id":                TG_CHAT_ID,
        "text":                   msg,
        "parse_mode":             "Markdown",
        "disable_web_page_preview": True,
    }
    try:
        res = requests.post(url, json=payload, timeout=5)
        if res.status_code == 200:
            return
        # Markdown 解析失败 → 降级纯文本
        logger.warning(f"TG Markdown 推送失败，降级纯文本: {res.text[:200]}")
        payload.pop("parse_mode")
        res2 = requests.post(url, json=payload, timeout=5)
        if res2.status_code != 200:
            logger.error(f"TG 纯文本推送失败: {res2.text[:200]}")
    except Exception as e:
        logger.error(f"TG 推送异常: {_redact_secrets(e)}")
        print(f"  [TG] 异常: {_redact_secrets(e)}")


# ══════════════════════════════════════════════════════════════════════
#  🔑 签名 & HTTP 客户端
# ══════════════════════════════════════════════════════════════════════
# 最近一次签名请求的失败原因（含币安 code+msg），供下游告警/日志定位用
_last_api_error: str = ""


def _sign(params: dict) -> str:
    return hmac.new(
        BINANCE_SECRET_KEY.encode("utf-8"),
        urlencode(params).encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


# ══════════════════════════════════════════════════════════════════════
#  🕐 服务器时间同步（防 -1021 时间戳超窗拒单）
# ══════════════════════════════════════════════════════════════════════
_server_time_offset_ms = 0


def _calc_time_offset(server_ms: int, local_before_ms: int, local_after_ms: int) -> int:
    """服务器时间与本地时间的偏移（毫秒）。

    用请求发出前/收到后的本地时刻中点近似服务器收到请求的时刻，
    减小网络往返延迟带来的估算误差。
    """
    local_mid = (local_before_ms + local_after_ms) // 2
    return server_ms - local_mid


def sync_server_time() -> bool:
    """与币安服务器对时，更新 _server_time_offset_ms。失败时保留旧偏移。"""
    global _server_time_offset_ms
    try:
        before = int(time.time() * 1000)
        r = requests.get(f"{BASE_URL}/fapi/v1/time", timeout=10)
        after = int(time.time() * 1000)
        if r.status_code == 200:
            server_ms = int(r.json()["serverTime"])
            # 合理性检查：代理/接口异常返回 0 或秒级时间戳时，偏移会被
            # 算成天文数字，之后所有签名请求被拒、K 线新鲜度守卫也全灭
            # （_now_ms 错位），机器人看似在跑永不交易。异常值不采信。
            if not (1_500_000_000_000 <= server_ms <= 4_100_000_000_000):
                logger.warning(f"服务器时间异常（{server_ms}），不采信，"
                               f"沿用旧偏移 {_server_time_offset_ms}ms")
                return False
            _server_time_offset_ms = _calc_time_offset(server_ms, before, after)
            logger.info(f"服务器时间已同步，本地偏移 {_server_time_offset_ms}ms")
            return True
        logger.warning(f"服务器时间同步失败：HTTP {r.status_code}")
    except Exception as e:
        logger.warning(f"服务器时间同步失败，沿用旧偏移 {_server_time_offset_ms}ms：{_redact_secrets(e)}")
    return False


def _now_ms() -> int:
    """经服务器偏移校正后的当前毫秒时间戳（签名请求用）。"""
    return int(time.time() * 1000) + _server_time_offset_ms


def _backoff_seconds(status_code: int, attempt: int, retry_after: float | None = None) -> float:
    """重试前的等待秒数。

    优先尊重服务器的 Retry-After；429（限流）退避更久；418（IP 被封）
    直接等 60 秒降频，避免继续请求延长封禁；5xx/网络异常指数退避。
    """
    if retry_after is not None and retry_after > 0:
        return min(float(retry_after), 120.0)
    if status_code == 418:
        return 60.0
    if status_code == 429:
        return min(2.0 * (2 ** attempt), 30.0)
    return min(1.0 * (2 ** attempt), 8.0)


def _retry_after_seconds(resp) -> float | None:
    raw = resp.headers.get("Retry-After") if resp is not None else None
    try:
        return float(raw) if raw is not None else None
    except (TypeError, ValueError):
        return None


def _binance_error_code(resp) -> int | None:
    try:
        return int(resp.json().get("code"))
    except Exception:
        return None


def _new_client_order_id() -> str:
    """生成下单幂等键（币安 newClientOrderId，限 36 字符内字母数字）。

    同一笔逻辑订单的多次重试共用同一个 ID：若某次请求其实已被币安
    执行、只是响应在路上丢了（5xx/断网），重试前可凭此 ID 查单确认，
    避免盲目重发造成重复开仓。
    """
    return f"rsi{uuid.uuid4().hex[:24]}"


def _query_order_by_client_id(symbol: str, client_order_id: str) -> tuple[dict | None, bool]:
    """按 origClientOrderId 查单，返回 (订单dict或None, 是否确认不存在)。

    第二个值仅当币安明确返回 -2013（订单不存在）时为 True——只有这时
    才允许重新下单；查单本身失败（网络/5xx）时为 False，调用方不得
    盲目重发下单请求（宁可本轮放弃，也不能冒重复开仓的风险）。
    """
    global _last_api_error
    # 先清掉上一次请求的失败原因：旧版直接看 _last_api_error 里有没有
    # -2013，若本次查单返回了结构异常的成功响应（不更新失败原因），
    # 上一笔残留的 -2013 会被误当成本次“确认不存在”，放行重复下单
    _last_api_error = ""
    res = signed_request("GET", "/fapi/v1/order",
                         {"symbol": symbol, "origClientOrderId": client_order_id},
                         quiet=True)
    if isinstance(res, dict) and res.get("orderId"):
        return res, False
    return None, ("-2013" in _last_api_error)


def signed_request(method: str, endpoint: str, params: dict = None, quiet=False) -> dict | None:
    """带签名 + 重试的统一请求入口。

    - 每次尝试都重新生成 timestamp+signature（旧版在重试前只签一次，
      多次重试后时间戳会过期）；时间戳经服务器偏移校正，防 -1021。
    - 5xx/网络异常：指数退避重试；429：按 Retry-After/退避重试；
      418（IP 被封）：等待 60 秒后放弃本次请求，避免延长封禁。
    - 4xx 业务拒单：返回体 code+msg 落盘；-1021（时间超窗）先校时再重试一次。
    - quiet=True 的设置类请求（如重复设杠杆/保证金模式）降级为 INFO，避免刷屏。
    - 下单请求（POST /fapi/v1/order）幂等保护：自动带 newClientOrderId，
      且 5xx/断网这类“结果未知”的失败后，重试前先凭该 ID 查单——
      查到订单直接返回（已成交/已挂单，不再重发）；币安明确说不存在
      （-2013）才重新下单；查单也失败则放弃本次下单，绝不盲目重发。
      429/418/-1021/业务拒单都是币安明确未执行的响应，不算结果未知。
    """
    global _last_api_error
    if DRY_RUN:
        # 模拟模式的最后一道防线：任何签名请求都不许发往真实账户
        _last_api_error = "DRY_RUN: 签名请求已被模拟模式拦截"
        logger.error(f"[模拟] 拦截签名请求 | {method} {endpoint}")
        return None
    base_params = dict(params or {})
    headers = {"X-MBX-APIKEY": BINANCE_API_KEY}
    url = f"{BASE_URL}{endpoint}"
    resynced = False

    # 下单幂等：同一笔逻辑订单的所有重试共用同一个 newClientOrderId
    is_order_post = (method == "POST" and endpoint == "/fapi/v1/order")
    client_order_id = ""
    if is_order_post:
        client_order_id = str(base_params.get("newClientOrderId") or _new_client_order_id())
        base_params["newClientOrderId"] = client_order_id
    ambiguous = False  # 上一次尝试结果未知（5xx/断网：订单可能已执行）

    for attempt in range(4):
        if is_order_post and ambiguous:
            # 重发下单前先查单：上一笔可能已经执行，只是响应丢了
            found, not_exist = _query_order_by_client_id(
                str(base_params.get("symbol", "")), client_order_id)
            if found is not None:
                logger.warning(f"下单重试前查单确认订单已存在，不再重发 | "
                               f"clientOrderId={client_order_id} | orderId={found.get('orderId')}")
                return found
            if not not_exist:
                _last_api_error = (f"下单结果未知且查单失败（clientOrderId={client_order_id}），"
                                   f"为防重复开仓已放弃重试，请人工核对持仓")
                logger.error(_last_api_error)
                return None
            logger.info(f"查单确认订单不存在（-2013），安全重试下单 | clientOrderId={client_order_id}")
            ambiguous = False

        p = dict(base_params)
        p["recvWindow"] = RECV_WINDOW
        p["timestamp"] = _now_ms()
        p["signature"] = _sign(p)
        try:
            if method == "GET":
                r = requests.get(url, params=p, headers=headers, timeout=10)
            elif method == "DELETE":
                r = requests.delete(url, params=p, headers=headers, timeout=10)
            else:
                r = requests.post(url, params=p, headers=headers, timeout=10)

            if r.status_code == 200:
                data = r.json()
                _last_api_error = ""  # 本次请求成功，旧失败原因作废，防下游误读
                return data

            _last_api_error = f"HTTP {r.status_code} {r.text[:200]}"

            # 418：IP 被币安临时封禁，继续请求只会延长封禁 —— 等待后放弃本次
            if r.status_code == 418:
                wait = _backoff_seconds(418, attempt, _retry_after_seconds(r))
                logger.error(f"API 418 IP 被限流封禁 | {method} {endpoint} | 等待 {wait:.0f}s 后放弃本次请求")
                print(f"  [API 418] IP 被限流，等待 {wait:.0f}s")
                time.sleep(wait)
                return None

            # 429：触发限流，按 Retry-After/退避后重试
            if r.status_code == 429:
                wait = _backoff_seconds(429, attempt, _retry_after_seconds(r))
                logger.warning(f"API 429 限流重试 | {method} {endpoint} | attempt={attempt+1} | 等待 {wait:.0f}s")
                if attempt < 3:
                    time.sleep(wait)
                continue

            # 5xx：服务端临时故障，退避重试（下单请求结果未知，下轮重试前先查单）
            if r.status_code >= 500:
                ambiguous = True
                wait = _backoff_seconds(r.status_code, attempt)
                logger.warning(f"API 5xx 重试 | {method} {endpoint} | attempt={attempt+1} | {r.text[:200]}")
                if attempt < 3:
                    time.sleep(wait)
                continue

            # -1021：时间戳超出 recvWindow —— 校时后重试一次
            if _binance_error_code(r) == -1021 and not resynced:
                resynced = True
                logger.warning(f"API -1021 时间超窗，校时后重试 | {method} {endpoint}")
                sync_server_time()
                continue

            # 下单被拒且原因是 clientOrderId 重复：说明先前结果未知的那次
            # 其实已执行成功 —— 查单拿回原订单，不当失败处理
            if is_order_post and "duplicate" in r.text.lower():
                found, _ = _query_order_by_client_id(
                    str(base_params.get("symbol", "")), client_order_id)
                if found is not None:
                    logger.warning(f"下单遇 clientOrderId 重复，查单确认原订单存在 | "
                                   f"clientOrderId={client_order_id} | orderId={found.get('orderId')}")
                    return found

            # 其余 4xx：币安业务拒单，返回体里的 code+msg 才是真因 —— 必须落盘
            if quiet:
                logger.info(f"API {r.status_code}(quiet) | {method} {endpoint} | {r.text[:200]}")
            else:
                logger.error(f"API {r.status_code} 拒单 | {method} {endpoint} | {r.text[:300]}")
                print(f"  [API {r.status_code}] {r.text[:200]}")
            return None
        except Exception as e:
            # 断网/超时：请求可能已送达并执行（下单请求下轮重试前先查单）
            ambiguous = True
            _last_api_error = f"EXCEPTION {_redact_secrets(e)}"
            wait = _backoff_seconds(0, attempt)
            logger.error(f"签名请求异常 | {method} {endpoint} | attempt={attempt+1} | {_redact_secrets(e)}")
            print(f"  [请求异常 attempt={attempt+1}] {_redact_secrets(e)}")
            if attempt < 3:
                time.sleep(wait)

    # 重试用尽但最后一次下单结果未知：收尾再查一次单，订单在就如实返回
    if is_order_post and ambiguous:
        found, _ = _query_order_by_client_id(
            str(base_params.get("symbol", "")), client_order_id)
        if found is not None:
            logger.warning(f"下单重试用尽后查单确认订单已存在 | "
                           f"clientOrderId={client_order_id} | orderId={found.get('orderId')}")
            return found
    return None


# 公共接口限流冷却截止时刻（time.time() 基准）：429/418 后在此之前
# 所有公共请求直接跳过、不再发出，避免主循环每 2 秒继续锤接口延长封禁
_public_cooldown_until: float = 0.0


def _public_cooldown_active(now: float | None = None) -> bool:
    """公共接口是否处于限流冷却中（冷却期内不发任何公共请求）。"""
    return (time.time() if now is None else now) < _public_cooldown_until


def _set_public_cooldown(seconds: float, now: float | None = None):
    """把公共接口冷却延长到 now+seconds（只延长、不缩短已有冷却）。"""
    global _public_cooldown_until
    base = time.time() if now is None else now
    _public_cooldown_until = max(_public_cooldown_until, base + max(0.0, seconds))


def public_get(endpoint: str, params: dict = None) -> list | dict | None:
    """公共无签名行情接口（5xx/网络异常时退避重试一次，减少漏轮询）。

    429/418 与签名请求同口径处理：按 Retry-After/退避进入全局冷却，
    冷却期内后续公共请求直接返回 None 不再发出。旧版公共接口被限流时
    只打印一行就返回，主循环每 2 秒照常重试，等于在 IP 封禁期持续
    请求，只会延长封禁、连带拖累签名请求。
    """
    if _public_cooldown_active():
        return None
    for attempt in range(2):
        try:
            r = requests.get(f"{BASE_URL}{endpoint}", params=params or {}, timeout=10)
            if r.status_code == 200:
                return r.json()
            if r.status_code in (429, 418):
                wait = _backoff_seconds(r.status_code, attempt, _retry_after_seconds(r))
                _set_public_cooldown(wait)
                logger.warning(f"公共API {r.status_code} 限流，进入冷却 {wait:.0f}s | {endpoint}")
                print(f"  [公共API {r.status_code}] 限流，冷却 {wait:.0f}s")
                return None
            if r.status_code >= 500 and attempt == 0:
                time.sleep(_backoff_seconds(r.status_code, attempt))
                continue
            print(f"  [公共API {r.status_code}] {r.text[:120]}")
            return None
        except Exception as e:
            if attempt == 0:
                time.sleep(_backoff_seconds(0, attempt))
                continue
            print(f"  [公共API异常] {_redact_secrets(e)}")
    return None


def is_order_ok(res: dict | None) -> bool:
    """严格判断订单是否真正成功（响应结构异常一律按失败处理，绝不抛错）"""
    if not isinstance(res, dict) or not res.get("orderId"):
        return False
    return res.get("status", "") in ("NEW", "FILLED", "PARTIALLY_FILLED")


def _finite_float(value) -> float | None:
    """把接口字段转成有限浮点数；转不了或 NaN/Inf 一律返回 None。

    float("NaN") / float("inf") 本身不会抛错，但 NaN 的一切比较都是
    False：持仓量 NaN 会被“无仓”判断放行、余额 NaN 会绕过余额不足
    检查、价格 NaN 会让数量计算抛错或算出垃圾值。把非有限数在解析
    层就按“查询失败”挡下，调用方走既有的跳过/回退路径。
    """
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _is_number(value) -> bool:
    """是否为真正的数字（bool 不算，字符串数字也不算）。"""
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _tp_sl_qty_s(requested_f: float, held_f: float, qty_prec: int) -> str:
    """TP/SL 挂单数量（字符串）。

    市价单可能部分成交：reduceOnly 方向的挂单数量若超过实际持仓，
    会被币安以 -2022（ReduceOnly Order is rejected）拒单，导致止盈/止损挂不上、
    仓位失去保护。因此取 min(请求数量, 实际持仓)；持仓查不到（held_f<=0）
    时回退到请求数量，保持旧行为。
    """
    base = held_f if held_f > 0 else requested_f
    return fmt_qty(min(requested_f, base), qty_prec)


# ══════════════════════════════════════════════════════════════════════
#  🔧 格式化工具
# ══════════════════════════════════════════════════════════════════════
def floor_qty(val: float, precision: int) -> float:
    """截断数量（不四舍五入，防余额不足）；非有限输入返回 0，
    让调用方走既有的“数量为 0 跳过”路径，而不是抛错打断流程。"""
    v = _finite_float(val)
    if v is None:
        return 0.0
    factor = 10 ** precision
    return math.floor(v * factor) / factor


def fmt_qty(val: float, precision: int) -> str:
    v = floor_qty(val, precision)
    return str(int(v)) if precision == 0 else f"{v:.{precision}f}"


def fmt_price(val: float, precision: int) -> str:
    v = _finite_float(val)
    if v is None:
        v = 0.0
    if precision == 0:
        return str(int(round(v)))
    return f"{round(v, precision):.{precision}f}"


def now_str() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


# ══════════════════════════════════════════════════════════════════════
#  ✅ 启动配置校验（配置有问题时直接说清并退出，不带病运行）
# ══════════════════════════════════════════════════════════════════════
def validate_config() -> list[str]:
    """检查必填密钥与关键参数的合理性，返回问题清单（空=通过）。

    旧版在密钥为空时也会继续启动：每个签名请求都失败、init() 还打印
    “账户初始化完成”，问题被埋进日志。现在启动即校验，问题一次说清。
    """
    problems: list[str] = []

    # 布尔开关写成字符串同样危险：DOGE_ENABLE_TRADE="false" 是非空
    # 字符串、真值为 True，本意关掉 DOGE 自动交易却会照常下单；
    # DRY_RUN="false" 则会一直停在模拟模式。开关必须写 True/False
    # 本身（环境变量写法由 _env_bool 解析，不受此限）。
    for name, v in (("DRY_RUN", DRY_RUN), ("ENABLE_TG", ENABLE_TG),
                    ("DOGE_ENABLE_TRADE", DOGE_ENABLE_TRADE)):
        if not isinstance(v, bool):
            problems.append(f"{name}={v!r} 必须是布尔值 True/False（不要加引号）")

    # 交易对与接口地址写错时旧版照常启动、每轮请求恒失败：启动即指出
    for name, v in (("BTC_SYMBOL", BTC_SYMBOL), ("ETH_SYMBOL", ETH_SYMBOL),
                    ("DOGE_SYMBOL", DOGE_SYMBOL)):
        if not isinstance(v, str) or not v.strip():
            problems.append(f"{name}={v!r} 必须是非空交易对字符串（如 BTCUSDT）")
    if not isinstance(BASE_URL, str) \
            or not BASE_URL.startswith(("https://", "http://")) \
            or BASE_URL.endswith("/"):
        problems.append(f"BASE_URL={BASE_URL!r} 必须是 http(s) 地址且不带尾部斜杠")

    # 模拟模式不发签名请求，不需要币安密钥
    if not DRY_RUN and not BINANCE_API_KEY:
        problems.append("BINANCE_API_KEY 未设置（用环境变量或填入代码顶部配置区，见 .env.example）")
    if not DRY_RUN and not BINANCE_SECRET_KEY:
        problems.append("BINANCE_SECRET_KEY 未设置（用环境变量或填入代码顶部配置区，见 .env.example）")
    if DRY_RUN and not (_is_number(DRY_RUN_BALANCE)
                        and math.isfinite(DRY_RUN_BALANCE) and DRY_RUN_BALANCE > 0):
        problems.append(f"DRY_RUN_BALANCE={DRY_RUN_BALANCE} 必须是大于 0 的有限数")

    # 全部数值配置先过类型与有限性关：NaN 的比较恒为 False，能绕过
    # 下面多数范围检查（POLL_INTERVAL=NaN 会让主循环睡死、冷却=Inf
    # 永远不再交易、BTC_DUST_QTY=Inf 会把真实持仓恒判为无仓而重复
    # 开仓）；写成字符串则会在比较时直接抛错崩溃，而不是列出问题。
    numeric = (
        ("BTC_LEVERAGE", BTC_LEVERAGE), ("ETH_LEVERAGE", ETH_LEVERAGE),
        ("DOGE_LEVERAGE", DOGE_LEVERAGE),
        ("BTC_RSI_BUY", BTC_RSI_BUY), ("BTC_RSI_SELL", BTC_RSI_SELL),
        ("ETH_RSI_OVERSELL", ETH_RSI_OVERSELL),
        ("ETH_RSI_OVERBUY", ETH_RSI_OVERBUY),
        ("DOGE_RSI_OB_FAST", DOGE_RSI_OB_FAST),
        ("DOGE_RSI_OB_SLOW", DOGE_RSI_OB_SLOW),
        ("DOGE_RSI_OS_FAST", DOGE_RSI_OS_FAST),
        ("DOGE_RSI_OS_SLOW", DOGE_RSI_OS_SLOW),
        ("BTC_LEVERAGE_MULT", BTC_LEVERAGE_MULT),
        ("ETH_TRADE_USDT", ETH_TRADE_USDT),
        ("DOGE_TRADE_USDT", DOGE_TRADE_USDT),
        ("BTC_TAKE_PROFIT_PCT", BTC_TAKE_PROFIT_PCT),
        ("BTC_STOP_LOSS_PCT", BTC_STOP_LOSS_PCT),
        ("ETH_TAKE_PROFIT_PCT", ETH_TAKE_PROFIT_PCT),
        ("DOGE_TAKE_PROFIT_PCT", DOGE_TAKE_PROFIT_PCT),
        ("ETH_SL_MIN_PCT", ETH_SL_MIN_PCT), ("ETH_SL_MAX_PCT", ETH_SL_MAX_PCT),
        ("DOGE_SL_MIN_PCT", DOGE_SL_MIN_PCT), ("DOGE_SL_MAX_PCT", DOGE_SL_MAX_PCT),
        ("ETH_SL_ATR_MULT", ETH_SL_ATR_MULT), ("DOGE_SL_ATR_MULT", DOGE_SL_ATR_MULT),
        ("ETH_RSI_PERIOD", ETH_RSI_PERIOD), ("ETH_ATR_PERIOD", ETH_ATR_PERIOD),
        ("DOGE_RSI_PERIOD", DOGE_RSI_PERIOD), ("DOGE_ATR_PERIOD", DOGE_ATR_PERIOD),
        ("RSI_KLINE_LIMIT", RSI_KLINE_LIMIT), ("RECV_WINDOW", RECV_WINDOW),
        ("POLL_INTERVAL", POLL_INTERVAL), ("HEARTBEAT_HOURS", HEARTBEAT_HOURS),
        ("BTC_DUST_QTY", BTC_DUST_QTY), ("DOGE_COOLDOWN_MIN", DOGE_COOLDOWN_MIN),
        ("BTC_MAX_TP_RETRY", BTC_MAX_TP_RETRY),
        ("ETH_MAX_TP_RETRY", ETH_MAX_TP_RETRY),
        ("DOGE_MAX_TP_RETRY", DOGE_MAX_TP_RETRY),
        ("BTC_SL_COOLDOWN", BTC_SL_COOLDOWN),
        ("BTC_TRADE_COOLDOWN", BTC_TRADE_COOLDOWN),
        ("ETH_SL_COOLDOWN", ETH_SL_COOLDOWN),
        ("ETH_TRADE_COOLDOWN", ETH_TRADE_COOLDOWN),
        ("DOGE_SL_COOLDOWN", DOGE_SL_COOLDOWN),
        ("DOGE_TRADE_COOLDOWN", DOGE_TRADE_COOLDOWN),
        ("OPEN_FAIL_COOLDOWN", OPEN_FAIL_COOLDOWN),
    )
    non_numeric = False
    for name, v in numeric:
        if not _is_number(v):
            problems.append(f"{name}={v!r} 必须是数字")
            non_numeric = True
        elif not math.isfinite(v):
            problems.append(f"{name}={v} 必须是有限数（不能是 NaN/Inf）")
    if non_numeric:
        # 非数字参与下面的大小比较会直接抛错，先把问题列清返回
        return problems

    # 整数型配置写成小数同样是带病运行：指标周期 14.5 能通过上面的
    # 范围检查，却在 RSI 切片时抛 TypeError（每轮检查异常、永不交易）；
    # 杠杆/K 线条数/recvWindow/重试次数带小数会被币安拒单或 range 抛错。
    for name, v in (("BTC_LEVERAGE", BTC_LEVERAGE),
                    ("ETH_LEVERAGE", ETH_LEVERAGE),
                    ("DOGE_LEVERAGE", DOGE_LEVERAGE),
                    ("ETH_RSI_PERIOD", ETH_RSI_PERIOD),
                    ("ETH_ATR_PERIOD", ETH_ATR_PERIOD),
                    ("DOGE_RSI_PERIOD", DOGE_RSI_PERIOD),
                    ("DOGE_ATR_PERIOD", DOGE_ATR_PERIOD),
                    ("RSI_KLINE_LIMIT", RSI_KLINE_LIMIT),
                    ("RECV_WINDOW", RECV_WINDOW),
                    ("BTC_MAX_TP_RETRY", BTC_MAX_TP_RETRY),
                    ("ETH_MAX_TP_RETRY", ETH_MAX_TP_RETRY),
                    ("DOGE_MAX_TP_RETRY", DOGE_MAX_TP_RETRY)):
        if not isinstance(v, int) or isinstance(v, bool):
            problems.append(f"{name}={v} 必须是整数")

    for name, lev in (("BTC_LEVERAGE", BTC_LEVERAGE),
                      ("ETH_LEVERAGE", ETH_LEVERAGE),
                      ("DOGE_LEVERAGE", DOGE_LEVERAGE)):
        if not (1 <= lev <= 125):
            problems.append(f"{name}={lev} 不在合理范围 1~125")

    if BTC_RSI_BUY >= BTC_RSI_SELL:
        problems.append(f"BTC_RSI_BUY({BTC_RSI_BUY}) 必须小于 BTC_RSI_SELL({BTC_RSI_SELL})")
    if ETH_RSI_OVERSELL >= ETH_RSI_OVERBUY:
        problems.append(f"ETH_RSI_OVERSELL({ETH_RSI_OVERSELL}) 必须小于 ETH_RSI_OVERBUY({ETH_RSI_OVERBUY})")
    if DOGE_RSI_OS_FAST >= DOGE_RSI_OB_FAST or DOGE_RSI_OS_SLOW >= DOGE_RSI_OB_SLOW:
        problems.append("DOGE 超卖阈值必须小于超买阈值（快慢周期均是）")

    if BTC_LEVERAGE_MULT <= 0:
        problems.append(f"BTC_LEVERAGE_MULT={BTC_LEVERAGE_MULT} 必须大于 0")
    if ETH_TRADE_USDT <= 0:
        problems.append(f"ETH_TRADE_USDT={ETH_TRADE_USDT} 必须大于 0")
    if DOGE_ENABLE_TRADE and DOGE_TRADE_USDT <= 0:
        problems.append(f"DOGE_TRADE_USDT={DOGE_TRADE_USDT} 必须大于 0")

    for name, pct in (("BTC_TAKE_PROFIT_PCT", BTC_TAKE_PROFIT_PCT),
                      ("BTC_STOP_LOSS_PCT", BTC_STOP_LOSS_PCT),
                      ("ETH_TAKE_PROFIT_PCT", ETH_TAKE_PROFIT_PCT),
                      ("DOGE_TAKE_PROFIT_PCT", DOGE_TAKE_PROFIT_PCT)):
        if not (0 < pct < 1):
            problems.append(f"{name}={pct} 必须在 (0, 1) 之间（小数，如 0.005=0.5%）")

    for tag, lo, hi in (("ETH", ETH_SL_MIN_PCT, ETH_SL_MAX_PCT),
                        ("DOGE", DOGE_SL_MIN_PCT, DOGE_SL_MAX_PCT)):
        if not (0 < lo < hi < 1):
            problems.append(f"{tag} 止损区间不合理：需 0 < SL_MIN_PCT({lo}) < SL_MAX_PCT({hi}) < 1")

    if POLL_INTERVAL <= 0:
        problems.append(f"POLL_INTERVAL={POLL_INTERVAL} 必须大于 0")
    if not (0 < RECV_WINDOW <= 60000):
        problems.append(f"RECV_WINDOW={RECV_WINDOW} 必须在 1~60000 之间（币安上限 60000）")

    # RSI 阈值本身必须落在 0~100：写成 150 或负数时大小关系仍可能
    # “成立”，但信号永远不会（或永远会）触发，属于带病运行
    for name, v in (("BTC_RSI_BUY", BTC_RSI_BUY), ("BTC_RSI_SELL", BTC_RSI_SELL),
                    ("ETH_RSI_OVERSELL", ETH_RSI_OVERSELL),
                    ("ETH_RSI_OVERBUY", ETH_RSI_OVERBUY),
                    ("DOGE_RSI_OB_FAST", DOGE_RSI_OB_FAST),
                    ("DOGE_RSI_OB_SLOW", DOGE_RSI_OB_SLOW),
                    ("DOGE_RSI_OS_FAST", DOGE_RSI_OS_FAST),
                    ("DOGE_RSI_OS_SLOW", DOGE_RSI_OS_SLOW)):
        if not (0 <= v <= 100):
            problems.append(f"{name}={v} 必须在 0~100 之间")

    # 指标周期至少为 2：周期 0 会让 RSI/ATR 除零抛错，周期 1 算出的
    # RSI 退化为单根涨跌（恒 0/100），都不是可用配置
    for name, p in (("ETH_RSI_PERIOD", ETH_RSI_PERIOD),
                    ("ETH_ATR_PERIOD", ETH_ATR_PERIOD),
                    ("DOGE_RSI_PERIOD", DOGE_RSI_PERIOD),
                    ("DOGE_ATR_PERIOD", DOGE_ATR_PERIOD)):
        if p < 2:
            problems.append(f"{name}={p} 必须至少为 2")

    # K 线条数必须够算指标（BTC 的 EMA RSI 固定周期 14）：条数不够时
    # RSI 永远返回 None，机器人看似在跑、实际永远不交易
    max_period = max(14, ETH_RSI_PERIOD, ETH_ATR_PERIOD,
                     DOGE_RSI_PERIOD, DOGE_ATR_PERIOD)
    if RSI_KLINE_LIMIT < max_period + 1:
        problems.append(f"RSI_KLINE_LIMIT={RSI_KLINE_LIMIT} 太小：至少需要 "
                        f"{max_period + 1} 根 K 线才能算出 RSI/ATR")
    if RSI_KLINE_LIMIT > 1500:
        # 币安 klines 的 limit 上限为 1500，超了请求直接被拒、永不交易
        problems.append(f"RSI_KLINE_LIMIT={RSI_KLINE_LIMIT} 超过币安 klines 上限 1500")

    for tag, mult in (("ETH", ETH_SL_ATR_MULT), ("DOGE", DOGE_SL_ATR_MULT)):
        if not (math.isfinite(mult) and mult > 0):
            problems.append(f"{tag}_SL_ATR_MULT={mult} 必须是大于 0 的有限数")

    # 挂单重试次数至少 1 次：0 次等于止盈永远不尝试挂单、还误报“连续失败”
    for name, n in (("BTC_MAX_TP_RETRY", BTC_MAX_TP_RETRY),
                    ("ETH_MAX_TP_RETRY", ETH_MAX_TP_RETRY),
                    ("DOGE_MAX_TP_RETRY", DOGE_MAX_TP_RETRY)):
        if n < 1:
            problems.append(f"{name}={n} 必须至少为 1")

    for name, s in (("BTC_SL_COOLDOWN", BTC_SL_COOLDOWN),
                    ("BTC_TRADE_COOLDOWN", BTC_TRADE_COOLDOWN),
                    ("ETH_SL_COOLDOWN", ETH_SL_COOLDOWN),
                    ("ETH_TRADE_COOLDOWN", ETH_TRADE_COOLDOWN),
                    ("DOGE_SL_COOLDOWN", DOGE_SL_COOLDOWN),
                    ("DOGE_TRADE_COOLDOWN", DOGE_TRADE_COOLDOWN),
                    ("OPEN_FAIL_COOLDOWN", OPEN_FAIL_COOLDOWN),
                    ("DOGE_COOLDOWN_MIN", DOGE_COOLDOWN_MIN)):
        if s < 0:
            problems.append(f"{name}={s} 不能为负数")
    if HEARTBEAT_HOURS <= 0:
        problems.append(f"HEARTBEAT_HOURS={HEARTBEAT_HOURS} 必须大于 0")
    if BTC_DUST_QTY < 0:
        problems.append(f"BTC_DUST_QTY={BTC_DUST_QTY} 不能为负数")

    # K 线周期字符串必须能被新鲜度守卫解析（15m / 1h 这类格式）：
    # 写错时守卫会静默放行过期数据，等于守卫不存在
    for name, iv in (("BTC_INTERVAL", BTC_INTERVAL),
                     ("ETH_INTERVAL", ETH_INTERVAL),
                     ("DOGE_TF_FAST", DOGE_TF_FAST),
                     ("DOGE_TF_SLOW", DOGE_TF_SLOW)):
        if _interval_ms(iv) is None:
            problems.append(f"{name}={iv!r} 不是可识别的 K 线周期（如 15m / 1h）")

    return problems


# ══════════════════════════════════════════════════════════════════════
#  🔧 初始化：精度 & 账户设置
# ══════════════════════════════════════════════════════════════════════
def _setup_ok(res, benign_codes: tuple[str, ...] = ()) -> bool:
    """账户设置类请求是否算生效。

    成功返回非 None；失败时看币安错误码：-4059（已是单向持仓）、
    -4046（已是全仓）这类“本来就是目标状态”是无害的，算生效；
    其余失败（如有持仓/挂单时切不了模式 -4067/-4068/-4047/-4048）
    是真没切换成功，必须如实告警——旧版这类请求全走 quiet 且不看
    结果，账户停在双向持仓时机器人照常“初始化完成”，之后每笔下单
    都被 -4061 拒掉，人还以为是信号没触发。
    """
    if res is not None:
        return True
    return any(code in _last_api_error for code in benign_codes)


def _valid_precision(value) -> int | None:
    """exchangeInfo 的精度字段是否可信（0~12 的整数）。

    负精度会让 fmt_qty/fmt_price 抛 ValueError，天文数字精度会生成
    垃圾数量串——接口/代理返回异常值时宁可保留内置默认值。
    """
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        v = int(value)
    except (TypeError, ValueError):
        return None
    if isinstance(value, float) and value != v:
        return None
    return v if 0 <= v <= 12 else None


def init():
    global _BTC_QTY_PREC, _BTC_PRICE_PREC, _ETH_QTY_PREC, _ETH_PRICE_PREC
    global _DOGE_QTY_PREC, _DOGE_PRICE_PREC

    info = public_get("/fapi/v1/exchangeInfo")
    symbols = info.get("symbols") if isinstance(info, dict) else None
    if isinstance(symbols, list):
        for s in symbols:
            if not isinstance(s, dict):
                continue
            if s.get("symbol") not in (BTC_SYMBOL, ETH_SYMBOL, DOGE_SYMBOL):
                continue
            qty_prec   = _valid_precision(s.get("quantityPrecision"))
            price_prec = _valid_precision(s.get("pricePrecision"))
            if qty_prec is None or price_prec is None:
                print(f"  ⚠️ {s.get('symbol')} 精度字段异常"
                      f"（qty={s.get('quantityPrecision')!r}, "
                      f"price={s.get('pricePrecision')!r}），保留默认值")
                continue
            if s.get("symbol") == BTC_SYMBOL:
                _BTC_QTY_PREC   = qty_prec
                _BTC_PRICE_PREC = price_prec
                print(f"  BTC 精度: qty={_BTC_QTY_PREC}, price={_BTC_PRICE_PREC}")
            if s.get("symbol") == ETH_SYMBOL:
                _ETH_QTY_PREC   = qty_prec
                _ETH_PRICE_PREC = price_prec
                print(f"  ETH 精度: qty={_ETH_QTY_PREC}, price={_ETH_PRICE_PREC}")
            if s.get("symbol") == DOGE_SYMBOL:
                _DOGE_QTY_PREC   = qty_prec
                _DOGE_PRICE_PREC = price_prec
                print(f"  DOGE 精度: qty={_DOGE_QTY_PREC}, price={_DOGE_PRICE_PREC}")
    else:
        print("  ⚠️ 无法获取精度，使用默认值")

    # 先与服务器对时，避免本地时钟漂移导致签名请求被 -1021 拒单
    sync_server_time()

    if DRY_RUN:
        _sim_reset(DRY_RUN_BALANCE)
        print(f"  🧪 模拟模式：跳过账户设置，模拟资金 ${DRY_RUN_BALANCE:,.0f}，不会真实下单")
        print("  模拟初始化完成")
        return

    setup_warnings: list[str] = []

    # 单向持仓模式（-4059=已是单向，无害；切不过去则下单会被 -4061 拒）
    pos_ok = _setup_ok(signed_request(
        "POST", "/fapi/v1/positionSide/dual",
        {"dualSidePosition": "false"}, quiet=True), ("-4059",))
    if not pos_ok:
        setup_warnings.append(
            f"持仓模式未能切换为单向（{_last_api_error[:120]}）：账户若仍在双向持仓，"
            "下单会被币安以 -4061 拒绝。请先平仓并撤销全部挂单后手动切换，"
            "或确认账户已是单向模式")

    def _set_margin(symbol: str, tag: str):
        # 全仓保证金（-4046=已是全仓，无害；有持仓/挂单时切不了）
        if not _setup_ok(signed_request(
                "POST", "/fapi/v1/marginType",
                {"symbol": symbol, "marginType": "CROSSED"}, quiet=True),
                ("-4046",)):
            setup_warnings.append(
                f"{tag} 保证金模式未能切换为全仓（{_last_api_error[:120]}）："
                "若仍是逐仓，强平距离与预期不同，请平仓撤单后手动切换")

    # BTC 账户设置（杠杆原版漏设，这里补上；不想改可注释掉下一行）
    btc_lev_ok = signed_request("POST", "/fapi/v1/leverage",
                   {"symbol": BTC_SYMBOL, "leverage": BTC_LEVERAGE}) is not None
    _set_margin(BTC_SYMBOL, "BTC")
    # ETH 账户设置
    eth_lev_ok = signed_request("POST", "/fapi/v1/leverage",
                   {"symbol": ETH_SYMBOL, "leverage": ETH_LEVERAGE}) is not None
    _set_margin(ETH_SYMBOL, "ETH")
    # DOGE 账户设置（仅交易模式需要）
    doge_lev_ok = True
    if DOGE_ENABLE_TRADE:
        doge_lev_ok = signed_request("POST", "/fapi/v1/leverage",
                       {"symbol": DOGE_SYMBOL, "leverage": DOGE_LEVERAGE}) is not None
        _set_margin(DOGE_SYMBOL, "DOGE")

    print(f"  BTC 杠杆{'已设置为' if btc_lev_ok else '⚠️ 设置失败，仍为账户原值'} {BTC_LEVERAGE}x（名义仍=余额×{BTC_LEVERAGE_MULT}）")
    print(f"  ETH 杠杆{'已设置为' if eth_lev_ok else '⚠️ 设置失败，仍为账户原值'} {ETH_LEVERAGE}x")
    if DOGE_ENABLE_TRADE:
        print(f"  DOGE 杠杆{'已设置为' if doge_lev_ok else '⚠️ 设置失败，仍为账户原值'} {DOGE_LEVERAGE}x（交易模式）")
    else:
        print("  DOGE 仅预警模式")
    if not (btc_lev_ok and eth_lev_ok and doge_lev_ok):
        logger.warning("部分杠杆设置失败，请检查日志中的 API 返回真因（常见：名义金额超档位上限 -4028）")
    for w in setup_warnings:
        print(f"  ⚠️ {w}")
        logger.warning(f"账户设置未生效：{w}")
    if setup_warnings:
        send_tg("⚠️ *账户设置未完全生效*\n" + "\n".join(f"· {w}" for w in setup_warnings)
                + f"\n{now_str()}")
    print("  账户初始化完成" + ("（有设置未生效，见上）" if setup_warnings else ""))


# ══════════════════════════════════════════════════════════════════════
#  📊 行情 & 指标
# ══════════════════════════════════════════════════════════════════════
_INTERVAL_UNIT_MS = {"m": 60_000, "h": 3_600_000, "d": 86_400_000, "w": 604_800_000}


def _interval_ms(interval: str) -> int | None:
    """K 线周期字符串（如 15m / 1h）换算为毫秒；无法解析返回 None。

    0m / -15m 这类非正周期同样算无法解析：旧版换算出 0/负毫秒能通过
    启动校验，之后 klines 请求被币安拒掉、机器人看似在跑永不交易，
    新鲜度守卫的判据也随之失效。
    """
    try:
        n = int(interval[:-1])
        unit = _INTERVAL_UNIT_MS[interval[-1]]
    except (TypeError, ValueError, KeyError, IndexError):
        return None
    return n * unit if n > 0 else None


def _klines_fresh(data, interval: str, now_ms: int | None = None) -> bool:
    """最后一根 K 线是否足够新（防拿过期行情算信号）。

    交易所维护、代理缓存等情况下 klines 可能返回冻结的旧数据：RSI 会
    停在历史极值上，机器人据此开仓等于按过期信号交易。判据：最后一根
    K 线的开盘时刻距今不超过 2 个周期（当前形成中的一根 + 容错一根），
    且不超前当前时间 1 个周期以上（防时钟/数据异常）。时间基准用经
    服务器校正的 _now_ms()，本地时钟漂移不会误判。周期无法解析时不
    拦截（自定义周期不因守卫失效）；开盘时刻无法解析按结构异常拦截。
    """
    step = _interval_ms(interval)
    if step is None:
        return True
    try:
        open_ms = int(data[-1][0])
    except (TypeError, ValueError, IndexError, KeyError):
        return False
    now = _now_ms() if now_ms is None else now_ms
    return (now - open_ms <= 2 * step) and (open_ms - now <= step)


def _klines_ordered(data) -> bool:
    """K 线开盘时刻是否严格递增。

    代理缓存拼包、接口异常可能返回乱序或重复的 K 线：新鲜度守卫只看
    最后一根，乱序数据算出的 RSI 毫无意义却可能触发开仓。顺序不对
    按脏数据跳过本轮。
    """
    try:
        opens = [int(b[0]) for b in data]
    except (TypeError, ValueError, IndexError, KeyError):
        return False
    return all(b > a for a, b in zip(opens, opens[1:]))


def fetch_closes(symbol: str, interval: str, limit: int = RSI_KLINE_LIMIT) -> list[float] | None:
    data = public_get("/fapi/v1/klines",
                      {"symbol": symbol, "interval": interval, "limit": limit})
    if not data:
        return None
    if not _klines_fresh(data, interval):
        logger.warning(f"K 线数据已过期，跳过本轮 | {symbol} {interval}")
        return None
    if not _klines_ordered(data):
        logger.warning(f"K 线顺序异常（乱序/重复），跳过本轮 | {symbol} {interval}")
        return None
    try:
        closes = [float(b[4]) for b in data]
    except (TypeError, ValueError, IndexError, KeyError):
        # K 线结构异常（接口变更/脏数据）按取不到行情处理：本轮跳过，
        # 绝不让解析异常冒泡打断开仓中途的止盈/止损挂单
        logger.warning(f"K 线数据结构异常，跳过本轮 | {symbol} {interval}")
        return None
    if any(not math.isfinite(c) or c <= 0 for c in closes):
        # NaN/Inf/非正价格会污染 RSI（NaN 比较恒假、信号静默失效），按脏数据跳过
        logger.warning(f"K 线收盘价含非有限或非正值，跳过本轮 | {symbol} {interval}")
        return None
    return closes


def fetch_ohlcv(symbol: str, interval: str, limit: int = RSI_KLINE_LIMIT):
    """返回 (highs, lows, closes)，用于 ATR 计算"""
    data = public_get("/fapi/v1/klines",
                      {"symbol": symbol, "interval": interval, "limit": limit})
    if not data:
        return None, None, None
    if not _klines_fresh(data, interval):
        logger.warning(f"K 线数据已过期，ATR 本轮不可用 | {symbol} {interval}")
        return None, None, None
    if not _klines_ordered(data):
        logger.warning(f"K 线顺序异常（乱序/重复），ATR 本轮不可用 | {symbol} {interval}")
        return None, None, None
    try:
        highs = [float(b[2]) for b in data]
        lows = [float(b[3]) for b in data]
        closes = [float(b[4]) for b in data]
    except (TypeError, ValueError, IndexError, KeyError):
        logger.warning(f"K 线数据结构异常，ATR 本轮不可用 | {symbol} {interval}")
        return None, None, None
    if any(not math.isfinite(v) or v <= 0 for v in highs + lows + closes) \
            or any(h < l for h, l in zip(highs, lows)):
        logger.warning(f"K 线价格含非有限/非正值或高低价倒挂，ATR 本轮不可用 | {symbol} {interval}")
        return None, None, None
    return highs, lows, closes


def calc_rsi_wilder(closes: list[float], period: int = 14) -> float | None:
    """Wilder 平滑 RSI（与 TradingView 默认一致）"""
    if period < 1 or len(closes) < period + 1:
        return None
    if any(not math.isfinite(c) for c in closes):
        return None
    deltas   = [closes[i] - closes[i - 1] for i in range(1, len(closes))]
    gains    = [max(d, 0.0) for d in deltas]
    losses   = [abs(min(d, 0.0)) for d in deltas]
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    for i in range(period, len(gains)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period
    if avg_loss == 0:
        # 全程只涨不跌 → 100；全程毫无涨跌（行情冻结/数据异常）→ 中性 50，
        # 避免把“没动静”误判成超买去触发做空信号
        return 100.0 if avg_gain > 0 else 50.0
    return round(100.0 - 100.0 / (1.0 + avg_gain / avg_loss), 2)


def calc_rsi_ema(closes: list[float], period: int = 14) -> float | None:
    """EWM RSI（com=period-1，与 BTC 原版 pandas ewm 一致）"""
    if period < 1 or len(closes) < period + 1:
        return None
    if any(not math.isfinite(c) for c in closes):
        return None
    df    = pd.Series(closes)
    delta = df.diff()
    up    = delta.clip(lower=0)
    down  = -delta.clip(upper=0)
    rs    = up.ewm(com=period - 1, adjust=False).mean() / \
            down.ewm(com=period - 1, adjust=False).mean()
    rsi   = 100 - (100 / (1 + rs))
    val   = rsi.iloc[-1]
    if pd.isna(val):
        # 全程横盘时涨跌均为 0，RS 为 0/0=NaN：与 Wilder 口径一致
        # 返回中性 50（不触发任何信号），其余 NaN 按算不出处理
        return 50.0 if max(closes) == min(closes) else None
    return round(float(val), 2)


def calc_atr(highs, lows, closes, period: int = 14) -> float | None:
    if period < 1 or not highs or not lows or not closes:
        return None
    if len(highs) != len(lows) or len(highs) != len(closes) or len(closes) < period + 1:
        return None
    if any(not math.isfinite(v) for v in list(highs) + list(lows) + list(closes)):
        return None
    trs = [
        max(highs[i] - lows[i],
            abs(highs[i] - closes[i - 1]),
            abs(lows[i]  - closes[i - 1]))
        for i in range(1, len(closes))
    ]
    return sum(trs[-period:]) / period


def get_mark_price(symbol: str) -> float | None:
    data = public_get("/fapi/v1/premiumIndex", {"symbol": symbol})
    if not data:
        return None
    price = _finite_float(data.get("markPrice") if isinstance(data, dict) else None)
    if price is None:
        logger.warning(f"标记价响应结构异常 | {symbol}")
        return None
    return price if price > 0 else None


# ══════════════════════════════════════════════════════════════════════
#  🧪 模拟交易所（dry-run 专用：内存持仓/挂单/资金，真实行情驱动成交）
#  · 市价单按标记价立即成交；限价止盈单价格触及时按限价成交；
#    STOP_MARKET 按标记价触发、按标记价成交（近似，不含滑点）
#  · 手续费：市价/止损 0.05%、限价 0.02%（近似）；不模拟资金费与强平，
#    模拟结果会比实盘乐观，仅用于验证信号与流程
#  · DRY_RUN 时 signed_request 被硬拦截，任何路径都发不出真实请求
# ══════════════════════════════════════════════════════════════════════
SIM_TAKER_FEE_RATE = 0.0005
SIM_MAKER_FEE_RATE = 0.0002

_sim_balance: float = 0.0
_sim_positions: dict[str, dict] = {}   # symbol -> {"qty": 带符号数量, "entry": 开仓均价}
_sim_orders: dict[int, dict] = {}      # orderId -> 订单 dict
_sim_next_order_id: int = 900_000_000
_sim_last_mark: dict[str, float] = {}


def _sim_reset(balance: float):
    """重置模拟账户（启动与测试用）。"""
    global _sim_balance, _sim_positions, _sim_orders, _sim_next_order_id, _sim_last_mark
    _sim_balance = float(balance)
    _sim_positions = {}
    _sim_orders = {}
    _sim_next_order_id = 900_000_000
    _sim_last_mark = {}


def _sim_new_order(symbol: str, side: str, otype: str, qty: float,
                   price: float = 0.0, stop_price: float = 0.0,
                   close_position: bool = False) -> dict:
    global _sim_next_order_id
    _sim_next_order_id += 1
    order = {
        "orderId": _sim_next_order_id, "symbol": symbol, "side": side,
        "type": otype, "origQty": float(qty), "price": float(price),
        "stopPrice": float(stop_price), "closePosition": close_position,
        "status": "NEW", "avgPrice": 0.0, "executedQty": 0.0,
    }
    _sim_orders[order["orderId"]] = order
    return order


def _sim_apply_fill(symbol: str, side: str, qty: float, price: float,
                    fee_rate: float) -> float:
    """把一笔成交作用到模拟持仓与资金，返回已实现盈亏（不含手续费）。

    qty 为正数数量，side 决定方向。加仓按加权均价更新开仓价；
    减仓/平仓按开仓价结算已实现盈亏；反手余量以成交价为新开仓价。
    仓位归零后，其余挂单失去意义，自动撤销（与币安 reduceOnly 行为一致）。
    """
    global _sim_balance
    pos = _sim_positions.setdefault(symbol, {"qty": 0.0, "entry": 0.0})
    delta = qty if side == "BUY" else -qty
    q, entry = pos["qty"], pos["entry"]
    realized = 0.0
    if q == 0 or (delta > 0) == (q > 0):
        new_abs = abs(q) + abs(delta)
        pos["entry"] = (abs(q) * entry + abs(delta) * price) / new_abs if new_abs else 0.0
        pos["qty"] = q + delta
    else:
        closing = min(abs(q), abs(delta))
        realized = closing * (price - entry) * (1 if q > 0 else -1)
        pos["qty"] = q + delta
        if pos["qty"] == 0:
            pos["entry"] = 0.0
        elif (pos["qty"] > 0) != (q > 0):
            pos["entry"] = price  # 反手余量以成交价开新仓
    _sim_balance += realized - abs(delta) * price * fee_rate
    if pos["qty"] == 0:
        for o in _sim_orders.values():
            if o["symbol"] == symbol and o["status"] == "NEW":
                o["status"] = "CANCELED"
    return realized


def _sim_evaluate_orders(symbol: str, mark_price: float):
    """按标记价检查模拟挂单是否触发成交（限价止盈 / STOP_MARKET 止损）。

    本机器人的挂单都是减仓方向（reduceOnly/closePosition）：方向与持仓
    不匹配的挂单直接撤销，绝不让它变成加仓单。
    """
    for order in list(_sim_orders.values()):
        if order["symbol"] != symbol or order["status"] != "NEW":
            continue
        pos = _sim_positions.get(symbol, {"qty": 0.0})
        side = order["side"]
        reducing = (side == "SELL" and pos["qty"] > 0) or (side == "BUY" and pos["qty"] < 0)
        if not reducing:
            order["status"] = "CANCELED"
            continue
        if order["type"] == "LIMIT":
            hit = mark_price >= order["price"] if side == "SELL" else mark_price <= order["price"]
            if hit:
                qty = min(order["origQty"], abs(pos["qty"]))
                order["status"] = "FILLED"
                order["avgPrice"] = order["price"]
                order["executedQty"] = qty
                _sim_apply_fill(symbol, side, qty, order["price"], SIM_MAKER_FEE_RATE)
                logger.info(f"[模拟] {symbol} 限价单成交 | {side} {qty} @ {order['price']}")
        elif order["type"] == "STOP_MARKET":
            hit = mark_price <= order["stopPrice"] if side == "SELL" else mark_price >= order["stopPrice"]
            if hit:
                qty = abs(pos["qty"]) if order["closePosition"] else min(order["origQty"], abs(pos["qty"]))
                order["status"] = "FILLED"
                order["avgPrice"] = mark_price
                order["executedQty"] = qty
                _sim_apply_fill(symbol, side, qty, mark_price, SIM_TAKER_FEE_RATE)
                logger.info(f"[模拟] {symbol} 止损触发成交 | {side} {qty} @ {mark_price}")


def _sim_mark(symbol: str) -> float | None:
    """取标记价并缓存；取不到时回退到上次标记价（避免误判持仓归零）。"""
    price = get_mark_price(symbol)
    if price:
        _sim_last_mark[symbol] = price
        return price
    return _sim_last_mark.get(symbol)


def _sim_get_position(symbol: str) -> tuple[float, float, float]:
    mark = _sim_mark(symbol)
    if mark:
        _sim_evaluate_orders(symbol, mark)
    pos = _sim_positions.get(symbol, {"qty": 0.0, "entry": 0.0})
    upnl = pos["qty"] * (mark - pos["entry"]) if mark and pos["qty"] else 0.0
    return pos["qty"], pos["entry"], upnl


def _sim_place_market(symbol: str, side: str, qty_str: str,
                      reduce_only: bool = False) -> dict | None:
    mark = _sim_mark(symbol)
    qty = _finite_float(qty_str)
    if not mark or qty is None or qty <= 0:
        # 数量 NaN 时 qty<=0 为 False，旧版会把 NaN 成交进模拟持仓与
        # 资金、整个模拟账户被毒化；非数字字符串则直接抛错
        logger.warning(f"[模拟] 市价单失败（无标记价或数量无效）| {symbol} {side} {qty_str}")
        return None
    if reduce_only:
        pos_qty = _sim_positions.get(symbol, {"qty": 0.0})["qty"]
        qty = min(qty, abs(pos_qty))
        if qty <= 0:
            return None
    order = _sim_new_order(symbol, side, "MARKET", qty)
    order["status"] = "FILLED"
    order["avgPrice"] = mark
    order["executedQty"] = qty
    _sim_apply_fill(symbol, side, qty, mark, SIM_TAKER_FEE_RATE)
    logger.info(f"[模拟] 市价单成交 | {symbol} {side} {qty} @ {mark}")
    return {"orderId": order["orderId"], "status": "FILLED",
            "avgPrice": str(mark), "executedQty": str(qty)}


def _sim_place_limit(symbol: str, side: str, qty_str: str, price_str: str) -> dict | None:
    qty, price = _finite_float(qty_str), _finite_float(price_str)
    if not qty or qty <= 0 or not price or price <= 0:
        # 价格为 0 的限价单会立刻以 0 价“成交”，把模拟资金算成巨亏
        logger.warning(f"[模拟] 限价单失败（数量/价格无效）| {symbol} {side} {qty_str} @ {price_str}")
        return None
    order = _sim_new_order(symbol, side, "LIMIT", qty, price=price)
    logger.info(f"[模拟] 限价单已挂 | {symbol} {side} {qty_str} @ {price_str}")
    return {"orderId": order["orderId"], "status": "NEW"}


def _sim_place_stop(symbol: str, side: str, qty_str: str, stop_price_str: str,
                    close_position: bool = False) -> dict | None:
    stop_price = _finite_float(stop_price_str)
    qty = _finite_float(qty_str) if qty_str else 0.0
    # closePosition 全仓止损不看数量（可为 0）；其余止损数量必须为正，
    # 负数/NaN 挂进去触发时算出的成交量毫无意义
    if not stop_price or stop_price <= 0 or qty is None \
            or (not close_position and qty <= 0):
        logger.warning(f"[模拟] 止损单失败（触发价/数量无效）| {symbol} {side} {qty_str} @ {stop_price_str}")
        return None
    order = _sim_new_order(symbol, side, "STOP_MARKET", qty,
                           stop_price=stop_price,
                           close_position=close_position)
    logger.info(f"[模拟] 止损单已挂 | {symbol} {side} 触发价 {stop_price_str}")
    return {"orderId": order["orderId"], "status": "NEW"}


def _sim_open_orders(symbol: str) -> list[dict]:
    mark = _sim_mark(symbol)
    if mark:
        _sim_evaluate_orders(symbol, mark)
    return [dict(o) for o in _sim_orders.values()
            if o["symbol"] == symbol and o["status"] == "NEW"]


def _sim_cancel_all(symbol: str):
    for o in _sim_orders.values():
        if o["symbol"] == symbol and o["status"] == "NEW":
            o["status"] = "CANCELED"


# ══════════════════════════════════════════════════════════════════════
#  💰 账户 & 持仓查询
# ══════════════════════════════════════════════════════════════════════
def get_usdt_balance() -> float | None:
    """可用 USDT 余额；查询失败返回 None（与“余额为 0”严格区分）。

    旧版失败时返回 0.0：ETH/DOGE 会误报“余额不足”并进入 30 分钟冷却，
    一次网络抖动就可能错过整个信号窗口。调用方拿到 None 时应本轮跳过、
    下轮重试，不发告警、不进冷却。响应结构异常（缺字段/非数字）同样
    按查询失败返回 None，绝不抛错打断开仓中途的挂单流程。
    """
    if DRY_RUN:
        return _sim_balance
    data = signed_request("GET", "/fapi/v2/balance", quiet=True)
    if isinstance(data, list):
        for a in data:
            if isinstance(a, dict) and a.get("asset") == "USDT":
                return _finite_float(a.get("availableBalance"))
    return None


def get_position(symbol: str) -> tuple[float, float, float] | None:
    """返回 (positionAmt, entryPrice, unrealizedPnl)；查询失败返回 None。

    旧版失败时返回 (0, 0, 0)，与“真实空仓”无法区分，后果有二：
    ① 持仓中查询失败 → 被误判“已平仓”，ETH/DOGE 会撤销全部挂单
       （含保护性止损）并误发平仓通知，仓位裸奔；
    ② 空仓判断被污染 → 可能在已有仓位上重复开仓。
    调用方拿到 None 时必须本轮跳过：不更新持仓记忆、不撤单、不开仓。
    响应结构异常（缺字段/非数字）同样按查询失败返回 None。
    """
    if DRY_RUN:
        return _sim_get_position(symbol)
    data = signed_request("GET", "/fapi/v2/positionRisk",
                          {"symbol": symbol}, quiet=True)
    if isinstance(data, list):
        for p in data:
            if isinstance(p, dict) and p.get("symbol") == symbol:
                amt = _finite_float(p.get("positionAmt"))
                entry = _finite_float(p.get("entryPrice"))
                pnl = _finite_float(p.get("unRealizedProfit"))
                if amt is None or entry is None or pnl is None:
                    break
                return (amt, entry, pnl)
    return None


def get_fill_price(symbol: str, order_id: int) -> float:
    """查询成交均价"""
    if DRY_RUN:
        order = _sim_orders.get(order_id)
        return float(order["avgPrice"]) if order else 0.0
    res = signed_request("GET", "/fapi/v1/order",
                         {"symbol": symbol, "orderId": order_id}, quiet=True)
    if isinstance(res, dict):
        price = _finite_float(res.get("avgPrice", 0))
        if price is not None and price > 0:
            return price
    return 0.0


def get_open_orders(symbol: str) -> list[dict] | None:
    """当前挂单列表；查询失败返回 None（与“确实没有挂单”的 [] 区分，
    心跳据此显示“查询失败”而不是误报“无止损单”）。"""
    if DRY_RUN:
        return _sim_open_orders(symbol)
    data = signed_request("GET", "/fapi/v1/openOrders",
                          {"symbol": symbol}, quiet=True)
    # 响应不是列表（结构异常）按查询失败处理，心跳会如实显示“查询失败”
    return data if isinstance(data, list) else None


def _protective_order_state(symbol: str, side: str, otype: str,
                            price_field: str, price_s: str,
                            qty_s: str | None = None) -> bool | None:
    """同方向/同类型/同价格（TP 另同数量）的保护单是否已挂在交易所。

    返回 True=已存在、False=确认不存在、None=挂单查询失败无法确认。
    TP/SL 挂单重试前用它确认上一笔的真实状态：上一笔可能其实已挂上、
    只是响应丢了或返回了非成功状态，盲目重试会挂出第二张同价保护单
    ——多出的 reduceOnly/closePosition 单在仓位平掉后成孤儿单，可能
    误平日后的新仓。价格/数量都对上才算同一张单，旧残单价格不同
    不会被误认成本次保护单。
    """
    orders = get_open_orders(symbol)
    if orders is None:
        return None
    target_price = _finite_float(price_s)
    target_qty = _finite_float(qty_s) if qty_s is not None else None
    if target_price is None or (qty_s is not None and target_qty is None):
        # 目标价/量本身无效时绝不能匹配：旧版与缺字段挂单的 None==None
        # 会误认“保护单已挂出”，重试就此停止、仓位实际没有保护
        return False
    for o in orders:
        if not isinstance(o, dict):
            continue
        if o.get("side") != side or o.get("type") != otype:
            continue
        if _finite_float(o.get(price_field)) != target_price:
            continue
        if qty_s is not None and _finite_float(o.get("origQty")) != target_qty:
            continue
        return True
    return False


def cancel_all_orders(symbol: str) -> bool:
    """撤销该标的全部挂单，返回是否成功。

    旧版不看结果：撤单失败时上层仍宣称“已自动撤销残留挂单”，
    反手/开仓还会带着旧的 closePosition 止损单开新仓——旧止损单
    一旦触发会把新仓一起平掉。现在失败如实返回 False，由调用方
    决定中止开仓或告警人工核对。DELETE 返回成功后还要回读挂单列表
    确认真的撤净：仍有残单、或回读查询失败无法确认，都按撤单失败
    处理（宁可中止开仓进冷却，也不能带着未确认的旧止损单开新仓）。
    """
    global _last_api_error
    if DRY_RUN:
        _sim_cancel_all(symbol)
        return True
    res = signed_request("DELETE", "/fapi/v1/allOpenOrders",
                         {"symbol": symbol}, quiet=True)
    if res is None:
        logger.error(f"撤销全部挂单失败 | {symbol} | 原因={_last_api_error}")
        return False
    remaining = get_open_orders(symbol)
    if remaining is None:
        _last_api_error = f"撤销全部挂单后挂单查询失败，无法确认 {symbol} 残留挂单已撤净"
        logger.error(f"{_last_api_error}，按撤单失败处理")
        return False
    if remaining:
        _last_api_error = f"撤销全部挂单后仍有 {len(remaining)} 笔挂单未撤净（{symbol}）"
        logger.error(f"{_last_api_error}，按撤单失败处理")
        return False
    return True


# ══════════════════════════════════════════════════════════════════════
#  🛒 通用下单原语
# ══════════════════════════════════════════════════════════════════════
def place_market(symbol: str, side: str, qty_str: str,
                 reduce_only: bool = False) -> dict | None:
    if DRY_RUN:
        return _sim_place_market(symbol, side, qty_str, reduce_only)
    params = {
        "symbol":   symbol,
        "side":     side,
        "type":     "MARKET",
        "quantity": qty_str,
    }
    if reduce_only:
        params["reduceOnly"] = "true"
    return signed_request("POST", "/fapi/v1/order", params)


def place_limit_reduce(symbol: str, side: str, qty_str: str,
                       price_str: str) -> dict | None:
    if DRY_RUN:
        return _sim_place_limit(symbol, side, qty_str, price_str)
    params = {
        "symbol":      symbol,
        "side":        side,
        "type":        "LIMIT",
        "quantity":    qty_str,
        "price":       price_str,
        "timeInForce": "GTC",
        "reduceOnly":  "true",
    }
    return signed_request("POST", "/fapi/v1/order", params)


def place_stop_market(symbol: str, side: str, qty_str: str,
                      stop_price_str: str,
                      close_position: bool = False) -> dict | None:
    """
    挂 STOP_MARKET 止损单（标记价触发，避免插针扫损）。
    注意：closePosition=true 时，币安禁止同时传 reduceOnly / quantity，
    否则会被拒单（-1106 Parameter not required）。所以两种模式分开构造参数。
    """
    if DRY_RUN:
        return _sim_place_stop(symbol, side, qty_str, stop_price_str, close_position)
    params = {
        "symbol":      symbol,
        "side":        side,
        "type":        "STOP_MARKET",
        "stopPrice":   stop_price_str,
        "workingType": "MARK_PRICE",     # 标记价触发，避免插针扫损
    }
    if close_position:
        params["closePosition"] = "true"  # 全仓止损，无需指定数量/reduceOnly
    else:
        params["reduceOnly"] = "true"
        params["quantity"]   = qty_str
    return signed_request("POST", "/fapi/v1/order", params)


def _place_protective_with_retry(symbol: str, tag: str, side: str,
                                 otype: str, price_field: str, price_s: str,
                                 qty_s: str | None, max_retry: int,
                                 place_fn) -> bool:
    """带状态确认的保护单（止盈/止损）挂单重试，返回是否已挂出。

    旧版失败就直接重试：上一笔可能其实已挂上、只是响应丢了或返回
    非成功状态，盲目重试会挂出第二张同价保护单，多出的单在仓位
    平掉后成孤儿单，可能误平日后的新仓。现在每次重试前先查挂单
    列表——同方向/同类型/同价格（TP 另同数量）的单已存在就确认
    成功、不再重挂；确认不存在才重试；挂单查询也失败、状态无法
    确认时停止重试并如实告警（宁可缺保护单让人手工补，也不能
    盲目挂出重复单）。最后一笔失败后不再多睡 1 秒才告警/挂止损。
    """
    global _last_api_error
    for attempt in range(max_retry):
        if attempt > 0:
            state = _protective_order_state(symbol, side, otype,
                                            price_field, price_s, qty_s)
            if state is True:
                logger.info(f"{tag} 重试前查单确认保护单已挂出，不重复挂单 | 价格={price_s}")
                return True
            if state is None:
                _last_api_error = (f"{tag} 挂单结果未知且挂单查询失败，"
                                   f"为防重复挂单已停止重试，请人工核对")
                logger.error(_last_api_error)
                return False
        if is_order_ok(place_fn()):
            logger.info(f"{tag} 挂单成功 | 价格={price_s} | attempt={attempt+1}")
            return True
        logger.warning(f"{tag} 挂单失败 attempt={attempt+1} | 原因={_last_api_error}")
        if attempt + 1 < max_retry:
            time.sleep(1)
    return False


# ══════════════════════════════════════════════════════════════════════
#  🛡️ 通用：ATR 动态止损挂单（供 ETH / DOGE 复用）
#  · 成功 → 返回 (True, 状态文案)
#  · 失败 → 记录币安真因到日志 + 发独立高优先级告警，仓位保留（不平仓）
# ══════════════════════════════════════════════════════════════════════
def place_atr_stop_loss(symbol: str, tag: str, tp_side: str, direction: str,
                        fill_price: float, qty_s: str,
                        atr_period: int, atr_mult: float,
                        sl_min_pct: float, sl_max_pct: float,
                        price_prec: int, interval: str,
                        max_retry: int) -> tuple[bool, str]:
    if not (math.isfinite(fill_price) and fill_price > 0):
        # 成交价异常时算不出可信止损价：如实告警人工处理，绝不挂垃圾价单
        logger.critical(f"{tag} 成交价异常（{fill_price}），无法计算止损价")
        send_tg(
            f"🚨🚨 *{tag} 止损缺失告警*\n"
            f"仓位已开但成交价异常（`{fill_price}`），无法计算自动止损价，仓位保留\n"
            f"请尽快登录币安手动设置止损\n{now_str()}"
        )
        return False, "🚨 成交价异常，无法计算止损价，仓位缺少自动止损保护！请尽快手动设置"
    # 计算 ATR 动态止损距离，夹在 [MIN, MAX]：下限防噪音扫损，上限确保远离强平线
    highs, lows, atr_closes = fetch_ohlcv(symbol, interval)
    atr = calc_atr(highs, lows, atr_closes, atr_period)
    if atr and atr > 0:
        sl_dist_pct = (atr * atr_mult) / fill_price
        sl_dist_pct = max(sl_min_pct, min(sl_dist_pct, sl_max_pct))
        atr_note    = f"ATR={atr:.4f}×{atr_mult}"
    else:
        sl_dist_pct = sl_max_pct           # ATR 取不到 → 降级用上限，保证仍有止损
        atr_note    = "ATR不可用→用上限"
        logger.warning(f"{tag} ATR 计算失败，止损距离降级使用上限")

    sl_price   = (fill_price * (1 - sl_dist_pct) if direction == "long"
                  else fill_price * (1 + sl_dist_pct))
    sl_price_s = fmt_price(max(0.00001, sl_price), price_prec)

    sl_ok = _place_protective_with_retry(
        symbol, f"{tag} 止损", tp_side, "STOP_MARKET", "stopPrice",
        sl_price_s, None, max_retry,
        lambda: place_stop_market(symbol, tp_side, qty_s, sl_price_s,
                                  close_position=True))
    if sl_ok:
        return True, (f"🛡️ 止损已挂出，触发价 `{sl_price_s}`"
                      f"（距开仓 {sl_dist_pct*100:.2f}%，{atr_note}）")

    # 全部失败：绝不平仓（持仓可能正常，仅缺自动保护），记真因 + 独立高优先级告警
    logger.critical(f"{tag} 止损挂单全部失败 | 原因={_last_api_error} | 参考价={sl_price_s}")
    send_tg(
        f"🚨🚨 *{tag} 止损缺失告警*\n"
        f"仓位已开但**未挂上自动止损**，仓位保留（不会因挂单失败而平仓）\n"
        f"原因: `{_last_api_error}`\n"
        f"⚠️ 建议手工止损价：`{sl_price_s}`（距开仓 {sl_dist_pct*100:.2f}%）\n"
        f"请尽快登录币安手动设置\n{now_str()}"
    )
    sl_status = (f"🚨 止损挂单失败，仓位缺少自动止损保护！\n"
                 f"原因: `{_last_api_error}`\n"
                 f"⚠️ 建议手工止损价：`{sl_price_s}`（距开仓 {sl_dist_pct*100:.2f}%），请尽快手动设置")
    return False, sl_status


# ══════════════════════════════════════════════════════════════════════
#  🟡 BTC 交易模块
#  · 动态仓位（余额×2.5）+ 限价止盈
#  · 止损：仅计算参考价后发 TG 提醒，不挂任何止损单，由人工处理
#  · 止盈挂不上 → 仅告警，仓位保留（不再紧急平仓）
# ══════════════════════════════════════════════════════════════════════
# BTC 运行时状态
_btc_cooldown_until:     datetime | None = None
_btc_last_known_pos:     float           = 0.0


def _btc_has_position(pos_amt: float) -> bool:
    """是否持有有效 BTC 仓位（灰尘仓位视为无仓，避免锁死信号与刷屏式防爆告警）"""
    return abs(pos_amt) > BTC_DUST_QTY


def _btc_open(side: str, rsi: float):
    """BTC 开仓主流程"""
    global _btc_cooldown_until, _btc_last_known_pos

    side_label = "抄底做多" if side == "BUY" else "摸顶做空"

    # ① 防多开：再次确认无持仓（灰尘仓位视为无仓）
    pos = get_position(BTC_SYMBOL)
    if pos is None:
        # 持仓未知时绝不开仓：查询失败≠空仓，误开会叠加仓位
        logger.warning("BTC 持仓查询失败，本轮跳过开仓（持仓未知，不冒重复开仓风险）")
        return
    pos_amt = pos[0]
    if _btc_has_position(pos_amt):
        msg = (f"🛡️ *BTC 防爆拦截*\n"
               f"RSI={rsi:.1f} 触发，但已持仓 `{pos_amt}`，拦截多开")
        send_tg(msg)
        logger.warning(f"BTC 防爆拦截 | RSI={rsi} | 持仓={pos_amt}")
        _btc_cooldown_until = datetime.now() + timedelta(seconds=BTC_TRADE_COOLDOWN)
        return

    # ② 获取余额 & 计算仓位
    balance = get_usdt_balance()
    if balance is None:
        logger.warning("BTC 余额查询失败，本轮跳过开仓，下轮重试")
        return
    if balance <= 0:
        print("  [BTC] 余额为0，跳过开仓")
        return

    price = get_mark_price(BTC_SYMBOL)
    if not price:
        print("  [BTC] 无法获取价格，跳过开仓")
        return

    target_notional = balance * BTC_LEVERAGE_MULT
    raw_qty         = target_notional / price
    final_qty_f     = floor_qty(raw_qty, _BTC_QTY_PREC)
    final_qty_s     = fmt_qty(final_qty_f, _BTC_QTY_PREC)

    if final_qty_f <= 0:
        print(f"  [BTC] 计算数量为0（余额={balance}），跳过")
        return

    logger.info(f"BTC 准备开单 | side={side} | qty={final_qty_s} | 余额={balance:.2f} | RSI={rsi}")

    # ③ 撤销残留挂单后市价开仓（与 ETH/DOGE 对齐）：手动平仓后遗留的
    #    reduceOnly 止盈单若不撤，会在新仓上按旧价格误平；撤单失败则中止
    if not cancel_all_orders(BTC_SYMBOL):
        send_tg(f"🚨 *BTC 开仓中止：旧挂单撤销失败*\n残留挂单可能误平新仓，请登录币安人工核对\n原因: `{_last_api_error}`\n⏸️ {OPEN_FAIL_COOLDOWN//60} 分钟后重试\n时间: {now_str()}")
        logger.error(f"BTC 开仓前撤单失败，中止开仓 | 原因={_last_api_error}")
        _btc_cooldown_until = datetime.now() + timedelta(seconds=OPEN_FAIL_COOLDOWN)
        return
    order_res = place_market(BTC_SYMBOL, side, final_qty_s)
    if not is_order_ok(order_res):
        send_tg(f"❌ *BTC 开单失败*\nRSI={rsi:.1f} | 原因: `{_last_api_error}`\n⏸️ {OPEN_FAIL_COOLDOWN//60} 分钟后重试")
        logger.error(f"BTC 开单失败 | 原因={_last_api_error} | 响应={order_res}")
        # 失败必须进冷却：持久性拒单（保证金不足/名义太小/密钥失效等）下，
        # 不冷却会在每轮轮询（2 秒）重复下单+刷屏 TG，还锤接口权重
        _btc_cooldown_until = datetime.now() + timedelta(seconds=OPEN_FAIL_COOLDOWN)
        return

    logger.info(f"BTC 开单成功 | orderId={order_res.get('orderId')}")

    # ④ 获取真实成交价
    time.sleep(1)
    actual_entry = get_fill_price(BTC_SYMBOL, order_res["orderId"])
    if actual_entry <= 0:
        actual_entry = price
        logger.warning("BTC 未获取成交价，降级使用标记价")

    # 实际持仓数量（市价单可能部分成交）：reduceOnly 止盈单数量不得超过实际持仓
    pos_after = get_position(BTC_SYMBOL)
    btc_pos_amt = pos_after[0] if pos_after is not None else 0.0
    if pos_after is None:
        logger.warning("BTC 开仓后持仓查询失败，止盈按请求数量挂单")
    tp_qty_s = _tp_sl_qty_s(final_qty_f, abs(btc_pos_amt), _BTC_QTY_PREC)
    if tp_qty_s != final_qty_s:
        logger.info(f"BTC 部分成交 | 请求={final_qty_s} 实际持仓={btc_pos_amt} | 止盈按 {tp_qty_s} 挂单")

    tp_side = "SELL" if side == "BUY" else "BUY"
    tp_price = (actual_entry * (1 + BTC_TAKE_PROFIT_PCT) if side == "BUY"
                else actual_entry * (1 - BTC_TAKE_PROFIT_PCT))
    tp_price_s = fmt_price(tp_price, _BTC_PRICE_PREC)

    # ⑤ 挂止盈（带重试）—— 失败不再紧急平仓，仓位保留
    tp_ok = _place_protective_with_retry(
        BTC_SYMBOL, "BTC 止盈", tp_side, "LIMIT", "price",
        tp_price_s, tp_qty_s, BTC_MAX_TP_RETRY,
        lambda: place_limit_reduce(BTC_SYMBOL, tp_side, tp_qty_s, tp_price_s))
    tp_status = f"🎯 止盈已挂出，目标价 `{tp_price_s}`" if tp_ok else ""

    if not tp_ok:
        # 指标触发的开仓必须保留：止盈挂不上只告警、不平仓
        tp_status = (f"⚠️ 止盈挂单失败（仓位保留，不平仓）\n"
                     f"原因: `{_last_api_error}`\n请关注并按需手工止盈/止损")
        logger.error(f"BTC 止盈全部失败 | 原因={_last_api_error}（仓位保留）")
        send_tg(f"⚠️ *BTC 止盈缺失*\n仓位 `{final_qty_s}` BTC 已开但止盈未挂上，仓位保留\n原因: `{_last_api_error}`\n{now_str()}")

    # ⑥ 计算止损参考价，仅发 TG 提醒，不挂单（手工止损）
    sl_price   = (actual_entry * (1 - BTC_STOP_LOSS_PCT) if side == "BUY"
                  else actual_entry * (1 + BTC_STOP_LOSS_PCT))
    sl_price_s = fmt_price(max(0.1, sl_price), _BTC_PRICE_PREC)
    sl_status  = f"⚠️ 建议手工止损价：`{sl_price_s}`（{BTC_STOP_LOSS_PCT*100:.0f}%）"
    logger.info(f"BTC 止损参考价={sl_price_s}（仅提醒，未挂单）")

    # ⑦ 推送战报
    msg = (
        f"⚡️ *BTC 战报*\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"动作：{side_label}\n"
        f"触发 RSI：`{rsi:.1f}`\n"
        f"成交价：`{actual_entry:.1f}`\n"
        f"数量：`{final_qty_s}` BTC\n"
        f"名义：`~{target_notional:.0f} USDT`（余额×{BTC_LEVERAGE_MULT}）\n"
        f"{tp_status}\n"
        f"{sl_status}\n"
        f"时间：{now_str()}"
    )
    send_tg(msg)

    # 更新状态（持仓记实际成交量，而非请求数量）
    held_f = abs(btc_pos_amt) if abs(btc_pos_amt) > 0 else final_qty_f
    _btc_last_known_pos  = held_f if side == "BUY" else -held_f
    _btc_cooldown_until  = datetime.now() + timedelta(seconds=BTC_TRADE_COOLDOWN)
    print(f"  [BTC] ✅ {side_label} 完成 @ {actual_entry:.1f}")


def check_btc():
    """BTC 检查主入口"""
    global _btc_cooldown_until, _btc_last_known_pos

    # ① 冷却期跳过
    if _btc_cooldown_until and datetime.now() < _btc_cooldown_until:
        return

    # ② 被动检测止盈/止损是否已触发
    pos = get_position(BTC_SYMBOL)
    if pos is None:
        # 查询失败≠已平仓：不更新持仓记忆、不触发平仓检测，本轮跳过
        logger.warning("BTC 持仓查询失败，本轮跳过（不更新持仓记忆）")
        return
    pos_amt = pos[0]
    if _btc_last_known_pos != 0.0 and pos_amt == 0.0:
        logger.info(f"BTC 持仓归零检测：上轮={_btc_last_known_pos} → 本轮=0")
        # 与 ETH/DOGE 对齐：仓位已归零，撤掉残留止盈单，避免留下孤儿单
        # （reduceOnly 孤儿单会在日后手动开仓时误平新仓）
        cancelled = cancel_all_orders(BTC_SYMBOL)
        send_tg(
            f"🔔 *BTC 持仓平仓检测*\n"
            f"上轮持仓: `{_btc_last_known_pos}`\n"
            f"当前持仓: `0`\n"
            f"原因: 止盈成交 / 止损触发 / 手动平仓\n"
            + ("🧹 已自动撤销残留挂单\n" if cancelled else
               f"⚠️ 残留挂单撤销失败，请登录币安人工核对（原因: `{_last_api_error}`）\n")
            + f"⏸️ 启动 {BTC_SL_COOLDOWN//60} 分钟保护性冷却"
        )
        _btc_cooldown_until = datetime.now() + timedelta(seconds=BTC_SL_COOLDOWN)
        _btc_last_known_pos = 0.0
        return
    _btc_last_known_pos = pos_amt

    # ③ 获取 RSI
    closes = fetch_closes(BTC_SYMBOL, BTC_INTERVAL)
    if not closes:
        return
    rsi = calc_rsi_ema(closes)   # BTC 原版用 ewm，保持一致
    if rsi is None or pd.isna(rsi):
        return

    print(f"  BTC 15m RSI = {rsi:.2f}", end="")

    # ④ 信号判断（灰尘仓位视为无仓）
    if rsi <= BTC_RSI_BUY and not _btc_has_position(pos_amt):
        print(" → 超卖，触发做多")
        _btc_open("BUY", rsi)
    elif rsi >= BTC_RSI_SELL and not _btc_has_position(pos_amt):
        print(" → 超买，触发做空")
        _btc_open("SELL", rsi)
    else:
        print()


# ══════════════════════════════════════════════════════════════════════
#  🔵 ETH 交易模块
#  · 恒定 $10,000 名义 + 限价止盈 + 反手逻辑
#  · 止损：自动挂 STOP_MARKET 单（ATR 动态、标记价触发、全仓平仓）
#  · 止盈/止损挂不上 → 仅告警，仓位保留（绝不因挂单失败而平仓）
# ══════════════════════════════════════════════════════════════════════
# ETH 运行时状态
_eth_cooldown_until: datetime | None = None
_eth_last_known_pos: float           = 0.0


def check_eth():
    """ETH 检查主入口（与 BTC check_btc 结构完全对齐）"""
    global _eth_cooldown_until, _eth_last_known_pos

    # ① 冷却期跳过
    if _eth_cooldown_until and datetime.now() < _eth_cooldown_until:
        return

    # ② 被动检测止盈/止损是否已触发
    pos = get_position(ETH_SYMBOL)
    if pos is None:
        # 查询失败≠已平仓：绝不能据此撤单（会撤掉保护性止损），本轮跳过
        logger.warning("ETH 持仓查询失败，本轮跳过（不撤单、不更新持仓记忆）")
        return
    pos_amt, pos_entry, pos_pnl = pos
    if _eth_last_known_pos != 0.0 and pos_amt == 0.0:
        logger.info(f"ETH 持仓归零检测：上轮={_eth_last_known_pos} → 本轮=0")
        # 仓位已归零：撤掉残留的止盈或止损挂单，避免留下孤儿单
        cancelled = cancel_all_orders(ETH_SYMBOL)
        send_tg(
            f"🔔 *ETH 持仓平仓检测*\n"
            f"上轮持仓: `{_eth_last_known_pos:.4f}`\n"
            f"当前持仓: `0`\n"
            f"原因: 止盈成交 / 止损触发 / 手动平仓\n"
            + ("🧹 已自动撤销残留挂单\n" if cancelled else
               f"⚠️ 残留挂单撤销失败，请登录币安人工核对（原因: `{_last_api_error}`）\n")
            + f"⏸️ 启动 {ETH_SL_COOLDOWN//60} 分钟保护性冷却"
        )
        _eth_cooldown_until = datetime.now() + timedelta(seconds=ETH_SL_COOLDOWN)
        _eth_last_known_pos = 0.0
        return
    _eth_last_known_pos = pos_amt

    # ③ 获取 RSI
    closes = fetch_closes(ETH_SYMBOL, ETH_INTERVAL)
    if not closes:
        return
    rsi = calc_rsi_wilder(closes, ETH_RSI_PERIOD)
    if rsi is None:
        return

    print(f"  ETH 15m RSI = {rsi:.2f}", end="")

    has_long  = pos_amt >  0.001
    has_short = pos_amt < -0.001

    # ④ 信号判断（含反手逻辑）
    if rsi < ETH_RSI_OVERSELL:
        if has_long:
            print(" → 同向多仓已存在，跳过")
            return
        if has_short:
            print(" → 超卖，反手：平空 → 开多")
            _eth_reverse(pos_amt, pos_pnl, "long", rsi)
        else:
            print(" → 超卖，触发做多")
            _eth_open("long", rsi)

    elif rsi > ETH_RSI_OVERBUY:
        if has_short:
            print(" → 同向空仓已存在，跳过")
            return
        if has_long:
            print(" → 超买，反手：平多 → 开空")
            _eth_reverse(pos_amt, pos_pnl, "short", rsi)
        else:
            print(" → 超买，触发做空")
            _eth_open("short", rsi)
    else:
        print()


def _eth_reverse(pos_amt: float, pos_pnl: float, new_direction: str, rsi: float):
    """ETH 反手：先市价平旧仓、确认平干净后再开新仓（新仓不重置冷却计时）。

    顺序要点：旧仓的止盈/止损挂单在平仓确认成功之前绝不撤销——旧版先撤单
    再平仓，平仓一旦失败，仓位就失去全部自动保护裸奔。现在先 reduceOnly
    平仓，成功后才撤残单；平仓失败或平后仍有残仓/持仓未知时中止开新仓，
    原止盈/止损继续保护残仓。
    """
    global _eth_last_known_pos, _eth_cooldown_until

    has_long  = pos_amt > 0
    close_side = "SELL" if has_long else "BUY"
    close_res = place_market(ETH_SYMBOL, close_side,
                             fmt_qty(abs(pos_amt), _ETH_QTY_PREC),
                             reduce_only=True)
    if not is_order_ok(close_res):
        send_tg(f"🚨 *ETH 反手平仓失败，中止开仓！*\n原止盈/止损未撤销，仓位仍受保护\n原因: `{_last_api_error}`\n⏸️ {OPEN_FAIL_COOLDOWN//60} 分钟后重试\n时间: {now_str()}")
        logger.error(f"ETH 反手平仓失败（原挂单保留） | 原因={_last_api_error} | 响应={close_res}")
        # 失败进冷却：不冷却会在每轮轮询重复平仓+刷屏 TG（信号未变时尤其明显）
        _eth_cooldown_until = datetime.now() + timedelta(seconds=OPEN_FAIL_COOLDOWN)
        return

    # 平仓已受理：确认真的平干净了再撤残单、开新仓。市价单可能部分成交，
    # 残仓还在时叠加新仓会净额打架；持仓查不到时更不能假设已平仓。
    time.sleep(1)
    pos_after = get_position(ETH_SYMBOL)
    if pos_after is None:
        send_tg(f"🚨 *ETH 反手后持仓未知，中止开新仓！*\n平仓已受理但持仓查询失败，原挂单未撤销，请人工核对\n时间: {now_str()}")
        logger.error("ETH 反手平仓后持仓查询失败，中止开新仓（原挂单保留）")
        _eth_cooldown_until = datetime.now() + timedelta(seconds=OPEN_FAIL_COOLDOWN)
        return
    residual = pos_after[0]
    if abs(residual) > 0.001:
        _eth_last_known_pos = residual
        send_tg(f"🚨 *ETH 反手未平干净，中止开新仓！*\n残仓: `{residual:.4f}` ETH，原止盈/止损未撤销，仓位仍受保护\n时间: {now_str()}")
        logger.error(f"ETH 反手平仓后仍有残仓={residual:.4f}，中止开新仓（原挂单保留）")
        _eth_cooldown_until = datetime.now() + timedelta(seconds=OPEN_FAIL_COOLDOWN)
        return

    if not cancel_all_orders(ETH_SYMBOL):
        # 旧止盈/止损没撤掉就开新仓，旧 closePosition 止损单触发时会
        # 把新仓一起平掉 —— 中止开新仓，人工核对后再继续
        _eth_last_known_pos = 0.0
        send_tg(f"🚨 *ETH 反手撤残单失败，中止开新仓！*\n旧仓已平，但原止盈/止损未撤销，请登录币安人工核对\n原因: `{_last_api_error}`\n⏸️ {OPEN_FAIL_COOLDOWN//60} 分钟后重试\n时间: {now_str()}")
        logger.error(f"ETH 反手平仓后撤残单失败，中止开新仓 | 原因={_last_api_error}")
        _eth_cooldown_until = datetime.now() + timedelta(seconds=OPEN_FAIL_COOLDOWN)
        return
    send_tg(
        f"🔄 *ETH 反手平旧仓*\n"
        f"旧方向: {'多' if has_long else '空'} | 浮盈: `{pos_pnl:+.2f}` USDT\n"
        f"时间: {now_str()}"
    )
    logger.info(f"ETH 反手平仓成功 | 旧持仓={pos_amt:.4f}")
    _eth_last_known_pos = 0.0
    time.sleep(1)

    # 反手开仓，标记 is_reversal=True 避免冷却被重置为30分钟
    _eth_open(new_direction, rsi, is_reversal=True)


def _eth_open(direction: str, rsi: float, is_reversal: bool = False):
    """
    ETH 开仓主流程：
      · 指标触发即开仓；开仓成功后仓位绝不因 TP/SL 挂单失败而被平掉
      · 止盈：限价单 ±0.5%，3次重试，失败→仅告警、仓位保留
      · 止损：STOP_MARKET，ATR 动态（夹在 1%~3%），标记价触发、3次重试
              失败→记录真因+告警、仓位保留
      · 交易后冷却 30 分钟；is_reversal=True 时（反手开仓）不重置冷却
    """
    global _eth_cooldown_until, _eth_last_known_pos

    side      = "BUY"  if direction == "long"  else "SELL"
    tp_side   = "SELL" if direction == "long"  else "BUY"   # 止盈/止损平仓方向
    dir_label = "做多 📈" if direction == "long" else "做空 📉"

    # ① 余额检查（保证金确实不足时无法开仓，这是物理限制，非风控拦截）
    balance  = get_usdt_balance()
    if balance is None:
        # 查询失败≠余额不足：不发告警、不进冷却，下轮重试，避免抖动错过信号
        logger.warning("ETH 余额查询失败，本轮跳过开仓，下轮重试")
        return
    required = ETH_TRADE_USDT / ETH_LEVERAGE
    if balance < required * 1.05:
        send_tg(
            f"⚠️ *ETH 余额不足，无法开仓*\n"
            f"需要保证金: `${required:,.0f}`\n"
            f"可用余额: `${balance:,.0f}`\n"
            f"时间: {now_str()}"
        )
        logger.warning(f"ETH 余额不足 | 需要={required:.0f} | 可用={balance:.0f}")
        # 余额不足也进入交易冷却，避免每轮（2秒）刷屏式重复告警
        _eth_cooldown_until = datetime.now() + timedelta(seconds=ETH_TRADE_COOLDOWN)
        return

    # ② 获取标记价格
    price = get_mark_price(ETH_SYMBOL)
    if not price:
        print("  [ETH] 无法获取价格，跳过")
        return

    qty_f = ETH_TRADE_USDT / price
    qty_s = fmt_qty(qty_f, _ETH_QTY_PREC)
    if floor_qty(qty_f, _ETH_QTY_PREC) <= 0:
        print(f"  [ETH] 计算数量为0（名义={ETH_TRADE_USDT}，价={price}），跳过")
        logger.warning(f"ETH 计算数量为0 | 名义={ETH_TRADE_USDT} | 价={price}")
        return

    # ③ 防多开复查（与 BTC 对齐）：check 阶段的持仓快照到真正下单之间隔着
    #    余额/价格查询，期间持仓可能变化（手动开仓、残仓浮现等）；下单前
    #    最后一刻再确认——持仓未知不开、已有仓位不叠加（反向仓位叠加会净额打架）
    pos_now = get_position(ETH_SYMBOL)
    if pos_now is None:
        logger.warning("ETH 开仓前持仓复查失败，本轮跳过开仓（持仓未知，不冒重复开仓风险）")
        return
    if abs(pos_now[0]) > 0.001:
        send_tg(f"🛡️ *ETH 防爆拦截*\nRSI={rsi:.2f} 触发，但复查发现已有持仓 `{pos_now[0]:.4f}`，拦截多开")
        logger.warning(f"ETH 防爆拦截 | RSI={rsi} | 复查持仓={pos_now[0]:.4f}")
        _eth_last_known_pos = pos_now[0]
        _eth_cooldown_until = datetime.now() + timedelta(seconds=ETH_TRADE_COOLDOWN)
        return

    # ④ 取消旧挂单，市价开仓（撤单失败则中止：残留的 closePosition
    #    止损单会在触发时误平新仓，不能带着它开仓）
    if not cancel_all_orders(ETH_SYMBOL):
        send_tg(f"🚨 *ETH 开仓中止：旧挂单撤销失败*\n残留挂单可能误平新仓，请登录币安人工核对\n原因: `{_last_api_error}`\n⏸️ {OPEN_FAIL_COOLDOWN//60} 分钟后重试\n时间: {now_str()}")
        logger.error(f"ETH 开仓前撤单失败，中止开仓 | 原因={_last_api_error}")
        _eth_cooldown_until = datetime.now() + timedelta(seconds=OPEN_FAIL_COOLDOWN)
        return
    order_res = place_market(ETH_SYMBOL, side, qty_s)
    if not is_order_ok(order_res):
        send_tg(f"❌ *ETH 开单失败*\nRSI={rsi:.2f} | 原因: `{_last_api_error}`\n⏸️ {OPEN_FAIL_COOLDOWN//60} 分钟后重试")
        logger.error(f"ETH 开单失败 | 原因={_last_api_error} | 响应={order_res}")
        # 失败进冷却：持久性拒单下不冷却会每轮重复下单+刷屏 TG
        _eth_cooldown_until = datetime.now() + timedelta(seconds=OPEN_FAIL_COOLDOWN)
        return

    logger.info(f"ETH 开单成功 | orderId={order_res.get('orderId')}")

    # —— 开仓已成功，自此仓位一定保留，下面 TP/SL 全部为“尽力而为” ——

    # ⑤ 获取真实成交价
    time.sleep(1)
    fill_price = get_fill_price(ETH_SYMBOL, order_res["orderId"])
    if fill_price <= 0:
        fill_price = price
        logger.warning("ETH 未获取成交价，降级使用标记价")

    # 实际持仓数量（市价单可能部分成交）：reduceOnly 止盈单数量不得超过实际持仓
    pos_after = get_position(ETH_SYMBOL)
    eth_pos_amt = pos_after[0] if pos_after is not None else 0.0
    if pos_after is None:
        logger.warning("ETH 开仓后持仓查询失败，止盈/止损按请求数量挂单")
    tp_qty_s = _tp_sl_qty_s(qty_f, abs(eth_pos_amt), _ETH_QTY_PREC)
    if tp_qty_s != qty_s:
        logger.info(f"ETH 部分成交 | 请求={qty_s} 实际持仓={eth_pos_amt} | 止盈按 {tp_qty_s} 挂单")

    # ⑥ 计算止盈价（±0.5%，与 BTC 一致）
    tp_price   = (fill_price * (1 + ETH_TAKE_PROFIT_PCT) if direction == "long"
                  else fill_price * (1 - ETH_TAKE_PROFIT_PCT))
    tp_price_s = fmt_price(tp_price, _ETH_PRICE_PREC)

    # ⑦ 挂止盈限价单（3次重试，失败→仅告警、仓位保留、继续挂止损）
    tp_ok = _place_protective_with_retry(
        ETH_SYMBOL, "ETH 止盈", tp_side, "LIMIT", "price",
        tp_price_s, tp_qty_s, ETH_MAX_TP_RETRY,
        lambda: place_limit_reduce(ETH_SYMBOL, tp_side, tp_qty_s, tp_price_s))
    tp_status = f"🎯 止盈已挂出，目标价 `{tp_price_s}`" if tp_ok else ""

    if not tp_ok:
        # 指标触发的开仓必须保留：不平仓，仅告警，并继续尝试挂止损保护
        tp_status = (f"⚠️ 止盈挂单失败（仓位保留，不平仓）\n"
                     f"原因: `{_last_api_error}`")
        logger.error(f"ETH 止盈全部失败 | 原因={_last_api_error}（仓位保留）")
        send_tg(f"⚠️ *ETH 止盈缺失*\n仓位 `{tp_qty_s}` ETH 已开但止盈未挂上，仓位保留\n原因: `{_last_api_error}`\n{now_str()}")

    # ⑧ 挂 ATR 动态止损（失败→记录真因+告警、仓位保留，绝不平仓）
    sl_ok, sl_status = place_atr_stop_loss(
        ETH_SYMBOL, "ETH", tp_side, direction, fill_price, tp_qty_s,
        ETH_ATR_PERIOD, ETH_SL_ATR_MULT, ETH_SL_MIN_PCT, ETH_SL_MAX_PCT,
        _ETH_PRICE_PREC, ETH_INTERVAL, ETH_MAX_TP_RETRY,
    )

    # ⑨ 推送战报
    margin_used = (qty_f * fill_price) / ETH_LEVERAGE
    msg = (
        f"{'🚀' if direction == 'long' else '🔻'} *ETH 战报*\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"动作：{dir_label}\n"
        f"触发 RSI：`{rsi:.2f}`\n"
        f"成交价：`{fill_price:.2f}` USDT\n"
        f"数量：`{qty_s}` ETH\n"
        f"名义：`${qty_f * fill_price:,.0f}`（恒定 ${ETH_TRADE_USDT:,.0f}）\n"
        f"保证金：`${margin_used:,.0f}`（{ETH_LEVERAGE}x 杠杆）\n"
        f"{tp_status}\n"
        f"{sl_status}\n"
        f"时间：{now_str()}"
    )
    send_tg(msg)
    logger.info(f"ETH 开仓完成 | {dir_label} @ {fill_price:.2f} | 止盈成功={tp_ok} | 止损成功={sl_ok}")
    print(f"  [ETH] ✅ {dir_label} @ {fill_price:.2f}（止盈={tp_ok} 止损={sl_ok}）")

    # ⑩ 更新冷却状态（反手开仓时跳过，避免双重冷却；持仓记实际成交量）
    held_f = abs(eth_pos_amt) if abs(eth_pos_amt) > 0 else qty_f
    _eth_last_known_pos = held_f if direction == "long" else -held_f
    if not is_reversal:
        _eth_cooldown_until = datetime.now() + timedelta(seconds=ETH_TRADE_COOLDOWN)


# ══════════════════════════════════════════════════════════════════════
#  🟠 DOGE 交易模块（双周期信号；结构对齐 ETH）
#  · DOGE_ENABLE_TRADE=False 时回退为“仅预警”，行为与旧版一致
#  · 入场条件：15m 与 1h RSI 同时确认（双周期），比单周期更稳健
#  · 止盈/止损/反手/冷却/归零检测 全部与 ETH 对齐
# ══════════════════════════════════════════════════════════════════════
# DOGE 运行时状态
_doge_cooldown_until: datetime | None  = None
_doge_last_known_pos: float            = 0.0
_doge_alert_cooldown: dict[str, float] = {}   # 仅预警模式下的 OB/OS 冷却


def _doge_alert_cooling(key: str) -> bool:
    return (time.time() - _doge_alert_cooldown.get(key, 0)) < DOGE_COOLDOWN_MIN * 60


def _doge_alert_set(key: str):
    _doge_alert_cooldown[key] = time.time()


def check_doge():
    """DOGE 双周期 RSI：交易模式（默认）或仅预警模式"""
    global _doge_cooldown_until, _doge_last_known_pos

    # 交易模式与 check_eth 同构：先看冷却、再查持仓，最后才拉 RSI。
    # 旧版每轮先拉两条 K 线再判冷却，30~60 分钟冷却期里每 2 秒白拉
    # 两次行情（浪费 API 权重）；现在冷却期直接跳过、连行情都不拉。
    if DOGE_ENABLE_TRADE:
        # ① 冷却期跳过
        if _doge_cooldown_until and datetime.now() < _doge_cooldown_until:
            return

        # ② 被动检测止盈/止损是否已触发
        pos = get_position(DOGE_SYMBOL)
        if pos is None:
            # 查询失败≠已平仓：绝不能据此撤单（会撤掉保护性止损），本轮跳过
            logger.warning("DOGE 持仓查询失败，本轮跳过（不撤单、不更新持仓记忆）")
            return
        pos_amt, pos_entry, pos_pnl = pos
        if _doge_last_known_pos != 0.0 and pos_amt == 0.0:
            logger.info(f"DOGE 持仓归零检测：上轮={_doge_last_known_pos} → 本轮=0")
            cancelled = cancel_all_orders(DOGE_SYMBOL)
            send_tg(
                f"🔔 *DOGE 持仓平仓检测*\n"
                f"上轮持仓: `{_doge_last_known_pos:.0f}`\n"
                f"当前持仓: `0`\n"
                f"原因: 止盈成交 / 止损触发 / 手动平仓\n"
                + ("🧹 已自动撤销残留挂单\n" if cancelled else
                   f"⚠️ 残留挂单撤销失败，请登录币安人工核对（原因: `{_last_api_error}`）\n")
                + f"⏸️ 启动 {DOGE_SL_COOLDOWN//60} 分钟保护性冷却"
            )
            _doge_cooldown_until = datetime.now() + timedelta(seconds=DOGE_SL_COOLDOWN)
            _doge_last_known_pos = 0.0
            return
        _doge_last_known_pos = pos_amt

    closes_fast = fetch_closes(DOGE_SYMBOL, DOGE_TF_FAST)
    closes_slow = fetch_closes(DOGE_SYMBOL, DOGE_TF_SLOW)
    if not closes_fast or not closes_slow:
        return

    rsi_fast = calc_rsi_wilder(closes_fast, DOGE_RSI_PERIOD)
    rsi_slow = calc_rsi_wilder(closes_slow, DOGE_RSI_PERIOD)
    if rsi_fast is None or rsi_slow is None:
        return

    print(f"  DOGE 15m RSI={rsi_fast:.2f} | 1h RSI={rsi_slow:.2f}", end="")

    is_ob = rsi_fast > DOGE_RSI_OB_FAST and rsi_slow > DOGE_RSI_OB_SLOW
    is_os = rsi_fast < DOGE_RSI_OS_FAST and rsi_slow < DOGE_RSI_OS_SLOW

    # ───────── 仅预警模式（保留旧行为）─────────
    if not DOGE_ENABLE_TRADE:
        if is_ob:
            print(" → 双周期超买预警")
            if not _doge_alert_cooling("OB"):
                send_tg(
                    f"🔴 *DOGE 双周期超买预警*\n"
                    f"━━━━━━━━━━━━━━━━━━━━━━━\n"
                    f"15m RSI: `{rsi_fast:.2f}` > `{DOGE_RSI_OB_FAST}` ✅\n"
                    f"1h  RSI: `{rsi_slow:.2f}` > `{DOGE_RSI_OB_SLOW}` ✅\n"
                    f"⚠️ 短中期同步过热，注意做多风险\n"
                    f"时间: {now_str()}"
                )
                _doge_alert_set("OB")
        elif is_os:
            print(" → 双周期超卖预警")
            if not _doge_alert_cooling("OS"):
                send_tg(
                    f"🟢 *DOGE 双周期超卖预警*\n"
                    f"━━━━━━━━━━━━━━━━━━━━━━━\n"
                    f"15m RSI: `{rsi_fast:.2f}` < `{DOGE_RSI_OS_FAST}` ✅\n"
                    f"1h  RSI: `{rsi_slow:.2f}` < `{DOGE_RSI_OS_SLOW}` ✅\n"
                    f"⚠️ 短中期同步超跌，关注反弹机会\n"
                    f"时间: {now_str()}"
                )
                _doge_alert_set("OS")
        else:
            print()
        return

    # ───────── 自动交易模式（冷却与持仓已在函数开头处理）─────────
    has_long  = pos_amt >  0.5     # DOGE 数量精度通常为 0，最小 1 DOGE，0.5 作 dust 阈值
    has_short = pos_amt < -0.5

    # ③ 信号判断（含反手逻辑，与 ETH 一致）
    if is_os:
        if has_long:
            print(" → 同向多仓已存在，跳过")
            return
        if has_short:
            print(" → 双周期超卖，反手：平空 → 开多")
            _doge_reverse(pos_amt, pos_pnl, "long", rsi_fast, rsi_slow)
        else:
            print(" → 双周期超卖，触发做多")
            _doge_open("long", rsi_fast, rsi_slow)
    elif is_ob:
        if has_short:
            print(" → 同向空仓已存在，跳过")
            return
        if has_long:
            print(" → 双周期超买，反手：平多 → 开空")
            _doge_reverse(pos_amt, pos_pnl, "short", rsi_fast, rsi_slow)
        else:
            print(" → 双周期超买，触发做空")
            _doge_open("short", rsi_fast, rsi_slow)
    else:
        print()


def _doge_reverse(pos_amt: float, pos_pnl: float, new_direction: str,
                  rsi_fast: float, rsi_slow: float):
    """DOGE 反手：先市价平旧仓、确认平干净后再开新仓（新仓不重置冷却计时）。

    与 ETH 一致：旧仓止盈/止损在平仓确认成功之前绝不撤销，平仓失败或
    平后仍有残仓/持仓未知时中止开新仓，原挂单继续保护残仓。
    """
    global _doge_last_known_pos, _doge_cooldown_until

    has_long   = pos_amt > 0
    close_side = "SELL" if has_long else "BUY"
    close_res = place_market(DOGE_SYMBOL, close_side,
                             fmt_qty(abs(pos_amt), _DOGE_QTY_PREC),
                             reduce_only=True)
    if not is_order_ok(close_res):
        send_tg(f"🚨 *DOGE 反手平仓失败，中止开仓！*\n原止盈/止损未撤销，仓位仍受保护\n原因: `{_last_api_error}`\n⏸️ {OPEN_FAIL_COOLDOWN//60} 分钟后重试\n时间: {now_str()}")
        logger.error(f"DOGE 反手平仓失败（原挂单保留） | 原因={_last_api_error} | 响应={close_res}")
        # 失败进冷却：不冷却会在每轮轮询重复平仓+刷屏 TG（信号未变时尤其明显）
        _doge_cooldown_until = datetime.now() + timedelta(seconds=OPEN_FAIL_COOLDOWN)
        return

    # 平仓已受理：确认真的平干净了再撤残单、开新仓（防部分成交残仓叠新仓）
    time.sleep(1)
    pos_after = get_position(DOGE_SYMBOL)
    if pos_after is None:
        send_tg(f"🚨 *DOGE 反手后持仓未知，中止开新仓！*\n平仓已受理但持仓查询失败，原挂单未撤销，请人工核对\n时间: {now_str()}")
        logger.error("DOGE 反手平仓后持仓查询失败，中止开新仓（原挂单保留）")
        _doge_cooldown_until = datetime.now() + timedelta(seconds=OPEN_FAIL_COOLDOWN)
        return
    residual = pos_after[0]
    if abs(residual) > 0.5:
        _doge_last_known_pos = residual
        send_tg(f"🚨 *DOGE 反手未平干净，中止开新仓！*\n残仓: `{residual:.0f}` DOGE，原止盈/止损未撤销，仓位仍受保护\n时间: {now_str()}")
        logger.error(f"DOGE 反手平仓后仍有残仓={residual:.0f}，中止开新仓（原挂单保留）")
        _doge_cooldown_until = datetime.now() + timedelta(seconds=OPEN_FAIL_COOLDOWN)
        return

    if not cancel_all_orders(DOGE_SYMBOL):
        # 旧止盈/止损没撤掉就开新仓，旧 closePosition 止损单触发时会
        # 把新仓一起平掉 —— 中止开新仓，人工核对后再继续
        _doge_last_known_pos = 0.0
        send_tg(f"🚨 *DOGE 反手撤残单失败，中止开新仓！*\n旧仓已平，但原止盈/止损未撤销，请登录币安人工核对\n原因: `{_last_api_error}`\n⏸️ {OPEN_FAIL_COOLDOWN//60} 分钟后重试\n时间: {now_str()}")
        logger.error(f"DOGE 反手平仓后撤残单失败，中止开新仓 | 原因={_last_api_error}")
        _doge_cooldown_until = datetime.now() + timedelta(seconds=OPEN_FAIL_COOLDOWN)
        return
    send_tg(
        f"🔄 *DOGE 反手平旧仓*\n"
        f"旧方向: {'多' if has_long else '空'} | 浮盈: `{pos_pnl:+.2f}` USDT\n"
        f"时间: {now_str()}"
    )
    logger.info(f"DOGE 反手平仓成功 | 旧持仓={pos_amt:.0f}")
    _doge_last_known_pos = 0.0
    time.sleep(1)

    _doge_open(new_direction, rsi_fast, rsi_slow, is_reversal=True)


def _doge_open(direction: str, rsi_fast: float, rsi_slow: float,
               is_reversal: bool = False):
    """
    DOGE 开仓主流程（与 _eth_open 完全同构）：
      · 指标触发即开仓；开仓成功后仓位绝不因 TP/SL 挂单失败而被平掉
      · 止盈：限价单 ±0.5%，3次重试，失败→仅告警、仓位保留
      · 止损：STOP_MARKET，ATR 动态（夹在 1%~3%），标记价触发、3次重试，失败→告警、仓位保留
    """
    global _doge_cooldown_until, _doge_last_known_pos

    side      = "BUY"  if direction == "long"  else "SELL"
    tp_side   = "SELL" if direction == "long"  else "BUY"
    dir_label = "做多 📈" if direction == "long" else "做空 📉"

    # ① 余额检查
    balance  = get_usdt_balance()
    if balance is None:
        # 查询失败≠余额不足：不发告警、不进冷却，下轮重试，避免抖动错过信号
        logger.warning("DOGE 余额查询失败，本轮跳过开仓，下轮重试")
        return
    required = DOGE_TRADE_USDT / DOGE_LEVERAGE
    if balance < required * 1.05:
        send_tg(
            f"⚠️ *DOGE 余额不足，无法开仓*\n"
            f"需要保证金: `${required:,.0f}`\n"
            f"可用余额: `${balance:,.0f}`\n"
            f"时间: {now_str()}"
        )
        logger.warning(f"DOGE 余额不足 | 需要={required:.0f} | 可用={balance:.0f}")
        _doge_cooldown_until = datetime.now() + timedelta(seconds=DOGE_TRADE_COOLDOWN)
        return

    # ② 获取标记价格
    price = get_mark_price(DOGE_SYMBOL)
    if not price:
        print("  [DOGE] 无法获取价格，跳过")
        return

    qty_f = DOGE_TRADE_USDT / price
    qty_s = fmt_qty(qty_f, _DOGE_QTY_PREC)
    if floor_qty(qty_f, _DOGE_QTY_PREC) <= 0:
        print(f"  [DOGE] 计算数量为0（名义={DOGE_TRADE_USDT}，价={price}），跳过")
        return

    # ③ 防多开复查（与 BTC 对齐）：下单前最后一刻再确认持仓——未知不开、
    #    已有仓位不叠加（反向仓位叠加会净额打架）
    pos_now = get_position(DOGE_SYMBOL)
    if pos_now is None:
        logger.warning("DOGE 开仓前持仓复查失败，本轮跳过开仓（持仓未知，不冒重复开仓风险）")
        return
    if abs(pos_now[0]) > 0.5:
        send_tg(f"🛡️ *DOGE 防爆拦截*\n15m RSI={rsi_fast:.2f} 1h RSI={rsi_slow:.2f} 触发，但复查发现已有持仓 `{pos_now[0]:.0f}`，拦截多开")
        logger.warning(f"DOGE 防爆拦截 | 复查持仓={pos_now[0]:.0f}")
        _doge_last_known_pos = pos_now[0]
        _doge_cooldown_until = datetime.now() + timedelta(seconds=DOGE_TRADE_COOLDOWN)
        return

    # ④ 取消旧挂单，市价开仓（撤单失败则中止：残留的 closePosition
    #    止损单会在触发时误平新仓，不能带着它开仓）
    if not cancel_all_orders(DOGE_SYMBOL):
        send_tg(f"🚨 *DOGE 开仓中止：旧挂单撤销失败*\n残留挂单可能误平新仓，请登录币安人工核对\n原因: `{_last_api_error}`\n⏸️ {OPEN_FAIL_COOLDOWN//60} 分钟后重试\n时间: {now_str()}")
        logger.error(f"DOGE 开仓前撤单失败，中止开仓 | 原因={_last_api_error}")
        _doge_cooldown_until = datetime.now() + timedelta(seconds=OPEN_FAIL_COOLDOWN)
        return
    order_res = place_market(DOGE_SYMBOL, side, qty_s)
    if not is_order_ok(order_res):
        send_tg(f"❌ *DOGE 开单失败*\n15m RSI={rsi_fast:.2f} 1h RSI={rsi_slow:.2f} | 原因: `{_last_api_error}`\n⏸️ {OPEN_FAIL_COOLDOWN//60} 分钟后重试")
        logger.error(f"DOGE 开单失败 | 原因={_last_api_error} | 响应={order_res}")
        # 失败进冷却：持久性拒单下不冷却会每轮重复下单+刷屏 TG
        _doge_cooldown_until = datetime.now() + timedelta(seconds=OPEN_FAIL_COOLDOWN)
        return

    logger.info(f"DOGE 开单成功 | orderId={order_res.get('orderId')}")

    # —— 开仓已成功，自此仓位一定保留，下面 TP/SL 全部为“尽力而为” ——

    # ④ 获取真实成交价
    time.sleep(1)
    fill_price = get_fill_price(DOGE_SYMBOL, order_res["orderId"])
    if fill_price <= 0:
        fill_price = price
        logger.warning("DOGE 未获取成交价，降级使用标记价")

    # 实际持仓数量（市价单可能部分成交）：reduceOnly 止盈单数量不得超过实际持仓
    pos_after = get_position(DOGE_SYMBOL)
    doge_pos_amt = pos_after[0] if pos_after is not None else 0.0
    if pos_after is None:
        logger.warning("DOGE 开仓后持仓查询失败，止盈/止损按请求数量挂单")
    tp_qty_s = _tp_sl_qty_s(qty_f, abs(doge_pos_amt), _DOGE_QTY_PREC)
    if tp_qty_s != qty_s:
        logger.info(f"DOGE 部分成交 | 请求={qty_s} 实际持仓={doge_pos_amt} | 止盈按 {tp_qty_s} 挂单")

    # ⑥ 止盈价
    tp_price   = (fill_price * (1 + DOGE_TAKE_PROFIT_PCT) if direction == "long"
                  else fill_price * (1 - DOGE_TAKE_PROFIT_PCT))
    tp_price_s = fmt_price(tp_price, _DOGE_PRICE_PREC)

    # ⑦ 挂止盈限价单（失败→仅告警、仓位保留）
    tp_ok = _place_protective_with_retry(
        DOGE_SYMBOL, "DOGE 止盈", tp_side, "LIMIT", "price",
        tp_price_s, tp_qty_s, DOGE_MAX_TP_RETRY,
        lambda: place_limit_reduce(DOGE_SYMBOL, tp_side, tp_qty_s, tp_price_s))
    tp_status = f"🎯 止盈已挂出，目标价 `{tp_price_s}`" if tp_ok else ""

    if not tp_ok:
        tp_status = (f"⚠️ 止盈挂单失败（仓位保留，不平仓）\n"
                     f"原因: `{_last_api_error}`")
        logger.error(f"DOGE 止盈全部失败 | 原因={_last_api_error}（仓位保留）")
        send_tg(f"⚠️ *DOGE 止盈缺失*\n仓位 `{tp_qty_s}` DOGE 已开但止盈未挂上，仓位保留\n原因: `{_last_api_error}`\n{now_str()}")

    # ⑧ 挂 ATR 动态止损（失败→记录真因+告警、仓位保留）
    sl_ok, sl_status = place_atr_stop_loss(
        DOGE_SYMBOL, "DOGE", tp_side, direction, fill_price, tp_qty_s,
        DOGE_ATR_PERIOD, DOGE_SL_ATR_MULT, DOGE_SL_MIN_PCT, DOGE_SL_MAX_PCT,
        _DOGE_PRICE_PREC, DOGE_TF_FAST, DOGE_MAX_TP_RETRY,
    )

    # ⑨ 推送战报
    margin_used = (qty_f * fill_price) / DOGE_LEVERAGE
    msg = (
        f"{'🚀' if direction == 'long' else '🔻'} *DOGE 战报*\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"动作：{dir_label}\n"
        f"触发 RSI：15m `{rsi_fast:.2f}` / 1h `{rsi_slow:.2f}`\n"
        f"成交价：`{fill_price:.5f}` USDT\n"
        f"数量：`{qty_s}` DOGE\n"
        f"名义：`${qty_f * fill_price:,.0f}`（设定 ${DOGE_TRADE_USDT:,.0f}）\n"
        f"保证金：`${margin_used:,.0f}`（{DOGE_LEVERAGE}x 杠杆）\n"
        f"{tp_status}\n"
        f"{sl_status}\n"
        f"时间：{now_str()}"
    )
    send_tg(msg)
    logger.info(f"DOGE 开仓完成 | {dir_label} @ {fill_price:.5f} | 止盈成功={tp_ok} | 止损成功={sl_ok}")
    print(f"  [DOGE] ✅ {dir_label} @ {fill_price:.5f}（止盈={tp_ok} 止损={sl_ok}）")

    # ⑩ 更新冷却状态（反手开仓时跳过，避免双重冷却；持仓记实际成交量）
    held_f = abs(doge_pos_amt) if abs(doge_pos_amt) > 0 else qty_f
    _doge_last_known_pos = held_f if direction == "long" else -held_f
    if not is_reversal:
        _doge_cooldown_until = datetime.now() + timedelta(seconds=DOGE_TRADE_COOLDOWN)


# ══════════════════════════════════════════════════════════════════════
#  💓 24 小时心跳
# ══════════════════════════════════════════════════════════════════════
_next_heartbeat = datetime.now() + timedelta(hours=HEARTBEAT_HOURS)

def maybe_heartbeat():
    global _next_heartbeat
    if datetime.now() < _next_heartbeat:
        return
    _next_heartbeat = datetime.now() + timedelta(hours=HEARTBEAT_HOURS)

    balance = get_usdt_balance()
    balance_s = f"${balance:,.2f} USDT" if balance is not None else "⚠️ 查询失败"

    # BTC 持仓
    btc_pos_data = get_position(BTC_SYMBOL)
    if btc_pos_data is None:
        btc_amt = None
        btc_pos = "⚠️ 持仓查询失败"
    else:
        btc_amt, btc_entry, btc_pnl = btc_pos_data
        if abs(btc_amt) > 0.0001:
            btc_pos = (f"{'多' if btc_amt > 0 else '空'} `{abs(btc_amt):.4f}` BTC\n"
                       f"   均价: `{btc_entry:.1f}` | 浮盈: `{btc_pnl:+.2f}` USDT")
        else:
            btc_pos = "空仓 💤"

    # ETH 持仓 & 止损
    eth_pos_data = get_position(ETH_SYMBOL)
    eth_orders = get_open_orders(ETH_SYMBOL)
    if eth_orders is None:
        eth_sl_info = "⚠️ 挂单查询失败"
    else:
        eth_sl_info = "⚠️ 无止损单"
        for o in eth_orders:
            if isinstance(o, dict) and o.get("type") == "STOP_MARKET":
                sp = _finite_float(o.get('stopPrice'))
                eth_sl_info = (f"止损 @ `{sp:.2f}`" if sp is not None
                               else "止损单已挂（触发价未知）")
                break
    if eth_pos_data is None:
        eth_amt = None
        eth_pos = "⚠️ 持仓查询失败"
    else:
        eth_amt, eth_entry, eth_pnl = eth_pos_data
        if abs(eth_amt) > 0.001:
            eth_pos = (f"{'多' if eth_amt > 0 else '空'} `{abs(eth_amt):.4f}` ETH\n"
                       f"   均价: `{eth_entry:.2f}` | 浮盈: `{eth_pnl:+.2f}` USDT\n"
                       f"   {eth_sl_info}")
        else:
            eth_pos = "空仓 💤"

    # DOGE 持仓 & 止损
    if DOGE_ENABLE_TRADE:
        doge_pos_data = get_position(DOGE_SYMBOL)
        doge_orders = get_open_orders(DOGE_SYMBOL)
        if doge_orders is None:
            doge_sl_info = "⚠️ 挂单查询失败"
        else:
            doge_sl_info = "⚠️ 无止损单"
            for o in doge_orders:
                if isinstance(o, dict) and o.get("type") == "STOP_MARKET":
                    sp = _finite_float(o.get("stopPrice"))
                    doge_sl_info = (f"止损 @ `{sp:.5f}`" if sp is not None
                                    else "止损单已挂（触发价未知）")
                    break
        if doge_pos_data is None:
            doge_pos = "⚠️ 持仓查询失败"
        else:
            doge_amt, doge_entry, doge_pnl = doge_pos_data
            if abs(doge_amt) > 0.5:
                doge_pos = (f"{'多' if doge_amt > 0 else '空'} `{abs(doge_amt):.0f}` DOGE\n"
                            f"   均价: `{doge_entry:.5f}` | 浮盈: `{doge_pnl:+.2f}` USDT\n"
                            f"   {doge_sl_info}")
            else:
                doge_pos = "空仓 💤"
    else:
        doge_pos = "仅预警模式"

    msg = (
        f"💓 *24H 系统心跳*\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"可用余额: {balance_s}\n\n"
        f"*BTC 持仓*\n{btc_pos}\n\n"
        f"*ETH 持仓*\n{eth_pos}\n\n"
        f"*DOGE 持仓*\n{doge_pos}\n\n"
        f"🤖 引擎运行正常\n"
        f"时间: {now_str()}"
    )
    send_tg(msg)
    logger.info(f"心跳 | 余额={balance} | BTC={btc_amt} | ETH={eth_amt}")
    print(f"  [心跳] 已发送")


# ══════════════════════════════════════════════════════════════════════
#  🛑 优雅停机（SIGTERM）
# ══════════════════════════════════════════════════════════════════════
# 在服务器上用 systemd / docker / nohup 运行时，停机走的是 SIGTERM，
# 不是 Ctrl+C。旧版只处理 KeyboardInterrupt，SIGTERM 会直接杀掉进程：
# 没有 TG 停机通知、日志也可能来不及落盘，人会以为机器人还活着。
# 这里信号处理只置标志位，不打断正在进行的下单序列；主循环在每轮
# 检查点与轮询等待中响应，收尾（TG 通知+日志）后退出。
_stop_requested = False


def _handle_sigterm(signum, frame):
    global _stop_requested
    _stop_requested = True


def _sleep_interruptible(seconds: float) -> bool:
    """分片睡眠，期间收到停止信号立即返回 True；正常睡满返回 False。"""
    deadline = time.time() + seconds
    while not _stop_requested:
        remaining = deadline - time.time()
        if remaining <= 0:
            return False
        time.sleep(min(1.0, remaining))
    return True


def _shutdown_gracefully():
    """SIGTERM 收尾：终端提示 + TG 停机通知 + 日志落盘，与 Ctrl+C 路径一致。"""
    print("\n⏹ 收到停止信号（SIGTERM），优雅退出")
    send_tg("⏹ *RSI 多标的机器人收到停止信号（SIGTERM），已优雅退出*")
    logger.info("机器人收到 SIGTERM，已优雅退出")


# ══════════════════════════════════════════════════════════════════════
#  🔕 主循环异常告警限流
# ══════════════════════════════════════════════════════════════════════
# 持久性故障（如接口返回结构变化）会让主循环每轮都抛同一异常：旧版每轮
# 都推一条 TG，十几秒一条，刷屏到用户把机器人静音为止。现同一异常
# 30 分钟内只推一次（日志每轮照记），异常内容变化则立即推新告警。
LOOP_ERROR_ALERT_INTERVAL = 1800
_loop_error_last_msg: str = ""
_loop_error_last_alert_ts: float = 0.0


def _should_alert_loop_error(msg: str) -> bool:
    """主循环异常是否值得推 TG：新异常立即推，同异常 30 分钟内只推一次。"""
    global _loop_error_last_msg, _loop_error_last_alert_ts
    now = time.time()
    if msg != _loop_error_last_msg or now - _loop_error_last_alert_ts >= LOOP_ERROR_ALERT_INTERVAL:
        _loop_error_last_msg = msg
        _loop_error_last_alert_ts = now
        return True
    return False


def _run_guarded(label: str, fn) -> bool:
    """隔离运行一轮单标的检查：异常只影响该标的，不连累其他标的。

    旧版主循环把 check_btc/check_eth/check_doge 串在同一个 try 里：
    BTC 检查抛一次异常，ETH/DOGE 本轮就全部跳过；若异常是持久性的
    （如某标的接口结构变化），另外两个标的的持仓监测、归零检测与
    反手逻辑会一直陪绑停摆，直到故障标的被修好。现在每个标的单独
    兜底：异常记日志（带堆栈）+ 按既有限流规则推 TG（告警带标的名，
    同标的同异常 30 分钟只推一次），其余标的照常检查。返回是否成功。
    """
    try:
        fn()
        return True
    except Exception as e:
        print(f"  ❌ {label} 检查异常: {_redact_secrets(e)}")
        _log_exception_redacted(f"{label} 检查异常: {e}")
        if _should_alert_loop_error(f"{label}: {_redact_secrets(e)}"):
            send_tg(f"⚠️ *{label} 检查异常*\n`{_redact_secrets(e)}`\n"
                    f"（其他标的检查不受影响；同类异常 {LOOP_ERROR_ALERT_INTERVAL // 60} 分钟内不再重复提醒，详见日志）\n"
                    f"{now_str()}")
        return False


# ══════════════════════════════════════════════════════════════════════
#  🚀 主循环
# ══════════════════════════════════════════════════════════════════════
def run():
    print("=" * 64)
    print("  币安合约 RSI 多标的机器人  V3.3")
    print("  BTC 自动交易 | ETH 自动交易 | DOGE " +
          ("自动交易" if DOGE_ENABLE_TRADE else "仅预警"))
    print("  原则：指标触发即开仓；止盈/止损挂单失败只告警、不平仓")
    if DRY_RUN:
        print("  🧪 模拟模式（dry-run）：真实行情驱动模拟成交，绝不真实下单")
    print("=" * 64)
    logger.info("机器人启动")

    # 注册 SIGTERM 处理（systemd/docker 停机）；非主线程等场景注册失败不影响运行
    try:
        signal.signal(signal.SIGTERM, _handle_sigterm)
    except (ValueError, OSError) as e:
        logger.warning(f"SIGTERM 处理注册失败（仍可用 Ctrl+C 停止）: {e}")

    problems = validate_config()
    if problems:
        for p in problems:
            print(f"  ❌ 配置问题：{p}")
            logger.error(f"配置问题：{p}")
        print("  请修正以上配置后重新启动。")
        return
    if ENABLE_TG and (not TG_BOT_TOKEN or not TG_CHAT_ID):
        # BTC 止损只有 TG 提醒这一条通道，TG 没配好等于没有止损提醒 —— 必须显眼提示
        print("  ⚠️ ENABLE_TG=True 但 TG_BOT_TOKEN/TG_CHAT_ID 未设置：Telegram 告警将发不出去，"
              "BTC 止损提醒也收不到。不需要 TG 请把 ENABLE_TG 设为 False（或环境变量 ENABLE_TG=0）。")
        logger.warning("TG 未配置：告警（含 BTC 止损提醒）将无法送达")

    print("  初始化中...")
    init()

    doge_line = (
        f"*DOGE 自动交易*\n"
        f"  15m<{DOGE_RSI_OS_FAST} & 1h<{DOGE_RSI_OS_SLOW} → 做多 | "
        f"15m>{DOGE_RSI_OB_FAST} & 1h>{DOGE_RSI_OB_SLOW} → 做空\n"
        f"  仓位: ${DOGE_TRADE_USDT:,.0f} | {DOGE_LEVERAGE}x杠杆 | 止盈:{DOGE_TAKE_PROFIT_PCT*100:.1f}%\n"
        f"  止损: ATR 动态 STOP_MARKET（{DOGE_SL_MIN_PCT*100:.0f}%~{DOGE_SL_MAX_PCT*100:.0f}%）\n\n"
    ) if DOGE_ENABLE_TRADE else (
        f"*DOGE 预警*（不交易）\n"
        f"  15m>{DOGE_RSI_OB_FAST} & 1h>{DOGE_RSI_OB_SLOW} → 超买\n"
        f"  15m<{DOGE_RSI_OS_FAST} & 1h<{DOGE_RSI_OS_SLOW} → 超卖\n\n"
    )

    startup_msg = (
        f"🤖 *RSI 多标的机器人 V3.3 已上线*\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"⚙️ 原则：指标触发即开仓；止盈/止损挂单失败只告警、不平仓\n\n"
        f"*BTC 自动交易*\n"
        f"  15m RSI ≤{BTC_RSI_BUY} → 做多 | ≥{BTC_RSI_SELL} → 做空\n"
        f"  仓位: 余额×{BTC_LEVERAGE_MULT} | 止盈:{BTC_TAKE_PROFIT_PCT*100:.1f}%\n"
        f"  止损: 仅提醒参考价 ±{BTC_STOP_LOSS_PCT*100:.0f}%，需人工手动操作\n\n"
        f"*ETH 自动交易*\n"
        f"  15m RSI <{ETH_RSI_OVERSELL} → 做多 | >{ETH_RSI_OVERBUY} → 做空\n"
        f"  仓位: 恒定 ${ETH_TRADE_USDT:,.0f} | {ETH_LEVERAGE}x杠杆 | 止盈:{ETH_TAKE_PROFIT_PCT*100:.1f}%\n"
        f"  止损: ATR 动态 STOP_MARKET（{ETH_SL_MIN_PCT*100:.0f}%~{ETH_SL_MAX_PCT*100:.0f}%，标记价触发）\n\n"
        f"{doge_line}"
        f"轮询间隔: {POLL_INTERVAL}s"
    )
    if DRY_RUN:
        startup_msg = (f"🧪 *模拟模式（dry-run）*：以下均为模拟成交，不会真实下单\n"
                       f"模拟资金 ${DRY_RUN_BALANCE:,.0f} 起步\n\n" + startup_msg)
    print(startup_msg.replace("*", "").replace("`", ""))
    send_tg(startup_msg)

    last_time_sync = time.time()
    while True:
        try:
            if _stop_requested:
                _shutdown_gracefully()
                break

            ts = datetime.now().strftime("%H:%M:%S")
            print(f"\n[{ts}] ── 轮询开始 ──")

            # 单标的隔离：任一标的检查异常只跳过它自己，其他标的与
            # 心跳照常运行（见 _run_guarded）
            _run_guarded("BTC", check_btc)
            _run_guarded("ETH", check_eth)
            _run_guarded("DOGE", check_doge)
            _run_guarded("心跳", maybe_heartbeat)

            # 每小时与服务器重新对时，抵消本地时钟漂移
            if time.time() - last_time_sync > 3600:
                sync_server_time()
                last_time_sync = time.time()

            if _stop_requested or _sleep_interruptible(POLL_INTERVAL):
                _shutdown_gracefully()
                break

        except KeyboardInterrupt:
            print("\n⏹ 收到停止信号")
            send_tg("⏹ *RSI 多标的机器人已手动停止*")
            logger.info("机器人手动停止")
            break
        except Exception as e:
            print(f"  ❌ 主循环异常: {_redact_secrets(e)}")
            _log_exception_redacted(f"主循环异常: {e}")
            # 同一异常 30 分钟内只推一次 TG（日志每轮照记），防刷屏
            if _should_alert_loop_error(_redact_secrets(e)):
                send_tg(f"⚠️ *主循环异常*\n`{_redact_secrets(e)}`\n"
                        f"（同类异常 {LOOP_ERROR_ALERT_INTERVAL // 60} 分钟内不再重复提醒，详见日志）\n"
                        f"{now_str()}")
            _sleep_interruptible(15)


if __name__ == "__main__":
    run()
