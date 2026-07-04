# Quota Bot

Telegram bot that monitors LLM API account balances and sends threshold alerts.

## Features

- Monitors new-api (LLMoxy), sub2api, and xixi-api provider balances
- Telegram notifications for low balance, daily reminders, and recovery
- Configurable thresholds per account
- Persistent alert state across restarts
- Deduplication: one alert per crossing, one daily reminder per day
- Automatic token refresh and relogin on expiry
- Access control: only authorized chat can use bot commands

## Requirements

- Python >= 3.11

## Installation

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

## Configuration

1. Copy `config.example.json` to `config.json`:

```bash
cp config.example.json config.json
```

2. Set environment variables for the Telegram bot token and edit `config.json` to fill in your account credentials directly. Only the Telegram bot token stays as an env-var reference (via `telegram.bot_token_env`); all provider account credentials (passwords, access tokens, API keys) are now stored in plaintext in `config.json`.

| Environment Variable | Description |
|---------------------|-------------|
| `QUOTA_BOT_TOKEN` | Telegram bot token (the only env var you need) |

## Threshold Configuration

**IMPORTANT**: Threshold units differ between providers.

- **new-api thresholds**: Use **raw quota** (integer), NOT USD. Default QuotaPerUnit is 500,000 = $1 USD. Example: threshold `500000` means alert when quota <= 500,000 (approx $1.00 USD).

- **sub2api thresholds**: Use **USD balance** (float). Example: threshold `10.0` means alert when balance <= $10.00 USD.

- **xixi-api thresholds**: Use the **native balance value** the API reports (NOT converted). Compared directly with `<=`. Unit defaults to `USD`; the actual unit is whatever the API returns. Example: threshold `5.0` means alert when balance <= 5.0 in the API-reported unit (typically USD).

Do NOT convert new-api quota to USD for threshold setting -- the comparison is always in provider-native units.

## Dry Run (Config Validation)

Validate your configuration without starting the bot:

```bash
python -m quota_bot --config config.json --dry-run-config
```

## Running the Bot

```bash
python -m quota_bot --config config.json
```

## Bot Commands

- `/balance <instance> <account>` -- Check specific account balance
- `/balances` -- Check all account balances
- `/status` -- Show monitoring status
- `/help` -- Show help message

## Development

```bash
# Run tests
python -m pytest

# Lint
python -m ruff check .

# Format
python -m ruff format .
```

## Architecture

| File | Purpose |
|------|---------|
| `config.py` | Pydantic config models and loader |
| `providers/new_api.py` | NewApiClient (login, balance, status) |
| `providers/sub2api.py` | Sub2ApiClient (login, balance, refresh) |
| `providers/xixi_api.py` | XixiApiClient (bare API key balance, multi-endpoint fallback) |
| `alerts.py` | AlertEngine (threshold comparison, event emission) |
| `state.py` | Persistent alert state (JSON) |
| `monitor.py` | Monitoring orchestration (periodic checks) |
| `telegram_bot.py` | Telegram bot handlers and message formatting |
| `app.py` | Application lifecycle (startup, shutdown) |

## v1 Limitations

- No Docker support (local process only)
- No sub2api 2FA support (accounts with 2FA enabled will be skipped)
- No new-api Cookie Session auth (lm_ token or access token only)
- No dashboard or web UI
- No multi-chat support (single allowed_chat_id)

## State File

The bot stores alert state in a JSON file (configured via `state.path`). This file tracks:
- Which accounts are currently LOW
- When the last low crossing, daily reminder, and recovery occurred
- Consecutive failure count for each account

The state file is saved after every check cycle. If the file is corrupted on startup, the bot will exit with a clear error. State persistence ensures alerts are not duplicated across restarts.

## Logging

The bot logs to stdout/stderr using Python's `logging` module at INFO level. Log messages include:
- Balance check results (identity key, balance, threshold)
- Alert events emitted (type, identity key)
- Provider errors (sanitized — no secrets)
- Startup/shutdown lifecycle events

Logs are sanitized: no passwords, tokens, cookies, or API keys appear in log output.

## Protecting Secrets

**IMPORTANT**: `config.json` now contains ALL provider account credentials (passwords, access tokens, API keys) in **plaintext**. It is gitignored and **must NEVER be committed to version control**.

- The only env-var-based secret is the Telegram bot token (via `telegram.bot_token_env`).
- Every provider account password, access token, and API key is stored as a plaintext string field directly in `config.json`.
- `config.json` is already in `.gitignore` — keep it that way and treat it like a secrets file.
- Use `chmod 600` (or your secret manager of choice) to lock down the file on the host.
- Back up `config.json` separately and securely; if leaked, rotate every credential listed in it.

## Finding Your Telegram Chat ID

When an unauthorized user sends a message to the bot, it replies with "⛔ Unauthorized" and logs the chat ID. To find your allowed chat ID:

1. Start the bot with a placeholder `allowed_chat_id` (e.g., `-1`)
2. Send a message to the bot from your Telegram account
3. Check the bot logs for the denied chat ID
4. Update `allowed_chat_id` in your config file with the correct ID
5. Restart the bot

For private chats, the chat ID is a positive number. For group chats, it's a negative number.

## License

MIT
