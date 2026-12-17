// ==============================================================
// src/pages/Reports.jsx - SOC Security Reports
// Generate, view, and download security reports (Dark + Light theme)
// ==============================================================
import React, { useState, useEffect, useCallback } from 'react'
import {
  BarChart2, RefreshCw, Download, Clock, FileText,
  CheckCircle2, Loader2, Calendar, AlertCircle, Shield, TrendingUp
} from 'lucide-react'
import Layout from '../components/layout/Layout'
import SkeletonTable from '../components/ui/SkeletonTable'
import Modal from '../components/ui/Modal'
import { getReports, getReportSchedules } from '../api/reports'
import client from '../api/client'

const REPORT_TYPES = [
  {
    id: 'executive_summary',
    label: 'Executive Summary',
    desc: 'Tổng hợp cấp cao: Alerts, Incidents, KPIs cho Ban lãnh đạo',
    icon: <TrendingUp size={20} color="#3b82f6" />,
    color: '#3b82f6',
    defaultRange: 'weekly',
  },
  {
    id: 'threat_intel',
    label: 'Threat Intelligence',
    desc: 'Báo cáo IOC, phishing URLs, IP độc hại từ Threat Intelligence',
    icon: <Shield size={20} color="#a855f7" />,
    color: '#a855f7',
    defaultRange: 'daily',
  },
  {
    id: 'incident_report',
    label: 'Incident Report',
    desc: 'Chi tiết các Cases, mức độ nghiêm trọng, trạng thái xử lý',
    icon: <AlertCircle size={20} color="#ef4444" />,
    color: '#ef4444',
    defaultRange: 'monthly',
  },
  {
    id: 'compliance',
    label: 'Compliance Report',
    desc: 'Trạng thái tuân thủ bảo mật: Audit logs, kiểm soát an toàn',
    icon: <CheckCircle2 size={20} color="#22c55e" />,
    color: '#22c55e',
    defaultRange: 'monthly',
  },
]

const FORMAT_OPTIONS = [
  { value: 'json', label: 'JSON' },
  { value: 'pdf',  label: 'PDF' },
  { value: 'csv',  label: 'CSV' },
]

const RANGE_OPTIONS = [
  { value: 'daily',   label: 'Hôm nay' },
  { value: 'weekly',  label: '7 ngày' },
  { value: 'monthly', label: '30 ngày' },
]

function formatDate(dt) {
  if (!dt) return '—'
  return new Date(dt).toLocaleString('vi-VN')
}

