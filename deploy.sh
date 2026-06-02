#!/usr/bin/env bash
set -euo pipefail

# ── Configuration ────────────────────────────────────────────────────────────
REPO_URL="git@github.com:KexiChanProjectAI/quota-bot.git"
INSTALL_DIR="/opt/quota-bot"
SYSTEMD_SERVICE="quota-bot.service"
SYSTEMD_DIR="/etc/systemd/system"
ENV_DIR="/etc/quota-bot"
ENV_FILE="${ENV_DIR}/env"
CONFIG_FILE="${INSTALL_DIR}/config.json"
PYTHON="/usr/bin/python3"

# ── Colors ───────────────────────────────────────────────────────────────────
RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; NC='\033[0m'
info()  { echo -e "${GREEN}[INFO]${NC} $1"; }
warn()  { echo -e "${YELLOW}[WARN]${NC} $1"; }
err()   { echo -e "${RED}[ERR]${NC} $1"; exit 1; }

# ── Pre-flight Checks ───────────────────────────────────────────────────────
[[ $EUID -eq 0 ]] || err "Must run as root (sudo)"
command -v git  >/dev/null 2>&1 || err "git not found"
command -v $PYTHON >/dev/null 2>&1 || err "python3 not found"

# ── Clone / Update Repo ──────────────────────────────────────────────────────
if [[ -d "$INSTALL_DIR/.git" ]]; then
    info "Repository exists at $INSTALL_DIR, pulling latest..."
    git -C "$INSTALL_DIR" pull
else
    info "Cloning repository to $INSTALL_DIR..."
    git clone "$REPO_URL" "$INSTALL_DIR"
fi

# ── Install Python Dependencies ──────────────────────────────────────────────
info "Installing Python dependencies..."
if [[ ! -d "${INSTALL_DIR}/.venv" ]]; then
    $PYTHON -m venv "${INSTALL_DIR}/.venv"
fi
source "${INSTALL_DIR}/.venv/bin/activate"
pip install -q -e "${INSTALL_DIR}"
deactivate

# ── Create Environment File ──────────────────────────────────────────────────
info "Creating env file at $ENV_FILE..."
mkdir -p "$ENV_DIR"

cat > "$ENV_FILE" << 'ENVEOF'
# ============================================================
# Quota Bot - Environment Variables
# Set your secrets here. This file must be root-readable only.
# ============================================================

# Telegram bot token
QUOTA_BOT_TOKEN="8810211818:AAH3ZQtZWCk2ISs0kD9DD4CIfskgscDtUsw"

# mdkj.lol — sub2api
SUB2API_MDKJ_PASSWORD="UxZArVpAQ22tk8Q"

# xixiapi.cc — sub2api
SUB2API_XIXIAPI_PASSWORD="eKaGVvEQtZKyem6"

# zzshu.cc — new-api (old one-api fork, requires new-api-user header)
NEWAPI_ZZSHU_PASSWORD="AYfwxyUrYtD9Lg5"

# api.proxy-ai.tech — new-api (old one-api fork)
PROXY_AI_PASSWORD="3P2q66ASVsaEfDQ"

# sub.kedaya.xyz — sub2api
KEDAYA_PASSWORD="ud..iniPRRv59tX"
ENVEOF

chmod 600 "$ENV_FILE"
chown -R root:root "$ENV_DIR"
info "Env file created (root-only access)"

# ── Create Config ────────────────────────────────────────────────────────────
info "Creating config at $CONFIG_FILE..."

