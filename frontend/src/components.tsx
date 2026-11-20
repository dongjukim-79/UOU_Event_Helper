import type { ReactNode } from 'react'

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
