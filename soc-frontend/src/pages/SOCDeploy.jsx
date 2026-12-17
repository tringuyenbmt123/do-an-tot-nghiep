// ==============================================================
// src/pages/SOCDeploy.jsx
// SOC Agent Deployment Wizard Page (6 Steps)
// Provides: Direct CLI commands & Config/Script file downloads
// ==============================================================
import React, { useState, useEffect, useMemo } from 'react'
import { Link } from 'react-router-dom'
import { Download, ArrowLeft, Check, Copy, Box, Terminal, Server, Play } from 'lucide-react'
import Layout from '../components/layout/Layout'
import { useToast } from '../contexts/ToastContext'
import { getSOCAgents } from '../api/soc'

const reSrv = v =>
  /^((\d{1,3}\.){3}\d{1,3}|([a-zA-Z0-9]([a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.)+[a-zA-Z]{2,63})(:\d{1,5})?$/.test(v) &&
  (!/^[\d.]+$/.test(v.split(':')[0]) || v.split(':')[0].split('.').every(o => +o <= 255))

const reNm = v => /^[A-Za-z0-9._-]{2,128}$/.test(v)

function downloadFile(filename, text, type = 'text/plain;charset=utf-8') {
  const blob = new Blob([text], { type })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  a.click()
  setTimeout(() => URL.revokeObjectURL(url), 500)
}

export default function SOCDeploy() {
  const [pyOs, setPyOs] = useState('linux') // 'windows' | 'linux' (default to linux for Ubuntu agent)
  const isWin = pyOs === 'windows'
  const [serverAddr, setServerAddr] = useState(() => {
    const host = window.location.hostname
    return (host && host !== 'localhost' && host !== '127.0.0.1') ? host : '192.168.91.1'
  })
  const [agentName, setAgentName] = useState('ubuntu-agent-01')
  const [agentSecret, setAgentSecret] = useState('soc-agent-secret-token-2026')
  const [includeDDoS, setIncludeDDoS] = useState(true)
  const [rememberAddr, setRememberAddr] = useState(true)
  const [touchedServer, setTouchedServer] = useState(false)
  const [existingAgents, setExistingAgents] = useState([])
  const toast = useToast()

  useEffect(() => {
    getSOCAgents().then(agents => setExistingAgents(agents)).catch(() => {})
  }, [])

  const existingNames = useMemo(
    () => existingAgents.map(a => (a.name || a.id || '').toLowerCase()),
    [existingAgents]
  )

  const isServerValid = reSrv(serverAddr.trim())
  const isNameValid = !agentName.trim() || (reNm(agentName.trim()) && !existingNames.includes(agentName.trim().toLowerCase()))
  const isReady = Boolean(pyOs && isServerValid && isNameValid)

  // Formatting server URL depending on agent type
  const targetServerUrl = useMemo(() => {
    const raw = serverAddr.trim()
    if (!raw) return ''
    return raw.includes(':') ? raw : `${raw}:50051`
  }, [serverAddr])

  const serverHostOnly = useMemo(() => {
    const raw = serverAddr.trim()
    return raw.split(':')[0] || '127.0.0.1'
  }, [serverAddr])

  // Generated Commands & Files
  const generated = useMemo(() => {
    if (!isReady) return { installWay1: '', installWay2: '', start: '', configJson: '', scriptFile: '', scriptFileName: '', ddosCmd: '', verifyCmd: '', verifyDdosCmd: '', isWin }

    const srv = targetServerUrl
    const host = serverHostOnly
    const nm = agentName.trim() || 'ubuntu-agent-01'
    const secret = agentSecret.trim() || 'soc-agent-secret-token-2026'

    const isWin = pyOs === 'windows'

    // Install commands (Tách thành 2 cách riêng biệt)
    const installWay1 = isWin
      ? `irm https://raw.githubusercontent.com/tringuyenbmt123/do-an-tot-nghiep/main/soc-agent-python/install-agent.ps1 | iex`
      : `curl -sSL "http://${host}:8080/api/v1/agents/install.sh?server=${srv}&agent_id=${nm}&secret=${secret}" | sudo bash`

    const installWay2 = isWin
      ? `cd soc-agent-python\npip install -r requirements.txt\npython main.py -server "${srv}" -agent-id "${nm}" -secret "${secret}"`
      : `cd soc-agent-python && sudo SERVER_URL="${srv}" AGENT_ID="${nm}" SECRET_KEY="${secret}" bash install-agent.sh`

    // Start command (manual fallback - Cách 2)
    let startCmd = ''
    let ddosCmd = ''
    // Verify commands (after Cách 1 auto-install via systemd)
    let verifyCmd = ''
    let verifyDdosCmd = ''
    if (isWin) {
      startCmd = `python main.py -server "${srv}" -agent-id "${nm}" -secret "${secret}"`
    } else {
      startCmd = `python3 /opt/soc-agent/main.py -config /opt/soc-agent/config.json`
      verifyCmd = `sudo systemctl status soc-agent\nsudo journalctl -u soc-agent -f`
      if (includeDDoS) {
        ddosCmd = `sudo python3 /opt/soc-agent/client_analyzer.py --server "http://${host}:5000/api/receive_flow" --agent-id "${nm}" --window 1.0`
        verifyDdosCmd = `sudo systemctl status soc-ddos-sensor\nsudo journalctl -u soc-ddos-sensor -f`
      }
    }

    const configJsonObj = {
      server_url: srv,
      protocol: 'grpc',
      agent_id: nm,
      agent_secret_key: secret,
      heartbeat_interval_seconds: 5,
      metric_interval_seconds: 1,
      max_backoff_seconds: 30,
      buffer_size: 1000,
      log_paths: ['test_logs/app.log'],
      fim_enabled: true,
      fim_paths: isWin ? ['C:\\\\Users\\\\Public\\\\SOC-Test'] : ['/tmp/soc-test'],
      metrics_enabled: true,
      log_tailer_enabled: true,
      process_monitor_enabled: true,
      network_monitor_enabled: true,
    }

    const configJsonStr = JSON.stringify(configJsonObj, null, 2)
    const scriptFileName = isWin ? 'run_agent.ps1' : 'run_agent.sh'
    const scriptFile = isWin
      ? `# Script tự động cài đặt & khởi chạy SOC Agent\n$ErrorActionPreference = "Stop"\nWrite-Host ">>> Cài đặt dependencies..." -ForegroundColor Cyan\npip install -r requirements.txt\nWrite-Host ">>> Khởi chạy SOC Agent [Server: ${srv}, AgentID: ${nm}]..." -ForegroundColor Green\n$env:SERVER_URL="${srv}"\n$env:AGENT_ID="${nm}"\n$env:AGENT_SECRET_KEY="${secret}"\npython main.py -server "${srv}" -agent-id "${nm}" -secret "${secret}"\n`
      : `#!/bin/bash
set -e
echo ">>> [1/3] Cài đặt dependencies..."
pip3 install -r requirements.txt scapy requests psutil pandas numpy

echo ">>> [2/3] Khởi chạy SOC EDR Agent [Server: ${srv}, AgentID: ${nm}]..."
export SERVER_URL="${srv}"
export AGENT_ID="${nm}"
export AGENT_SECRET_KEY="${secret}"
python3 main.py -server "${srv}" -agent-id "${nm}" -secret "${secret}" &
AGENT_PID=$!

${includeDDoS ? `echo ">>> [3/3] Khởi chạy DDoS Flow Sensor [Server: http://${host}:5000/api/receive_flow]..."
sudo python3 client_analyzer.py --server "http://${host}:5000/api/receive_flow" --agent-id "${nm}" --window 1.0 &
SENSOR_PID=$!

trap "kill $AGENT_PID $SENSOR_PID" EXIT
wait
` : `trap "kill $AGENT_PID" EXIT
wait
`}
`

    return {
      installWay1,
      installWay2,
      start: startCmd,
      ddosCmd,
      configJson: configJsonStr,
      scriptFile,
      scriptFileName,
      verifyCmd,
      verifyDdosCmd,
      isWin,
    }
  }, [pyOs, targetServerUrl, serverHostOnly, agentName, agentSecret, includeDDoS, isReady])

  const copyToClipboard = async (text, label) => {
    try {
      await navigator.clipboard.writeText(text)
      toast.success(`Đã sao chép ${label}`)
    } catch {
      toast.error('Không sao chép được, hãy chọn và copy thủ công')
    }
  }

  return (
    <Layout title="Triển khai agent mới – SOC Console">
      {/* Breadcrumb */}
      <div className="crumb" style={{ fontSize: 13, color: 'var(--muted)', display: 'flex', gap: 6, marginBottom: 8 }}>
        <Link to="/soc/overview" style={{ color: 'var(--accent)', textDecoration: 'none' }}>SOC Console</Link>
        <span>›</span>
        <Link to="/soc/endpoints" style={{ color: 'var(--accent)', textDecoration: 'none' }}>Endpoints</Link>
        <span>›</span>
        <b>Triển khai agent mới</b>
      </div>

      {/* Page Header */}
      <div className="ph" style={{ marginBottom: 16 }}>
        <div className="ph-left">
          <div className="ic" style={{ background: '#e3f6ec', color: 'var(--ok)' }}>
            <Download size={22} />
          </div>
          <div>
            <h1>Triển khai agent mới</h1>
            <p>Cấu hình nhanh thông số triển khai Agent cho Ubuntu Linux hoặc Windows</p>
          </div>
        </div>
        <div className="act">
          <Link to="/soc/endpoints" className="b2" style={{ display: 'inline-flex', alignItems: 'center', gap: 6, textDecoration: 'none' }}>
            <ArrowLeft size={16} /> Quay lại danh sách
          </Link>
        </div>
      </div>

      {/* Agent Type Header */}
      <div className="card" style={{ marginBottom: 16, padding: '12px 16px', display: 'flex', alignItems: 'center' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <Box size={20} color="var(--accent)" />
          <span style={{ fontSize: 15, fontWeight: 600, color: 'var(--text)' }}>
            Triển khai SOC EDR Agent & DDoS Sensor
          </span>
        </div>
      </div>

      {/* Wizard Steps */}
      <div className="card">
        <ol style={{ listStyle: 'none', padding: 0, margin: 0 }}>
          {/* Step 1 */}
          <li style={{ position: 'relative', paddingLeft: 48, paddingBottom: 24, borderLeft: '2px solid var(--line)', marginLeft: 16 }}>
            <span
              style={{
                position: 'absolute',
                left: -17,
                top: 0,
                width: 32,
                height: 32,
                borderRadius: '50%',
                background: pyOs ? 'var(--ok)' : 'var(--accent)',
                color: '#fff',
                display: 'grid',
                placeItems: 'center',
                fontWeight: 600,
                fontSize: 14,
              }}
            >
              <Check size={18} strokeWidth={3} />
            </span>
            <h3 style={{ fontSize: 17, marginBottom: 8, marginTop: 4 }}>
              1. Chọn hệ điều hành cho SOC Agent
            </h3>
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(240px, 1fr))', gap: 12 }}>
              <fieldset style={{ border: '1px solid var(--line)', borderRadius: 'var(--r)', padding: '10px 14px' }}>
                <legend style={{ fontWeight: 600, padding: '0 6px', fontSize: 14 }}>HỆ ĐIỀU HÀNH MỤC TIÊU</legend>
                <div style={{ display: 'flex', gap: 20 }}>
                  <label style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 14, cursor: 'pointer', margin: 0 }}>
                    <input type="radio" name="pyos" value="linux" checked={pyOs === 'linux'} onChange={e => setPyOs(e.target.value)} />
                    <b>Ubuntu / Linux (Bash)</b>
                  </label>
                  <label style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 14, cursor: 'pointer', margin: 0 }}>
                    <input type="radio" name="pyos" value="windows" checked={pyOs === 'windows'} onChange={e => setPyOs(e.target.value)} />
                    Windows (PowerShell)
                  </label>
                </div>
              </fieldset>
            </div>
          </li>

          {/* Step 2 */}
          <li style={{ position: 'relative', paddingLeft: 48, paddingBottom: 24, borderLeft: '2px solid var(--line)', marginLeft: 16 }}>
            <span
              style={{
                position: 'absolute',
                left: -17,
                top: 0,
                width: 32,
                height: 32,
                borderRadius: '50%',
                background: isServerValid ? 'var(--ok)' : 'var(--accent)',
                color: '#fff',
                display: 'grid',
                placeItems: 'center',
                fontWeight: 600,
                fontSize: 14,
              }}
            >
              {isServerValid ? <Check size={18} strokeWidth={3} /> : '2'}
            </span>
            <h3 style={{ fontSize: 17, marginBottom: 4, marginTop: 4 }}>
              2. Địa chỉ SOC Server (Máy Windows Host)
            </h3>
            <p style={{ color: 'var(--muted)', fontSize: 14, marginBottom: 8 }}>
              Nhập IP máy Windows của bạn để Agent và DDoS Sensor kết nối tới.
            </p>
            
            {/* Quick IP suggestions */}
            <div style={{ display: 'flex', gap: 8, alignItems: 'center', marginBottom: 8, flexWrap: 'wrap' }}>
              <span style={{ fontSize: 12, color: 'var(--muted)' }}>Gợi ý IP mạng:</span>
              <button
                type="button"
                className="b2"
                onClick={() => setServerAddr('192.168.91.1')}
                style={{ fontSize: 12, padding: '2px 8px', borderRadius: 4 }}
              >
                192.168.91.1 (VMware NAT / pfSense WAN)
              </button>
              <button
                type="button"
                className="b2"
                onClick={() => setServerAddr('192.168.1.194')}
                style={{ fontSize: 12, padding: '2px 8px', borderRadius: 4 }}
              >
                192.168.1.194 (Wi-Fi LAN)
              </button>
            </div>

            <label style={{ display: 'block', maxWidth: 420 }}>
              <input
                className="soc-input"
                placeholder="VD: 192.168.91.1 hoặc 192.168.91.1:50051"
                value={serverAddr}
                onChange={e => {
                  setTouchedServer(true)
                  setServerAddr(e.target.value)
                }}
                style={{ width: '100%' }}
              />
            </label>
            {touchedServer && !isServerValid && (
              <div style={{ color: 'var(--crit)', fontSize: 13, marginTop: 4 }}>
                Địa chỉ không hợp lệ. Nhập IP (VD: 192.168.91.1) hoặc FQDN.
              </div>
            )}
          </li>

          {/* Step 3 */}
          <li style={{ position: 'relative', paddingLeft: 48, paddingBottom: 24, borderLeft: '2px solid var(--line)', marginLeft: 16 }}>
            <span
              style={{
                position: 'absolute',
                left: -17,
                top: 0,
                width: 32,
                height: 32,
                borderRadius: '50%',
                background: isNameValid ? 'var(--ok)' : 'var(--accent)',
                color: '#fff',
                display: 'grid',
                placeItems: 'center',
                fontWeight: 600,
                fontSize: 14,
              }}
            >
              {isNameValid ? <Check size={18} strokeWidth={3} /> : '3'}
            </span>
            <h3 style={{ fontSize: 17, marginBottom: 4, marginTop: 4 }}>3. Tùy chọn thông số Agent & Module</h3>
            <p style={{ color: 'var(--muted)', fontSize: 14, marginBottom: 8 }}>
              Đặt Agent ID / Tên định danh và cấu hình các module giám sát.
            </p>
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', gap: 12, maxWidth: 460 }}>
              <label>
                Tên / Agent ID
                <input
                  className="soc-input"
                  placeholder="VD: ubuntu-agent-01"
                  value={agentName}
                  onChange={e => setAgentName(e.target.value)}
                  style={{ width: '100%' }}
                />
              </label>

              <label>
                Agent Secret Token
                <input
                  className="soc-input"
                  placeholder="VD: soc-agent-secret-token-2026"
                  value={agentSecret}
                  onChange={e => setAgentSecret(e.target.value)}
                  style={{ width: '100%' }}
                />
              </label>
            </div>

            {/* DDoS Checkbox */}
            {pyOs === 'linux' && (
              <label style={{ display: 'flex', alignItems: 'center', gap: 8, marginTop: 12, fontSize: 14, cursor: 'pointer' }}>
                <input
                  type="checkbox"
                  checked={includeDDoS}
                  onChange={e => setIncludeDDoS(e.target.checked)}
                />
                <span style={{ fontWeight: 600 }}>Tích hợp DDoS Flow Sensor (`client_analyzer.py`)</span>
                <span style={{ color: 'var(--muted)', fontSize: 12 }}>(Sniff gói tin mạng và gửi về Server DDoS port 5000)</span>
              </label>
            )}

            {agentName.trim() && !isNameValid && (
              <div style={{ color: 'var(--crit)', fontSize: 13, marginTop: 4 }}>
                {!reNm(agentName.trim())
                  ? 'Tên chỉ gồm chữ, số, dấu chấm, gạch dưới, gạch ngang (2–128 ký tự).'
                  : 'Tên agent này đã tồn tại, hãy chọn tên khác.'}
              </div>
            )}
          </li>

          {/* Step 4 */}
          <li style={{ position: 'relative', paddingLeft: 48, paddingBottom: 24, borderLeft: '2px solid var(--line)', marginLeft: 16 }}>
            <span
              style={{
                position: 'absolute',
                left: -17,
                top: 0,
                width: 32,
                height: 32,
                borderRadius: '50%',
                background: isReady ? 'var(--ok)' : 'var(--accent)',
                color: '#fff',
                display: 'grid',
                placeItems: 'center',
                fontWeight: 600,
                fontSize: 14,
              }}
            >
              {isReady ? <Check size={18} strokeWidth={3} /> : '4'}
            </span>
            <h3 style={{ fontSize: 17, marginBottom: 12, marginTop: 4 }}>
              4. Lệnh cài đặt Agent
            </h3>
            {isReady ? (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
                {/* Cách 1 */}
                <div style={{ background: 'var(--panel)', border: '1px solid var(--line)', borderRadius: 'var(--radius-md)', overflow: 'hidden', boxShadow: 'var(--shadow-sm)' }}>
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', padding: '10px 14px', background: 'var(--panel2)', borderBottom: '1px solid var(--line)' }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 13, fontWeight: 600, color: 'var(--text)' }}>
                      <Terminal size={15} color="var(--accent)" />
                      <span>Cách 1: Cài đặt tự động trực tuyến (Khuyên dùng)</span>
                    </div>
                    {!isWin && (
                      <span style={{ fontSize: 11, color: 'var(--accent)', background: 'var(--panel3)', border: '1px solid var(--line)', padding: '2px 8px', borderRadius: 4, fontWeight: 500 }}>
                        Gói siêu nhẹ ~35 KB
                      </span>
                    )}
                  </div>
                  <div style={{ padding: '12px 14px' }}>
                    <div style={{ position: 'relative', background: '#0d1117', border: '1px solid var(--line)', borderRadius: 'var(--radius-sm)', padding: '12px 90px 12px 14px', fontFamily: 'var(--mono)', fontSize: 13, color: '#e6edf3', whiteSpace: 'pre-wrap', wordBreak: 'break-all' }}>
                      <button
                        className="b2"
                        onClick={() => copyToClipboard(generated.installWay1, 'Lệnh cài đặt Cách 1')}
                        style={{ position: 'absolute', right: 8, top: 8, background: '#21262d', color: '#e6edf3', borderColor: '#30363d', fontSize: 12, padding: '4px 10px', display: 'flex', alignItems: 'center', gap: 4 }}
                      >
                        <Copy size={13} /> Sao chép
                      </button>
                      {generated.installWay1}
                    </div>
                  </div>
                </div>

                {/* Cách 2 */}
                <div style={{ background: 'var(--panel)', border: '1px solid var(--line)', borderRadius: 'var(--radius-md)', overflow: 'hidden', boxShadow: 'var(--shadow-sm)' }}>
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', padding: '10px 14px', background: 'var(--panel2)', borderBottom: '1px solid var(--line)' }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 13, fontWeight: 600, color: 'var(--text)' }}>
                      <Terminal size={15} color="var(--muted)" />
                      <span>Cách 2: Cài đặt từ thư mục mã nguồn</span>
                    </div>
                  </div>
                  <div style={{ padding: '12px 14px' }}>
                    <div style={{ position: 'relative', background: '#0d1117', border: '1px solid var(--line)', borderRadius: 'var(--radius-sm)', padding: '12px 90px 12px 14px', fontFamily: 'var(--mono)', fontSize: 13, color: '#e6edf3', whiteSpace: 'pre-wrap', wordBreak: 'break-all' }}>
                      <button
                        className="b2"
                        onClick={() => copyToClipboard(generated.installWay2, 'Lệnh cài đặt Cách 2')}
                        style={{ position: 'absolute', right: 8, top: 8, background: '#21262d', color: '#e6edf3', borderColor: '#30363d', fontSize: 12, padding: '4px 10px', display: 'flex', alignItems: 'center', gap: 4 }}
                      >
                        <Copy size={13} /> Sao chép
                      </button>
                      {generated.installWay2}
                    </div>
                  </div>
                </div>
              </div>
            ) : (
              <div style={{ background: 'var(--panel2)', color: 'var(--text)', border: '1px solid var(--line)', borderRadius: 'var(--radius-sm)', padding: '10px 14px', fontSize: 14 }}>
                Vui lòng điền thông tin server và tên agent hợp lệ.
              </div>
            )}
          </li>

          {/* Step 5 */}
          <li style={{ position: 'relative', paddingLeft: 48, paddingBottom: 24, borderLeft: '2px solid var(--line)', marginLeft: 16 }}>
            <span
              style={{
                position: 'absolute',
                left: -17,
                top: 0,
                width: 32,
                height: 32,
                borderRadius: '50%',
                background: isReady ? 'var(--ok)' : 'var(--accent)',
                color: '#fff',
                display: 'grid',
                placeItems: 'center',
                fontWeight: 600,
                fontSize: 14,
              }}
            >
              {isReady ? <Check size={18} strokeWidth={3} /> : '5'}
            </span>
            <h3 style={{ fontSize: 17, marginBottom: 12, marginTop: 4 }}>
              5. Kiểm tra & Khởi chạy thủ công (nếu cần)
            </h3>
            {isReady ? (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
                {/* Phần 1: Kiểm tra Service khi dùng Cách 1 */}
                {!isWin && (
                  <div style={{ background: 'var(--panel)', border: '1px solid var(--line)', borderRadius: 'var(--radius-md)', overflow: 'hidden', boxShadow: 'var(--shadow-sm)' }}>
                    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', padding: '10px 14px', background: 'var(--panel2)', borderBottom: '1px solid var(--line)' }}>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 13, fontWeight: 600, color: 'var(--text)' }}>
                        <Server size={15} color="var(--ok)" />
                        <span>Kiểm tra trạng thái Service (Nếu cài đặt qua Cách 1)</span>
                      </div>
                    </div>
                    <div style={{ padding: '12px 14px' }}>
                      <div style={{ fontSize: 12, fontWeight: 600, color: 'var(--muted)', marginBottom: 6 }}>EDR Agent Service (gRPC 50051):</div>
                      <div style={{ position: 'relative', background: '#0d1117', color: '#7ee787', border: '1px solid var(--line)', borderRadius: 'var(--radius-sm)', padding: '10px 90px 10px 12px', fontFamily: 'var(--mono)', fontSize: 13, whiteSpace: 'pre-wrap', wordBreak: 'break-all', marginBottom: generated.verifyDdosCmd ? 12 : 0 }}>
                        <button
                          className="b2"
                          onClick={() => copyToClipboard(generated.verifyCmd, 'Lệnh kiểm tra EDR Agent')}
                          style={{ position: 'absolute', right: 8, top: 8, background: '#21262d', color: '#e6edf3', borderColor: '#30363d', fontSize: 12, padding: '4px 10px', display: 'flex', alignItems: 'center', gap: 4 }}
                        >
                          <Copy size={13} /> Sao chép
                        </button>
                        {generated.verifyCmd}
                      </div>

                      {generated.verifyDdosCmd && (
                        <>
                          <div style={{ fontSize: 12, fontWeight: 600, color: 'var(--muted)', marginBottom: 6, marginTop: 10 }}>DDoS Flow Sensor Service:</div>
                          <div style={{ position: 'relative', background: '#0d1117', color: '#7ee787', border: '1px solid var(--line)', borderRadius: 'var(--radius-sm)', padding: '10px 90px 10px 12px', fontFamily: 'var(--mono)', fontSize: 13, whiteSpace: 'pre-wrap', wordBreak: 'break-all' }}>
                            <button
                              className="b2"
                              onClick={() => copyToClipboard(generated.verifyDdosCmd, 'Lệnh kiểm tra DDoS Sensor')}
                              style={{ position: 'absolute', right: 8, top: 8, background: '#21262d', color: '#e6edf3', borderColor: '#30363d', fontSize: 12, padding: '4px 10px', display: 'flex', alignItems: 'center', gap: 4 }}
                            >
                              <Copy size={13} /> Sao chép
                            </button>
                            {generated.verifyDdosCmd}
                          </div>
                        </>
                      )}
                    </div>
                  </div>
                )}

                {/* Phần 2: Khởi chạy trực tiếp từ Terminal khi dùng Cách 2 */}
                <div style={{ background: 'var(--panel)', border: '1px solid var(--line)', borderRadius: 'var(--radius-md)', overflow: 'hidden', boxShadow: 'var(--shadow-sm)' }}>
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', padding: '10px 14px', background: 'var(--panel2)', borderBottom: '1px solid var(--line)' }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 13, fontWeight: 600, color: 'var(--text)' }}>
                      <Play size={15} color="var(--accent)" />
                      <span>Khởi chạy thủ công từ Terminal (Nếu dùng Cách 2)</span>
                    </div>
                  </div>
                  <div style={{ padding: '12px 14px' }}>
                    <div style={{ fontSize: 12, fontWeight: 600, color: 'var(--muted)', marginBottom: 6 }}>Khởi chạy SOC EDR Agent:</div>
                    <div style={{ position: 'relative', background: '#0d1117', color: '#e6edf3', border: '1px solid var(--line)', borderRadius: 'var(--radius-sm)', padding: '10px 90px 10px 12px', fontFamily: 'var(--mono)', fontSize: 13, whiteSpace: 'pre-wrap', wordBreak: 'break-all', marginBottom: generated.ddosCmd ? 12 : 0 }}>
                      <button
                        className="b2"
                        onClick={() => copyToClipboard(generated.start, 'Lệnh khởi chạy EDR Agent')}
                        style={{ position: 'absolute', right: 8, top: 8, background: '#21262d', color: '#e6edf3', borderColor: '#30363d', fontSize: 12, padding: '4px 10px', display: 'flex', alignItems: 'center', gap: 4 }}
                      >
                        <Copy size={13} /> Sao chép
                      </button>
                      {generated.start}
                    </div>

                    {generated.ddosCmd && (
                      <>
                        <div style={{ fontSize: 12, fontWeight: 600, color: 'var(--muted)', marginBottom: 6, marginTop: 10 }}>Khởi chạy DDoS Flow Sensor:</div>
                        <div style={{ position: 'relative', background: '#0d1117', color: '#e6edf3', border: '1px solid var(--line)', borderRadius: 'var(--radius-sm)', padding: '10px 90px 10px 12px', fontFamily: 'var(--mono)', fontSize: 13, whiteSpace: 'pre-wrap', wordBreak: 'break-all' }}>
                          <button
                            className="b2"
                            onClick={() => copyToClipboard(generated.ddosCmd, 'Lệnh khởi chạy DDoS Sensor')}
                            style={{ position: 'absolute', right: 8, top: 8, background: '#21262d', color: '#e6edf3', borderColor: '#30363d', fontSize: 12, padding: '4px 10px', display: 'flex', alignItems: 'center', gap: 4 }}
                          >
                            <Copy size={13} /> Sao chép
                          </button>
                          {generated.ddosCmd}
                        </div>
                      </>
                    )}
                  </div>
                </div>

                {/* File Downloads */}
                <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap', alignItems: 'center' }}>
                  {generated.configJson && (
                    <button
                      className="b2"
                      onClick={() => { downloadFile('config.json', generated.configJson, 'application/json;charset=utf-8'); toast.success('Đã tải file config.json') }}
                      style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 13 }}
                    >
                      <Download size={14} /> Tải file `config.json`
                    </button>
                  )}
                  {generated.scriptFile && (
                    <button
                      className="b2"
                      onClick={() => { downloadFile(generated.scriptFileName, generated.scriptFile, 'text/plain;charset=utf-8'); toast.success(`Đã tải script ${generated.scriptFileName}`) }}
                      style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 13 }}
                    >
                      <Download size={14} /> Tải script chạy tự động (`{generated.scriptFileName}`)
                    </button>
                  )}
                </div>
              </div>
            ) : (
              <div style={{ background: 'var(--panel2)', color: 'var(--text)', border: '1px solid var(--line)', borderRadius: 'var(--radius-sm)', padding: '10px 14px', fontSize: 14 }}>
                Vui lòng hoàn thành các thông số ở trên.
              </div>
            )}
          </li>

          {/* Step 6 */}
          <li style={{ position: 'relative', paddingLeft: 48, marginLeft: 16 }}>
            <span
              style={{
                position: 'absolute',
                left: -17,
                top: 0,
                width: 32,
                height: 32,
                borderRadius: '50%',
                background: 'var(--accent)',
                color: '#fff',
                display: 'grid',
                placeItems: 'center',
                fontWeight: 600,
                fontSize: 14,
              }}
            >
              6
            </span>
            <h3 style={{ fontSize: 17, marginBottom: 8, marginTop: 4 }}>6. Quay lại danh sách endpoint để kiểm tra kết nối</h3>
            <Link to="/soc/endpoints" className="b1" style={{ display: 'inline-block', textDecoration: 'none' }}>
              Về danh sách agent
            </Link>
          </li>
        </ol>
      </div>
    </Layout>
  )
}
