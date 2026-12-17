// ==============================================================
// src/components/ui/Pagination.jsx
// ==============================================================
import React from 'react'

function getPageItems(page, totalPages) {
  if (totalPages <= 6) {
    return Array.from({ length: totalPages }, (_, i) => i + 1)
  }
  if (page <= 3) {
    return [1, 2, 3, 4, '...', totalPages]
  }
  if (page >= totalPages - 2) {
    return [1, '...', totalPages - 3, totalPages - 2, totalPages - 1, totalPages]
  }
  return [1, '...', page - 1, page, page + 1, '...', totalPages]
}

export default function Pagination({ page, total, pageSize = 50, onChange }) {
  const totalPages = Math.max(1, Math.ceil(total / pageSize))
  const safePage = Math.min(Math.max(1, page), totalPages)
  const from = total === 0 ? 0 : (safePage - 1) * pageSize + 1
  const to   = Math.min(safePage * pageSize, total)
  const items = getPageItems(safePage, totalPages)

  return (
    <div className="pagination">
      <span className="pagination-info">
        {total === 0 ? 'Không có dữ liệu' : `${from}–${to} / ${total} mục`}
      </span>
      <div className="pagination-btns">
        <button
          className="pg-btn"
          disabled={safePage <= 1}
          onClick={() => onChange(safePage - 1)}
          aria-label="Trang trước"
        >‹</button>
        {items.map((item, idx) =>
          item === '...' ? (
            <span key={`dots-${idx}`} style={{ padding: '0 6px', color: 'var(--muted)', fontSize: 12 }}>
              ...
            </span>
          ) : (
            <button
              key={item}
              className={`pg-btn${item === safePage ? ' on' : ''}`}
              onClick={() => onChange(item)}
            >{item}</button>
          )
        )}
        <button
          className="pg-btn"
          disabled={safePage >= totalPages}
          onClick={() => onChange(safePage + 1)}
          aria-label="Trang sau"
        >›</button>
      </div>
    </div>
  )
}
