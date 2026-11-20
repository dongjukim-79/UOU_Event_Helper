import type { ReactNode } from 'react'
import type { Locality } from './api'

export function ErrorBox({ message, children }: { message: string; children?: ReactNode }) {
  return (
    <div className="notice notice-error" role="alert">
      <strong>오류:</strong> {message}
      {children && <div className="notice-actions">{children}</div>}
    </div>
  )
}

export function InfoBox({ children }: { children: ReactNode }) {
  return (
    <div className="notice notice-info" role="note">
      {children}
    </div>
  )
}

// 색만으로 구분하지 않도록 배지마다 글자를 함께 쓴다.
export function LocalityBadge({ locality }: { locality: Locality }) {
  return locality === 'external' ? (
    <span className="badge badge-warn">
      외부<span className="sr-only"> — 학외로 요청이 나가는 공급자</span>
    </span>
  ) : (
    <span className="badge badge-ok">
      온프레미스<span className="sr-only"> — 학내·개인 장비의 공급자</span>
    </span>
  )
}

// tone 'today'는 학교 노랑(강조 전용) — '오늘' 표시에만 쓴다.
export function Badge({ tone = 'plain', children, title }: { tone?: 'plain' | 'ok' | 'warn' | 'danger' | 'info' | 'today'; children: ReactNode; title?: string }) {
  return (
    <span className={`badge badge-${tone}`} title={title}>
      {children}
    </span>
  )
}

export function newId(prefix: string): string {
  const rand = Math.random().toString(36).slice(2, 8)
  return `${prefix}_${Date.now().toString(36)}${rand}`
}
