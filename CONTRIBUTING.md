# Contributing

Thanks for your interest in improving **binance-rsi-futures-bot**. Issues and pull requests are welcome.

## Ground rules

- **Never commit real API keys, secrets, or tokens.** Use environment variables or a local `.env` file (see `.env.example`). If you find a credential in the history, report it privately instead of quoting it.
- **Test with dry-run mode first.** `DRY_RUN=1 python rsi_bot_v3.py` runs the full strategy against live market data with simulated fills and hard-blocks every signed request, so it can never place a real order.
- Keep changes focused: one fix or feature per pull request.

## Reporting bugs

Open an issue with:

- What you expected vs. what happened
- The relevant log lines from `rsi_bot_v3.log` (redact any keys or account IDs)
- Your Python version and OS
- Whether it reproduces in dry-run mode

## Development setup

```bash
git clone https://github.com/jankin8/binance-rsi-futures-bot.git
cd binance-rsi-futures-bot
pip install -r requirements.txt
python -m unittest discover -s tests -v   # all tests must pass
```

## Pull requests

1. Fork the repo and create a branch from `main`.
2. Add or update tests for behavior changes — the test suite covers indicators, retry/backoff logic, config validation, and the dry-run simulation engine.
3. Run the full test suite and a syntax check (`python -m py_compile rsi_bot_v3.py`).
4. Describe what changed and why. For strategy changes, explain the expected effect on entries, exits, and risk.

Changes that increase default risk exposure (default leverage or position sizing) need a strong justification and will be reviewed carefully; safety improvements, bug fixes, and test coverage are always welcome.

## Security issues

If you find a vulnerability (especially anything involving credential handling or order placement), please report it privately via a GitHub security advisory or by contacting the maintainer directly instead of opening a public issue.

---

中文说明：欢迎提 issue 和 PR。提 PR 前请跑通全部单元测试；切勿提交真实密钥；策略改动请先用 dry-run 模拟模式验证。
