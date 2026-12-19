#!/bin/bash
# ==============================================================================
# SOC/EDR Agent & DDoS Sensor - Linux Installer (Ubuntu / Debian / CentOS)
# ==============================================================================

set -e

GREEN='\033[0;32m'
YELLOW='\033[1;33m'
CYAN='\033[0;36m'
RED='\033[0;31m'
NC='\033[0m'

echo -e "${CYAN}"
echo "========================================================================"
echo "      SOC/EDR PYTHON AGENT & DDOS SENSOR INSTALLER (LINUX)"
echo "========================================================================"
echo -e "${NC}"

if [[ $EUID -ne 0 ]]; then
   echo -e "${RED}Lỗi: Script này cần chạy bằng quyền root (sudo bash install-agent.sh)${NC}"
   exit 1
fi

# 1. Nhận thông số từ biến môi trường hoặc tham số dòng lệnh
SERVER_URL="${SERVER_URL:-$1}"
AGENT_ID="${AGENT_ID:-$2}"
SECRET_KEY="${SECRET_KEY:-$3}"
DDOS_SERVER_URL="${DDOS_SERVER_URL:-$4}"

# Nếu chạy interactive (trực tiếp từ terminal có bàn phím) và chưa có tham số thì hỏi người dùng
if [ -t 0 ]; then
    if [ -z "$SERVER_URL" ]; then
        read -p "Nhập địa chỉ gRPC Server (vd: 192.168.1.194:50051): " SERVER_URL
    fi
    if [ -z "$AGENT_ID" ]; then
        read -p "Nhập Agent ID (để trống sẽ tự sinh từ Hostname): " AGENT_ID
    fi
    if [ -z "$SECRET_KEY" ]; then
        read -p "Nhập Secret Key (mặc định: soc-agent-secret-token-2026): " SECRET_KEY
    fi
fi

# Giá trị mặc định dự phòng
if [ -z "$SERVER_URL" ]; then
    SERVER_URL="localhost:50051"
fi
if [ -z "$AGENT_ID" ]; then
    AGENT_ID=$(hostname -s 2>/dev/null || echo "endpoint-linux-01")
fi
if [ -z "$SECRET_KEY" ]; then
    SECRET_KEY="soc-agent-secret-token-2026"
fi

# Trích xuất Server Host (bỏ port) để cấu hình DDoS Server nếu chưa chỉ định
SERVER_HOST=$(echo "$SERVER_URL" | cut -d':' -f1)
if [ -z "$DDOS_SERVER_URL" ]; then
    DDOS_SERVER_URL="http://${SERVER_HOST}:5000/api/receive_flow"
fi

echo -e "${YELLOW}>> Cấu hình:${NC}"
echo "   - SOC gRPC Server : $SERVER_URL"
echo "   - DDoS Flow Server: $DDOS_SERVER_URL"
echo "   - Agent ID        : $AGENT_ID"
echo "   - Secret Key      : [Đã thiết lập]"

echo -e "\n${YELLOW}[1/5] Kiểm tra gói hệ thống (Python 3, pip, libpcap, tcpdump)...${NC}"
if command -v apt-get &> /dev/null; then
    apt-get update -qq
    apt-get install -y -qq python3 python3-pip python3-venv libpcap-dev tcpdump curl
elif command -v yum &> /dev/null; then
    yum install -y python3 python3-pip libpcap-devel tcpdump curl
fi

DIR="/opt/soc-agent"
echo -e "\n${YELLOW}[2/5] Chuẩn bị mã nguồn Agent tại ${DIR}...${NC}"
mkdir -p "$DIR"

