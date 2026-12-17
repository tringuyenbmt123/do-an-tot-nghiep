// ==============================================================
// src/pages/DDoSMonitor.jsx  — Module Giám sát tấn công DDoS & Liên kết DDoS Dashboard
// ==============================================================
import React, { useState, useEffect, useCallback } from 'react'
import { Link } from 'react-router-dom'
import {
  Zap, ShieldAlert, Activity, Globe, ExternalLink,
  RefreshCw, ShieldCheck, Flame, ArrowRight, Radio
} from 'lucide-react'
import {
  BarChart, Bar, XAxis, YAxis, Tooltip, ResponsiveContainer,
  PieChart, Pie, Cell, Legend
} from 'recharts'
import Layout from '../components/layout/Layout'
import SeverityBadge from '../components/ui/SeverityBadge'
import StatusBadge from '../components/ui/StatusBadge'
import Pagination from '../components/ui/Pagination'
import { getDDoSSummary } from '../api/ddos'
import { getBlocklist } from '../api/firewall'
import { ago } from '../utils/date'

const PIE_COLORS = ['#f85149', '#e36209', '#d29922', '#58a6ff', '#3fb950', '#a371f7']
const DDOS_DASHBOARD_URL = 'http://localhost:5000/dashboard/'
const PAGE_SIZE = 6

