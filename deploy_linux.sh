#!/usr/bin/env bash
set -e

DIR="$(cd "$(dirname "$0")" && pwd)"
PORT="${KAOYAN_PORT:-8765}"
PASS="${1:-${KAOYAN_PASS:-}}"

if [ -z "$PASS" ]; then
  read -r -p "请设置工作台访问密码（建议 6 位以上，输入后回车）: " PASS
fi
if [ -z "$PASS" ]; then
  echo "密码不能为空，请重新运行：bash deploy_linux.sh 你的密码"
  exit 1
fi

PY="$(command -v python3 || true)"
if [ -z "$PY" ]; then
  echo "未检测到 python3，正在尝试自动安装..."
  if command -v apt-get >/dev/null 2>&1; then
    sudo apt-get update && sudo apt-get install -y python3
  elif command -v yum >/dev/null 2>&1; then
    sudo yum install -y python3
  elif command -v dnf >/dev/null 2>&1; then
    sudo dnf install -y python3
  else
    echo "请先手动安装 python3 后重试"
    exit 1
  fi
  PY="$(command -v python3)"
fi

mkdir -p "$DIR/app/photos" "$DIR/data"

SERVICE_FILE="/etc/systemd/system/kaoyan.service"
sudo tee "$SERVICE_FILE" >/dev/null <<EOF
[Unit]
Description=2027 Kaoyan Workspace (SQLite)
After=network.target

[Service]
Type=simple
WorkingDirectory=$DIR
Environment=KAOYAN_PORT=$PORT
Environment=KAOYAN_PASS=$PASS
ExecStart=$PY $DIR/server.py
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable kaoyan
sudo systemctl restart kaoyan

# 尝试放行系统防火墙端口（云服务器安全组还需在控制台放行 8765）
if command -v ufw >/dev/null 2>&1 && sudo ufw status | grep -q "Status: active"; then
  sudo ufw allow "$PORT/tcp" >/dev/null || true
elif command -v firewall-cmd >/dev/null 2>&1 && systemctl is-active --quiet firewalld; then
  sudo firewall-cmd --permanent --add-port="$PORT/tcp" >/dev/null || true
  sudo firewall-cmd --reload >/dev/null || true
fi

PUB_IP="$(curl -s --max-time 3 https://api.ipify.org || curl -s --max-time 3 http://ifconfig.me || hostname -I | awk '{print $1}')"
echo "========================================================"
echo "  2027 考研工作台已 24 小时运行！"
echo "  华为手机 / 电脑浏览器打开： http://${PUB_IP}:${PORT}/"
echo "  访问密码： ${PASS}"
echo "  提示：如打不开，请到云服务器控制台「防火墙/安全组」放行 TCP ${PORT} 端口"
echo "========================================================"