# Write config with env var references
cat > "$CONFIG_FILE" << 'CONFEOF'
{
  "telegram": {
    "bot_token_env": "QUOTA_BOT_TOKEN",
    "allowed_chat_id": -5210324729
  },
  "schedule": {
    "check_interval_seconds": 600,
    "daily_reminder_time": "09:00"
  },
  "timezone": "Asia/Shanghai",
  "state": {
    "path": "/opt/quota-bot/state.json"
  },
  "providers": [
    {
      "provider_type": "sub2api",
      "instance_name": "mdkj",
      "accounts": [
        {
          "account_name": "mdkj-main",
          "base_url": "https://mdkj.lol",
          "email": "zenkethu@gmail.com",
          "password_env": "SUB2API_MDKJ_PASSWORD",
          "threshold": 0.04
        }
      ]
    },
    {
      "provider_type": "sub2api",
      "instance_name": "xixiapi",
      "accounts": [
        {
          "account_name": "xixiapi-main",
          "base_url": "https://xixiapi.cc",
          "email": "xixigpt@zenkexi.com",
          "password_env": "SUB2API_XIXIAPI_PASSWORD",
          "threshold": 0.04
        }
      ]
    },
    {
      "provider_type": "new-api",
      "instance_name": "zzshu",
      "accounts": [
        {
          "account_name": "zzshu-main",
          "base_url": "https://zzshu.cc",
          "username": "zenkexi",
          "password_env": "NEWAPI_ZZSHU_PASSWORD",
          "threshold": 15000
        }
      ]
    },
    {
      "provider_type": "new-api",
      "instance_name": "proxy-ai",
      "accounts": [
        {
          "account_name": "proxy-ai-main",
          "base_url": "https://api.proxy-ai.tech",
          "username": "zenkexi",
          "password_env": "PROXY_AI_PASSWORD",
          "threshold": 25000
        }
      ]
    },
    {
      "provider_type": "sub2api",
      "instance_name": "kedaya",
      "accounts": [
        {
          "account_name": "kedaya-main",
          "base_url": "https://sub.kedaya.xyz",
          "email": "kedaya@zenkexi.com",
          "password_env": "KEDAYA_PASSWORD",
          "threshold": 10.0
        }
      ]
    }
  ]
}
CONFEOF

chmod 644 "$CONFIG_FILE"

# ── Create Systemd Unit ──────────────────────────────────────────────────────
info "Creating systemd unit at ${SYSTEMD_DIR}/${SYSTEMD_SERVICE}..."

cat > "${SYSTEMD_DIR}/${SYSTEMD_SERVICE}" << 'UNITEOF'
[Unit]
Description=Quota Bot - LLM API Balance Monitor
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=root
WorkingDirectory=/opt/quota-bot
EnvironmentFile=/etc/quota-bot/env
ExecStart=/opt/quota-bot/.venv/bin/python -m quota_bot --config /opt/quota-bot/config.json
Restart=always
RestartSec=30
StandardOutput=journal
StandardError=journal

# Security hardening
NoNewPrivileges=true
ProtectHome=true
ProtectSystem=full
PrivateTmp=true
ReadWritePaths=/opt/quota-bot

[Install]
WantedBy=multi-user.target
UNITEOF

chmod 644 "${SYSTEMD_DIR}/${SYSTEMD_SERVICE}"

# ── Enable and Start ─────────────────────────────────────────────────────────
info "Reloading systemd daemon..."
systemctl daemon-reload

info "Enabling service (starts on boot)..."
systemctl enable "$SYSTEMD_SERVICE"

info "Starting service..."
systemctl restart "$SYSTEMD_SERVICE"

# ── Verify ────────────────────────────────────────────────────────────────────
sleep 2
if systemctl is-active --quiet "$SYSTEMD_SERVICE"; then
    info "Service is RUNNING"
    echo ""
    echo "─── Recent logs ───"
    journalctl -u "$SYSTEMD_SERVICE" --no-pager -n 10
    echo ""
    info "Deployment complete!"
    echo "  Config:  $CONFIG_FILE"
    echo "  Env:     $ENV_FILE"
    echo "  Logs:    journalctl -u $SYSTEMD_SERVICE -f"
    echo "  Status:  systemctl status $SYSTEMD_SERVICE"
else
    warn "Service failed to start. Check logs:"
    journalctl -u "$SYSTEMD_SERVICE" --no-pager -n 30
    err "Deployment failed"
fi
