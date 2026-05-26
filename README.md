# Quota Bot

Telegram bot that monitors LLM API account balances and sends threshold alerts.

## Features

- Monitors new-api (LLMoxy) and sub2api provider balances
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

2. Set environment variables for passwords and tokens:

| Environment Variable | Description |
|---------------------|-------------|
| `QUOTA_BOT_TOKEN` | Telegram bot token |
| `NEWAPI_MAIN_ACCOUNT_A_PASSWORD` | new-api account password |
| `NEWAPI_MAIN_ACCOUNT_B_PASSWORD` | new-api account password |
| `NEWAPI_MAIN_ACCOUNT_B_ACCESS_TOKEN` | optional new-api access token |
| `NEWAPI_SECONDARY_ACCOUNT_C_PASSWORD` | new-api account password |
| `SUB2API_US_ACCOUNT_D_PASSWORD` | sub2api account password |
| `SUB2API_US_ACCOUNT_E_PASSWORD` | sub2api account password |

## Threshold Configuration

**IMPORTANT**: Threshold units differ between providers.

- **new-api thresholds**: Use **raw quota** (integer), NOT USD. Default QuotaPerUnit is 500,000 = $1 USD. Example: threshold `500000` means alert when quota <= 500,000 (approx $1.00 USD).

- **sub2api thresholds**: Use **USD balance** (float). Example: threshold `10.0` means alert when balance <= $10.00 USD.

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

**IMPORTANT**: Never commit `config.json` or state files to version control. They may contain:
- Telegram bot token references (via env var names)
- Account password references (via env var names)

Best practices:
- Store secrets in environment variables, not in the JSON config file
- Use `.env` files or a secret manager for production deployments
- Add `config.json` and `*.state.json` to `.gitignore`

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