export default function DDoSMonitor() {
  const [summary, setSummary] = useState(null)
  const [blockedSet, setBlockedSet] = useState(new Set())
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [apiError, setApiError] = useState(null)
  const [srcPage, setSrcPage] = useState(1)
  const [alertPage, setAlertPage] = useState(1)

  const load = useCallback(async (isManual = false) => {
    if (isManual) setRefreshing(true)
    try {
      const [sumRes, fwRes] = await Promise.allSettled([
        getDDoSSummary(),
        getBlocklist(),
      ])
      if (sumRes.status === 'fulfilled') {
        setSummary(sumRes.value.data)
        setApiError(null)
      } else {
        setApiError(sumRes.reason?.response?.status === 404
          ? 'Chưa nạp API /api/v1/ddos/summary (cần khởi động lại soc-server-python)'
          : (sumRes.reason?.message || 'Không tải được dữ liệu DDoS'))
      }
      if (fwRes.status === 'fulfilled') {
        const list = fwRes.value.data?.data || fwRes.value.data?.ips || []
        const ips = new Set(
          (Array.isArray(list) ? list : []).map(item =>
            typeof item === 'string' ? item : item.ip || item.ip_address
          ).filter(Boolean)
        )
        setBlockedSet(ips)
      }
    } catch (e) {
      setApiError(e.message)
    } finally {
      setLoading(false)
      setRefreshing(false)
    }
  }, [])

  useEffect(() => {
    load()
    const t = setInterval(() => load(), 10000)
    return () => clearInterval(t)
  }, [load])

  const kpis = summary?.kpis || {}
  const live = summary?.live_detector || {}
  const topSources = summary?.top_sources || []
  const attackTypes = summary?.attack_types || []
  const timeline = summary?.timeline || []
  const recentAlerts = summary?.recent_alerts || []

  const pagedSources = topSources.slice((srcPage - 1) * PAGE_SIZE, srcPage * PAGE_SIZE)
  const pagedAlerts = recentAlerts.slice((alertPage - 1) * PAGE_SIZE, alertPage * PAGE_SIZE)

  const isUnderAttack = live.status === 'Under Attack'

  return (
    <Layout title="Giám sát DDoS">
      {/* Page Header using native soc-frontend .ph classes */}
      <div className="ph">
        <div className="ph-left">
          <div className="ic" style={isUnderAttack ? { background: 'rgba(248,81,73,.15)', color: 'var(--crit)' } : undefined}>
            <Zap size={20} />
          </div>
          <div>
            <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
              <h1 style={{ margin: 0 }}>Giám sát & Phân tích Tấn công DDoS</h1>
              <span style={{
                display: 'inline-flex', alignItems: 'center', gap: 5,
                padding: '2px 10px', borderRadius: 999, fontSize: 12, fontWeight: 600,
                background: live.online
                  ? (isUnderAttack ? 'rgba(248,81,73,.15)' : 'rgba(63,185,80,.15)')
                  : 'rgba(210,153,34,.15)',
                color: live.online
                  ? (isUnderAttack ? 'var(--crit)' : 'var(--ok)')
                  : 'var(--med)',
                border: `1px solid ${live.online ? (isUnderAttack ? 'rgba(248,81,73,.35)' : 'rgba(63,185,80,.35)') : 'rgba(210,153,34,.35)'}`
              }}>
                <Radio size={12} />
                {live.online ? `Detector: ${live.status}` : 'Detector: Offline (Port 5000)'}
              </span>
            </div>
            <p>Tổng hợp số liệu cảnh báo DDoS từ SOC Server, trạng thái chặn pfSense & liên kết DDoS ML Detector</p>
          </div>
        </div>

        <div className="act" style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
          <button className="b2" onClick={() => load(true)} disabled={refreshing}>
            <RefreshCw size={15} style={refreshing ? { animation: 'spin .7s linear infinite' } : {}} />
            Làm mới
          </button>
          <Link to="/firewall" className="b2" style={{ textDecoration: 'none' }}>
            <Flame size={15} />
            Firewall Blocklist
          </Link>
          <a
            href={DDOS_DASHBOARD_URL}
            target="_blank"
            rel="noopener noreferrer"
            className="b1"
            style={{ textDecoration: 'none' }}
          >
            <ExternalLink size={15} />
            Mở DDoS Detection Dashboard (5000)
          </a>
        </div>
      </div>

      {apiError && (
        <div style={{
          background: 'rgba(227,98,9,.1)', border: '1px solid var(--high)',
          borderRadius: 8, padding: '10px 14px', marginBottom: 16,
          color: 'var(--high)', fontSize: 13, display: 'flex', justifyContent: 'space-between', alignItems: 'center'
        }}>
          <span>⚠ {apiError}</span>
          <button className="b2" style={{ padding: '4px 10px', fontSize: 12 }} onClick={() => load(true)}>Thử lại</button>
        </div>
      )}

      {/* 4 KPI Cards using native .grid.kpis + .card.kpi */}
      <div className="grid kpis" style={{ gridTemplateColumns: 'repeat(4, 1fr)', marginBottom: 20 }}>
        <div className="card kpi k-high">
          <div className="kpi-val">{loading ? '—' : (kpis.total_alerts ?? 0)}</div>
          <div className="kpi-label">Tổng cảnh báo DDoS</div>
          <div className="kpi-sub">24h gần nhất: {kpis.last_24h ?? 0} cảnh báo</div>
          <div className="kpi-icon"><Zap /></div>
        </div>

        <div className="card kpi k-crit">
          <div className="kpi-val">{loading ? '—' : (kpis.high_critical ?? 0)}</div>
          <div className="kpi-label">Mức Cao / Nghiêm trọng</div>
          <div className="kpi-sub">Đã xử lý / đóng: {kpis.resolved_count ?? 0}</div>
          <div className="kpi-icon"><ShieldAlert /></div>
        </div>

        <div className="card kpi k-info">
          <div className="kpi-val">{loading ? '—' : (kpis.unique_sources ?? 0)}</div>
          <div className="kpi-label">IP nguồn tấn công</div>
          <div className="kpi-sub">Đang chặn trên pfSense: {blockedSet.size} IP</div>
          <div className="kpi-icon"><Globe /></div>
        </div>

        <div className={`card kpi ${live.online ? (isUnderAttack ? 'k-crit' : 'k-ok') : 'k-med'}`}>
          <div className="kpi-val" style={{ fontSize: live.online ? 24 : 20 }}>
            {live.online ? `${live.flow_packets_s || 0} pps` : 'Offline'}
          </div>
          <div className="kpi-label">DDoS ML Detector (Live)</div>
          <div className="kpi-sub">
            {live.online
              ? `Traffic: ${live.total_traffic} · Active: ${live.active_attacks}`
              : 'Khởi chạy CodeWebDDoS tại :5000'}
          </div>
          <div className="kpi-icon">{live.online ? <Activity /> : <ShieldCheck />}</div>
        </div>
      </div>

      {/* Charts Row */}
      <div className="grid-2" style={{ marginBottom: 20 }}>
        <div className="card">
          <h2>Diễn biến tấn công DDoS 24h <span>Theo giờ</span></h2>
          {timeline.length > 0 ? (
            <ResponsiveContainer width="100%" height={220}>
              <BarChart data={timeline}>
                <XAxis dataKey="hour" tick={{ fontSize: 11, fill: 'var(--muted)' }} interval={3} />
                <YAxis allowDecimals={false} tick={{ fontSize: 11, fill: 'var(--muted)' }} width={30} />
                <Tooltip
                  contentStyle={{ background: 'var(--panel)', border: '1px solid var(--line)', borderRadius: 8, color: 'var(--text)' }}
                />
                <Bar dataKey="count" name="Cảnh báo DDoS" fill="var(--crit)" radius={[4, 4, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          ) : (
            <div style={{ height: 220, display: 'flex', alignItems: 'center', justifyContent: 'center', color: 'var(--muted)' }}>
              Chưa có dữ liệu chuỗi thời gian
            </div>
          )}
        </div>

        <div className="card">
          <h2>Phân bố loại tấn công DDoS <span>Theo mô hình ML</span></h2>
          {attackTypes.length > 0 ? (
            <ResponsiveContainer width="100%" height={220}>
              <PieChart>
                <Pie data={attackTypes} cx="50%" cy="50%" innerRadius={50} outerRadius={80} dataKey="value" paddingAngle={3}>
                  {attackTypes.map((_, i) => (
                    <Cell key={i} fill={PIE_COLORS[i % PIE_COLORS.length]} />
                  ))}
                </Pie>
                <Tooltip
                  contentStyle={{ background: 'var(--panel)', border: '1px solid var(--line)', borderRadius: 8, color: 'var(--text)' }}
                  itemStyle={{ color: 'var(--text)' }}
                />
                <Legend iconType="circle" iconSize={10} formatter={(v) => <span style={{ color: 'var(--muted)', fontSize: 12 }}>{v}</span>} />
              </PieChart>
            </ResponsiveContainer>
          ) : (
            <div style={{ height: 220, display: 'flex', alignItems: 'center', justifyContent: 'center', color: 'var(--muted)' }}>
              Chưa có dữ liệu phân loại DDoS
            </div>
          )}
        </div>
      </div>

      {/* Tables Row: Top Attacking IPs & Recent DDoS Alerts */}
      <div className="grid-2" style={{ alignItems: 'start' }}>
        <div className="card">
          <h2>Top IP nguồn tấn công DDoS <span>Đối chiếu pfSense ({topSources.length} IP)</span></h2>
          <div className="table-wrap" style={{ overflowX: 'auto' }}>
            <table>
              <thead>
                <tr>
                  <th>IP Nguồn</th>
                  <th>Loại tấn công</th>
                  <th>Số lần</th>
                  <th>Trạng thái pfSense</th>
                </tr>
              </thead>
              <tbody>
                {pagedSources.length === 0 ? (
                  <tr>
                    <td colSpan={4} style={{ textAlign: 'center', color: 'var(--muted)', padding: 24 }}>
                      Chưa ghi nhận IP tấn công DDoS
                    </td>
                  </tr>
                ) : (
                  pagedSources.map((src) => {
                    const isBlocked = blockedSet.has(src.ip)
                    return (
                      <tr key={src.ip}>
                        <td className="mono">{src.ip}</td>
                        <td className="mono" style={{ fontSize: 12 }}>{src.attack_type}</td>
                        <td className="mono" style={{ fontWeight: 700 }}>{src.count}</td>
                        <td>
                          <span style={{
                            display: 'inline-block', padding: '2px 8px', borderRadius: 999,
                            fontSize: 11.5, fontWeight: 600,
                            background: isBlocked ? 'rgba(248,81,73,.14)' : 'rgba(63,185,80,.14)',
                            color: isBlocked ? 'var(--crit)' : 'var(--ok)',
                            border: `1px solid ${isBlocked ? 'rgba(248,81,73,.35)' : 'rgba(63,185,80,.35)'}`
                          }}>
                            {isBlocked ? 'Đã chặn (pfSense)' : 'Chưa/Đã gỡ chặn'}
                          </span>
                        </td>
                      </tr>
                    )
                  })
                )}
              </tbody>
            </table>
          </div>
          <Pagination
            page={srcPage}
            total={topSources.length}
            pageSize={PAGE_SIZE}
            onChange={setSrcPage}
          />
        </div>

        <div className="card">
          <h2>
            Cảnh báo DDoS gần đây ({recentAlerts.length})
            <Link to="/alerts" style={{ fontSize: 12, display: 'inline-flex', alignItems: 'center', gap: 4 }}>
              Xem tất cả <ArrowRight size={12} />
            </Link>
          </h2>
          <div className="table-wrap" style={{ overflowX: 'auto' }}>
            <table>
              <thead>
                <tr>
                  <th>Mức độ</th>
                  <th>IP Nguồn</th>
                  <th>Loại / Tốc độ</th>
                  <th>Trạng thái</th>
                  <th>Thời gian</th>
                </tr>
              </thead>
              <tbody>
                {pagedAlerts.length === 0 ? (
                  <tr>
                    <td colSpan={5} style={{ textAlign: 'center', color: 'var(--muted)', padding: 24 }}>
                      Không có cảnh báo DDoS gần đây
                    </td>
                  </tr>
                ) : (
                  pagedAlerts.map((a) => (
                    <tr key={a.id}>
                      <td><SeverityBadge value={a.severity} /></td>
                      <td className="mono">{a.src_ip}</td>
                      <td>
                        <div style={{ fontSize: 12, fontWeight: 600 }}>{a.attack_type}</div>
                        <div style={{ fontSize: 11, color: 'var(--muted)' }}>
                          {a.rate_pps ? `${a.rate_pps} pps` : a.protocol}
                          {a.confidence ? ` • Conf: ${a.confidence}%` : ''}
                        </div>
                      </td>
                      <td><StatusBadge value={a.status} /></td>
                      <td style={{ fontSize: 11.5, color: 'var(--muted)' }}>{ago(a.created_at)}</td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
          <Pagination
            page={alertPage}
            total={recentAlerts.length}
            pageSize={PAGE_SIZE}
            onChange={setAlertPage}
          />
        </div>
      </div>
    </Layout>
  )
}
