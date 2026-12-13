#!/usr/bin/env bash
set -euo pipefail

APP_DIR="/opt/playbook-studio"
DATA_DIR="/var/lib/playbook-studio"
PORT="${PORT:-8420}"

echo "[1/5] Installing system dependencies..."
apt-get update
DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
  python3 python3-venv python3-pip git openssh-client curl

echo "[2/5] Creating service user and directories..."
id -u playbookstudio >/dev/null 2>&1 || useradd --system --home "$DATA_DIR" --shell /usr/sbin/nologin playbookstudio
mkdir -p "$APP_DIR" "$DATA_DIR"
cp -r ./app ./requirements.txt "$APP_DIR/"

echo "[3/5] Setting up Python virtual environment..."
python3 -m venv "$APP_DIR/venv"
"$APP_DIR/venv/bin/pip" install --upgrade pip
"$APP_DIR/venv/bin/pip" install --no-cache-dir -r "$APP_DIR/requirements.txt"

chown -R playbookstudio:playbookstudio "$APP_DIR" "$DATA_DIR"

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
ExecStart=$APP_DIR/venv/bin/uvicorn app.main:app --host 0.0.0.0 --port $PORT
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

echo "[5/5] Starting Playbook Studio..."
systemctl daemon-reload
systemctl enable --now playbook-studio.service
echo "Playbook Studio running on http://$(hostname -I | awk '{print $1}'):${PORT}"