export default function Reports() {
  const [tab, setTab] = useState('list')
  const [reports, setReports] = useState([])
  const [schedules, setSchedules] = useState([])
  const [loading, setLoading] = useState(true)
  const [generating, setGenerating] = useState(null)
  const [selectedRange, setSelectedRange] = useState('weekly')
  const [notice, setNotice] = useState(null)
  const [preview, setPreview] = useState(null) // { report, format, url, text, rows, loading }

  const closePreview = useCallback(() => {
    setPreview(prev => {
      if (prev?.url) window.URL.revokeObjectURL(prev.url)
      return null
    })
  }, [])

  const handlePreview = async (report) => {
    const fmt = (report.format || 'json').toLowerCase()
    setPreview({ report, format: fmt, url: null, text: '', rows: null, loading: true })
    try {
      const res = await client.get(`/api/v1/reports/${report.id}/download`, { responseType: 'blob' })
      if (fmt === 'pdf') {
        const blob = new Blob([res.data], { type: 'application/pdf' })
        const url = window.URL.createObjectURL(blob)
        setPreview({ report, format: fmt, url, text: '', rows: null, loading: false })
      } else {
        const rawText = await res.data.text()
        if (fmt === 'json') {
          let pretty = rawText
          try {
            pretty = JSON.stringify(JSON.parse(rawText), null, 2)
          } catch {
            // keep rawText
          }
          setPreview({ report, format: fmt, url: null, text: pretty, rows: null, loading: false })
        } else {
          const clean = rawText.replace(/^\uFEFF/, '')
          const rows = clean
            .split(/\r?\n/)
            .filter(line => line.trim() !== '')
            .map(line => line.split(',').map(cell => cell.replace(/^"|"$/g, '')))
          setPreview({ report, format: fmt, url: null, text: clean, rows, loading: false })
        }
      }
    } catch {
      closePreview()
      setNotice({ type: 'error', msg: 'Không thể xem trước báo cáo này. Vui lòng thử lại.' })
      setTimeout(() => setNotice(null), 4000)
    }
  }

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const [r1, r2] = await Promise.all([getReports(), getReportSchedules()])
      setReports(r1.data?.data || [])
      setSchedules(r2.data?.data || [])
    } catch {
      setReports([])
      setSchedules([])
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => { load() }, [load])

  const handleGenerate = async (type, format = 'json') => {
    setGenerating(`${type.id}-${format}`)
    setNotice({ type: 'info', msg: `Đang tạo báo cáo ${type.label} (${format.toUpperCase()})...` })
    try {
      const res = await client.post('/api/v1/reports/generate', {
        type: type.id,
        format,
        range: selectedRange,
      })
      const resData = res.data || {}
      setNotice({
        type: 'success',
        msg: resData.message || `Đã tạo thành công báo cáo ${type.label}!`,
      })
      load()
    } catch (err) {
      setNotice({
        type: 'error',
        msg: err.response?.data?.detail || err.message || 'Lỗi tạo báo cáo',
      })
    } finally {
      setGenerating(null)
      setTimeout(() => setNotice(null), 5000)
    }
  }

  const handleDownload = async (report) => {
    const fmt = (report.format || 'json').toLowerCase()
    const mimeMap = {
      pdf: 'application/pdf',
      csv: 'text/csv;charset=utf-8',
      json: 'application/json;charset=utf-8',
    }
    try {
      const res = await client.get(`/api/v1/reports/${report.id}/download`, { responseType: 'blob' })
      const blob = new Blob([res.data], { type: mimeMap[fmt] || 'application/octet-stream' })
      const url = window.URL.createObjectURL(blob)
      const link = document.createElement('a')
      link.href = url
      link.setAttribute('download', `${report.type}_${report.range}_${report.id}.${fmt}`)
      document.body.appendChild(link)
      link.click()
      link.remove()
      window.URL.revokeObjectURL(url)
    } catch {
      setNotice({ type: 'error', msg: 'Không thể tải báo cáo này. Vui lòng khởi động lại SOC Server và thử lại.' })
      setTimeout(() => setNotice(null), 4000)
    }
  }

  return (
    <Layout title="Báo cáo">
      {/* Header */}
      <div className="ph">
        <div className="ph-left">
          <div className="ic"><BarChart2 size={20} /></div>
          <div>
            <h1>Báo cáo An ninh (Reports)</h1>
            <p>Tạo, xuất (PDF / CSV / JSON) và quản lý báo cáo bảo mật</p>
          </div>
        </div>
        <div className="act" style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
          <div style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
            <span style={{ fontSize: 12.5, color: 'var(--muted)', fontWeight: 600 }}>Kỳ báo cáo:</span>
            <select
              value={selectedRange}
              onChange={(e) => setSelectedRange(e.target.value)}
              style={{
                padding: '6px 10px',
                borderRadius: 6,
                border: '1px solid var(--line)',
                background: 'var(--panel)',
                color: 'var(--text)',
                fontSize: 13,
              }}
            >
              {RANGE_OPTIONS.map(opt => (
                <option key={opt.value} value={opt.value}>{opt.label}</option>
              ))}
            </select>
          </div>
          <button className="b2" onClick={load} disabled={loading}>
            <RefreshCw size={14} className={loading ? 'spin' : ''} /> Làm mới
          </button>
        </div>
      </div>

      {/* Notice Banner */}
      {notice && (
        <div style={{
          marginBottom: 16,
          padding: '10px 16px',
          borderRadius: 8,
          fontSize: 13,
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          background: notice.type === 'success' ? 'rgba(63,185,80,0.12)' : notice.type === 'error' ? 'rgba(248,81,73,0.12)' : 'rgba(88,166,255,0.12)',
          border: `1px solid ${notice.type === 'success' ? 'var(--ok)' : notice.type === 'error' ? 'var(--crit)' : 'var(--accent)'}`,
          color: notice.type === 'success' ? 'var(--ok)' : notice.type === 'error' ? 'var(--crit)' : 'var(--accent)',
        }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            {notice.type === 'info' && <Loader2 size={14} className="spin" />}
            {notice.type === 'success' && <CheckCircle2 size={14} />}
            {notice.type === 'error' && <AlertCircle size={14} />}
            {notice.msg}
          </div>
          <button onClick={() => setNotice(null)} style={{ background: 'none', border: 'none', color: 'inherit', cursor: 'pointer', fontSize: 14 }}>✕</button>
        </div>
      )}

      {/* Quick Generate Cards (Theme-adaptive) */}
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(260px, 1fr))', gap: 12, marginBottom: 16 }}>
        {REPORT_TYPES.map(type => (
          <div
            key={type.id}
            className="card"
            style={{
              padding: 16,
              background: 'var(--panel)',
              border: '1px solid var(--line)',
              borderTop: `3px solid ${type.color}`,
              transition: 'all 0.2s',
            }}
          >
            <div style={{ display: 'flex', alignItems: 'flex-start', gap: 12 }}>
              <div style={{
                width: 42, height: 42, borderRadius: 10,
                background: `${type.color}18`,
                border: `1px solid ${type.color}35`,
                display: 'flex', alignItems: 'center', justifyContent: 'center',
                flexShrink: 0,
              }}>
                {type.icon}
              </div>
              <div style={{ flex: 1 }}>
                <div style={{ fontWeight: 700, color: 'var(--text)', fontSize: 14, marginBottom: 4 }}>
                  {type.label}
                </div>
                <div style={{ fontSize: 12, color: 'var(--muted)', lineHeight: 1.5, marginBottom: 12 }}>
                  {type.desc}
                </div>
                <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                  {FORMAT_OPTIONS.map(f => {
                    const isBusy = generating === `${type.id}-${f.value}`
                    return (
                      <button
                        key={f.value}
                        onClick={() => handleGenerate(type, f.value)}
                        disabled={Boolean(generating)}
                        style={{
                          padding: '5px 12px',
                          borderRadius: 6,
                          border: `1px solid ${type.color}55`,
                          background: isBusy ? 'var(--panel2)' : `${type.color}14`,
                          color: isBusy ? 'var(--muted)' : type.color,
                          fontSize: 11.5,
                          fontWeight: 700,
                          cursor: generating ? 'not-allowed' : 'pointer',
                          display: 'inline-flex', alignItems: 'center', gap: 5,
                          transition: 'all 0.15s',
                        }}
                      >
                        {isBusy && <Loader2 size={11} className="spin" />}
                        {f.label}
                      </button>
                    )
                  })}
                </div>
              </div>
            </div>
          </div>
        ))}
      </div>

      {/* Tabs */}
      <div className="card" style={{ padding: 0 }}>
        <div className="tabs" style={{ padding: '16px 16px 0' }}>
          <button className={`tab ${tab === 'list' ? 'on' : ''}`} onClick={() => setTab('list')}>
            <FileText size={14} style={{ marginRight: 5 }} />
            Báo cáo đã tạo ({reports.length})
          </button>
          <button className={`tab ${tab === 'schedules' ? 'on' : ''}`} onClick={() => setTab('schedules')}>
            <Calendar size={14} style={{ marginRight: 5 }} />
            Lịch tự động ({schedules.length})
          </button>
        </div>

        {loading ? (
          <div style={{ padding: 16 }}><SkeletonTable cols={5} rows={5} /></div>
        ) : tab === 'list' ? (
          <div className="tw">
            <table>
              <thead>
                <tr>
                  <th style={{ width: 60 }}>#</th>
                  <th>Loại báo cáo</th>
                  <th style={{ width: 110 }}>Kỳ báo cáo</th>
                  <th style={{ width: 90 }}>Định dạng</th>
                  <th style={{ width: 160 }}>Ngày tạo</th>
                  <th style={{ width: 170, textAlign: 'center' }}>Thao tác</th>
                </tr>
              </thead>
              <tbody>
                {reports.length === 0 ? (
                  <tr>
                    <td colSpan={6} style={{ textAlign: 'center', padding: 40, color: 'var(--muted)' }}>
                      <BarChart2 size={28} style={{ margin: '0 auto 12px', display: 'block', color: 'var(--muted)' }} />
                      Chưa có báo cáo nào. Nhấn các nút bên trên để tạo báo cáo.
                    </td>
                  </tr>
                ) : reports.map(r => {
                  const typeCfg = REPORT_TYPES.find(t => t.id === r.type) || REPORT_TYPES[0]
                  return (
                    <tr key={r.id} className="cl">
                      <td style={{ color: 'var(--muted)', fontSize: 12 }}>#{r.id}</td>
                      <td>
                        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                          <div style={{
                            width: 28, height: 28, borderRadius: 6,
                            background: `${typeCfg.color}18`,
                            display: 'flex', alignItems: 'center', justifyContent: 'center',
                          }}>
                            {React.cloneElement(typeCfg.icon, { size: 14 })}
                          </div>
                          <span style={{ fontWeight: 600, color: 'var(--text)', fontSize: 13 }}>
                            {typeCfg.label}
                          </span>
                        </div>
                      </td>
                      <td>
                        <span className="tag" style={{ textTransform: 'capitalize' }}>{r.range}</span>
                      </td>
                      <td>
                        <span style={{
                          padding: '2px 8px', borderRadius: 5,
                          background: 'var(--panel2)',
                          border: '1px solid var(--line)',
                          color: 'var(--text)',
                          fontSize: 11, fontWeight: 700,
                          textTransform: 'uppercase',
                          fontFamily: 'monospace',
                        }}>
                          {r.format || 'json'}
                        </span>
                      </td>
                      <td style={{ fontSize: 12, color: 'var(--muted)' }}>{formatDate(r.created_at)}</td>
                      <td style={{ textAlign: 'center' }}>
                        <div style={{ display: 'inline-flex', alignItems: 'center', gap: 10 }}>
                          <button
                            onClick={() => handlePreview(r)}
                            className="lnk"
                            title="Xem trước nội dung báo cáo"
                            style={{ display: 'inline-flex', alignItems: 'center', gap: 4, fontSize: 12 }}
                          >
                            <i className="bx bx-show" style={{ fontSize: 16 }} />
                            Xem
                          </button>
                          <button
                            onClick={() => handleDownload(r)}
                            className="lnk"
                            title="Tải xuống file báo cáo"
                            style={{ display: 'inline-flex', alignItems: 'center', gap: 4, fontSize: 12 }}
                          >
                            <Download size={13} /> Tải về
                          </button>
                        </div>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="tw">
            <table>
              <thead>
                <tr>
                  <th>Tên lịch trình</th>
                  <th style={{ width: 130 }}>Loại</th>
                  <th style={{ width: 140 }}>Cron Schedule</th>
                  <th>Người nhận email</th>
                  <th style={{ width: 100 }}>Trạng thái</th>
                </tr>
              </thead>
              <tbody>
                {schedules.length === 0 ? (
                  <tr>
                    <td colSpan={5} style={{ textAlign: 'center', padding: 40, color: 'var(--muted)' }}>
                      <Clock size={28} style={{ margin: '0 auto 12px', display: 'block', color: 'var(--muted)' }} />
                      Chưa có lịch tự động nào được thiết lập.
                    </td>
                  </tr>
                ) : schedules.map(s => (
                  <tr key={s.id} className="cl">
                    <td style={{ fontWeight: 600, color: 'var(--text)' }}>{s.name}</td>
                    <td>
                      <span className="tag" style={{ textTransform: 'capitalize' }}>{s.type}</span>
                    </td>
                    <td>
                      <span style={{ fontFamily: 'monospace', fontSize: 12, color: 'var(--accent)' }}>{s.cron}</span>
                    </td>
                    <td style={{ fontSize: 13, color: 'var(--muted)' }}>
                      {s.recipients || '—'}
                    </td>
                    <td>
                      {s.enabled
                        ? <span className="tag s-low">Bật</span>
                        : <span className="tag">Tắt</span>
                      }
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Preview Modal */}
      <Modal
        open={Boolean(preview)}
        onClose={closePreview}
        size="lg"
        title={
          preview
            ? `Xem trước báo cáo #${preview.report.id} (${(preview.format || 'json').toUpperCase()})`
            : 'Xem trước báo cáo'
        }
        footer={
          preview && (
            <>
              <button className="b2" onClick={closePreview}>Đóng</button>
              <button className="b1" onClick={() => handleDownload(preview.report)}>
                <Download size={14} /> Tải về
              </button>
            </>
          )
        }
      >
        {preview?.loading ? (
          <div style={{ padding: 40, textAlign: 'center', color: 'var(--muted)' }}>
            <Loader2 size={24} className="spin" style={{ margin: '0 auto 10px', display: 'block' }} />
            Đang tải nội dung báo cáo...
          </div>
        ) : preview?.format === 'pdf' && preview?.url ? (
          <iframe
            src={preview.url}
            title="PDF Preview"
            style={{
              width: '100%',
              height: '70vh',
              border: '1px solid var(--line)',
              borderRadius: 8,
              background: '#ffffff',
            }}
          />
        ) : preview?.format === 'csv' && preview?.rows ? (
          <div className="tw" style={{ maxHeight: '65vh', overflow: 'auto', border: '1px solid var(--line)', borderRadius: 8 }}>
            <table>
              <tbody>
                {preview.rows.map((row, rIdx) => (
                  <tr key={rIdx}>
                    {row.map((cell, cIdx) => (
                      <td
                        key={cIdx}
                        style={{
                          fontWeight: rIdx === 0 || row.length <= 2 && cIdx === 0 ? 600 : 400,
                          fontSize: 12.5,
                          color: 'var(--text)',
                        }}
                      >
                        {cell}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <pre
            style={{
              margin: 0,
              padding: 14,
              maxHeight: '65vh',
              overflow: 'auto',
              background: 'var(--panel2)',
              border: '1px solid var(--line)',
              borderRadius: 8,
              color: 'var(--text)',
              fontSize: 12.5,
              fontFamily: 'var(--font-mono)',
              whiteSpace: 'pre-wrap',
              wordBreak: 'break-word',
            }}
          >
            {preview?.text || 'Không có dữ liệu hiển thị'}
          </pre>
        )}
      </Modal>
    </Layout>
  )
}
