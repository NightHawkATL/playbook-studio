#!/usr/bin/env bash
set -euo pipefail

APP_DIR="/opt/playbook-studio"
DATA_DIR="/var/lib/playbook-studio"
PORT="${PORT:-8420}"
PASSWORD_FILE="${PS_ADMIN_PASSWORD_FILE:-$DATA_DIR/.admin-password}"
if [[ ! "$PASSWORD_FILE" =~ ^/[a-zA-Z0-9_./-]+$ ]]; then
  echo "PS_ADMIN_PASSWORD_FILE must be an absolute path without spaces or special characters." >&2
  exit 1
fi

echo "[1/5] Installing system dependencies..."
apt-get update
DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
  python3 python3-venv python3-pip git openssh-client sshpass curl

echo "[2/5] Creating service user and directories..."
id -u playbookstudio >/dev/null 2>&1 || useradd --system --home "$DATA_DIR" --shell /usr/sbin/nologin playbookstudio
mkdir -p "$APP_DIR"
if [[ ! -d "$DATA_DIR" ]]; then
  install -d -m 700 -o playbookstudio -g playbookstudio "$DATA_DIR"
fi
if ! runuser -u playbookstudio -- test -w "$DATA_DIR"; then
  echo "Data directory $DATA_DIR must be writable by playbookstudio; migrate ownership manually." >&2
  exit 1
fi
if [[ "$(realpath .)" != "$(realpath "$APP_DIR")" ]]; then
  cp -r ./app ./requirements.txt "$APP_DIR/"
fi
if [[ ! -f "$PASSWORD_FILE" ]]; then
  if [[ ! -t 0 || "$PASSWORD_FILE" != "$DATA_DIR/.admin-password" ]]; then
    echo "Create a readable administrator password file at $PASSWORD_FILE before installation." >&2
    exit 1
  fi
  read -r -s -p "Initial administrator password (at least 12 characters): " password
  echo
  read -r -s -p "Confirm password: " confirmation
  echo
  if [[ ${#password} -lt 12 || "$password" != "$confirmation" ]]; then
    echo "Passwords must match and contain at least 12 characters." >&2
    exit 1
  fi
  (umask 077; printf '%s\n' "$password" > "$PASSWORD_FILE")
  unset password confirmation
  chown playbookstudio:playbookstudio "$PASSWORD_FILE"
fi
if ! runuser -u playbookstudio -- test -r "$PASSWORD_FILE"; then
  echo "Administrator password file $PASSWORD_FILE must be readable by playbookstudio." >&2
  exit 1
fi

echo "[3/5] Setting up Python virtual environment..."
python3 -m venv "$APP_DIR/venv"
"$APP_DIR/venv/bin/pip" install --upgrade pip
"$APP_DIR/venv/bin/pip" install --no-cache-dir -r "$APP_DIR/requirements.txt"

echo "[4/5] Installing systemd service..."
cat >/etc/systemd/system/playbook-studio.service <<EOF
[Unit]
Description=Playbook Studio Web Workbench
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=playbookstudio
Group=playbookstudio
WorkingDirectory=$APP_DIR
Environment=PS_DATA_DIR=$DATA_DIR
Environment=PORT=$PORT
Environment=PS_ADMIN_PASSWORD_FILE=$PASSWORD_FILE
Environment=PYTHONDONTWRITEBYTECODE=1
Environment=PATH=$APP_DIR/venv/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin
ExecStart=$APP_DIR/venv/bin/uvicorn app.main:app --host 0.0.0.0 --port $PORT
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

echo "[5/5] Starting Playbook Studio..."
systemctl daemon-reload
systemctl enable playbook-studio.service
systemctl restart playbook-studio.service
echo "Playbook Studio running on http://$(hostname -I | awk '{print $1}'):${PORT}"