# Kiểm tra xem đang chạy trong thư mục chứa mã nguồn hay qua curl
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)"
if [ -f "$SCRIPT_DIR/main.py" ]; then
    echo "Sao chép mã nguồn từ thư mục cục bộ..."
    cp -r "$SCRIPT_DIR"/* "$DIR/"
else
    SERVER_HOST_ONLY=$(echo "${SERVER_URL}" | cut -d':' -f1)
    PACKAGE_URL="http://${SERVER_HOST_ONLY}:8080/api/v1/agents/download-package"
    echo "Tải gói Agent siêu nhẹ (~35 KB) từ SOC Server: $PACKAGE_URL"
    curl -fSL "$PACKAGE_URL" | tar -xz -C "$DIR"
    echo "Tải và giải nén thành công!"
fi
cd "$DIR"

echo -e "\n${YELLOW}[3/5] Cài đặt dependencies vào môi trường ảo Python...${NC}"
python3 -m venv venv
"$DIR/venv/bin/pip" install --upgrade pip -q
if [ -f "requirements.txt" ]; then
    "$DIR/venv/bin/pip" install -r requirements.txt -q
fi
# Cài đặt thêm các thư viện cho DDoS Flow Sensor
"$DIR/venv/bin/pip" install scapy requests psutil pandas numpy joblib -q

echo -e "\n${YELLOW}[4/5] Tạo cấu hình config.json & đăng ký cert mTLS...${NC}"
cat > config.json <<EOF
{
  "server_url": "$SERVER_URL",
  "agent_id": "$AGENT_ID",
  "agent_secret_key": "$SECRET_KEY",
  "heartbeat_interval_seconds": 5,
  "metric_interval_seconds": 1,
  "fim_enabled": true,
  "fim_paths": ["/tmp/soc-test"],
  "metrics_enabled": true,
  "log_tailer_enabled": true,
  "process_monitor_enabled": true,
  "network_monitor_enabled": true,
  "mtls_enabled": true,
  "ca_cert_path": "certs/ca.crt",
  "client_cert_path": "certs/agent.crt",
  "client_key_path": "certs/agent.key"
}
EOF

if [ -f "$DIR/enroll_certs.py" ]; then
    "$DIR/venv/bin/python" "$DIR/enroll_certs.py" --config "$DIR/config.json" || echo "Cảnh báo: Không thể tự động đăng ký cert mTLS, Agent sẽ thử lại khi khởi động."
    chmod 600 "$DIR/certs/agent.key" 2>/dev/null || true
fi

echo -e "\n${YELLOW}[5/5] Đăng ký Systemd Services...${NC}"

# 1. Service EDR Agent (gRPC 50051)
cat > /etc/systemd/system/soc-agent.service <<EOF
[Unit]
Description=SOC/EDR Python Agent
After=network.target

[Service]
Type=simple
User=root
WorkingDirectory=$DIR
ExecStart=$DIR/venv/bin/python main.py -config config.json
Restart=always
RestartSec=5
StandardOutput=syslog
StandardError=syslog
SyslogIdentifier=soc-agent

[Install]
WantedBy=multi-user.target
EOF

# 2. Service DDoS Flow Sensor (HTTP 5000) nếu có client_analyzer.py
if [ -f "$DIR/client_analyzer.py" ]; then
cat > /etc/systemd/system/soc-ddos-sensor.service <<EOF
[Unit]
Description=SOC DDoS Flow Sensor (client_analyzer)
After=network.target

[Service]
Type=simple
User=root
WorkingDirectory=$DIR
ExecStart=$DIR/venv/bin/python client_analyzer.py --server $DDOS_SERVER_URL --agent-id $AGENT_ID --window 1.0
Restart=always
RestartSec=5
StandardOutput=syslog
StandardError=syslog
SyslogIdentifier=soc-ddos-sensor

[Install]
WantedBy=multi-user.target
EOF
fi

systemctl daemon-reload
systemctl enable soc-agent
systemctl restart soc-agent

if [ -f "$DIR/client_analyzer.py" ]; then
    systemctl enable soc-ddos-sensor
    systemctl restart soc-ddos-sensor
fi

echo -e "\n${GREEN}========================================================================"
echo "    CÀI ĐẶT THÀNH CÔNG!"
echo "    1. EDR Agent (gRPC):        Đang chạy [soc-agent.service]"
if [ -f "$DIR/client_analyzer.py" ]; then
echo "    2. DDoS Flow Sensor (HTTP): Đang chạy [soc-ddos-sensor.service]"
fi
echo ""
echo "    Kiểm tra trạng thái:"
echo "      sudo systemctl status soc-agent"
if [ -f "$DIR/client_analyzer.py" ]; then
echo "      sudo systemctl status soc-ddos-sensor"
fi
echo ""
echo "    Xem log trực tiếp:"
echo "      sudo journalctl -u soc-agent -f"
if [ -f "$DIR/client_analyzer.py" ]; then
echo "      sudo journalctl -u soc-ddos-sensor -f"
fi
echo "========================================================================${NC}"
