import React from 'react'
import { Bolt, Cpu, Grid2x2, Orbit, Shield, Sparkles, Terminal } from 'lucide-react'
import type { RemoteCursorInfo } from '../../types'

export const DEVICE_COLOR_PRESETS = [
  { hex: '#365ce5', name: '钴蓝' },
  { hex: '#059669', name: '翡翠' },
  { hex: '#e11d48', name: '玫红' },
  { hex: '#d97706', name: '琥珀' },
  { hex: '#7c3aed', name: '紫罗兰' },
  { hex: '#0891b2', name: '青蓝' },
  { hex: '#ea580c', name: '炽橙' },
  { hex: '#0f172a', name: '曜黑' },
] as const

export const DEVICE_LOGO_PRESETS = [
  { id: 'fold', label: '折翼' },
  { id: 'spark', label: '星芒' },
  { id: 'shield', label: '盾徽' },
  { id: 'terminal', label: '终端' },
  { id: 'cpu', label: '芯片' },
  { id: 'orbit', label: '轨道' },
  { id: 'grid', label: '阵列' },
  { id: 'bolt', label: '闪击' },
] as const

export function formatConnectCode(raw?: string): string {
  const digits = (raw || '').replace(/\D+/g, '')
  if (digits.length === 9) return `${digits.slice(0, 3)} ${digits.slice(3, 6)} ${digits.slice(6, 9)}`
  return raw || '--- --- ---'
}

export function DeviceLogoGlyph({
  logo = 'fold',
  size = 14,
  color = 'currentColor',
  className = '',
}: {
  logo?: string
  size?: number
  color?: string
  className?: string
}) {
  const id = (logo || 'fold').trim()
  if (id === 'fold') {
    return (
      <svg width={size} height={size} viewBox="0 0 24 24" fill="none" className={className} aria-hidden="true">
        <path
          d="M21.8 3.6Q22.8 3.3 22.1 4.2L11.5 17.8Q11.1 18.3 10.4 18.5L2.4 20.2Q1.5 20.4 1.9 19.5L4.1 15Q4.4 14.4 5 14.1L14.2 10.1 5.4 9.7Q4.7 9.6 5.1 8.9L6.4 7Q6.7 6.5 7.4 6.3Z"
          fill={color}
        />
      </svg>
    )
  }
  const iconProps = { size, color, strokeWidth: 2.1, className, 'aria-hidden': true as const }
  switch (id) {
    case 'spark': return <Sparkles {...iconProps} />
    case 'shield': return <Shield {...iconProps} />
    case 'terminal': return <Terminal {...iconProps} />
    case 'cpu': return <Cpu {...iconProps} />
    case 'orbit': return <Orbit {...iconProps} />
    case 'grid': return <Grid2x2 {...iconProps} />
    case 'bolt': return <Bolt {...iconProps} />
    default:
      if (id.startsWith('data:image/')) {
        return <img src={id} alt="" width={size} height={size} className={`rounded-sm object-cover ${className}`} />
      }
      return (
        <span
          className={`inline-flex items-center justify-center font-semibold leading-none ${className}`}
          style={{ width: size, height: size, fontSize: Math.max(9, size - 2), color }}
          aria-hidden="true"
        >
          {id.slice(0, 2)}
        </span>
      )
  }
}

export function DeviceIdentityBadge({
  logo = 'fold',
  color = '#365ce5',
  size = 24,
  className = '',
}: {
  logo?: string
  color?: string
  size?: number
  className?: string
}) {
  return (
    <span
      className={`inline-flex items-center justify-center rounded-md shrink-0 ${className}`}
      style={{
        width: size,
        height: size,
        backgroundColor: `${color}18`,
        border: `1px solid ${color}42`,
      }}
    >
      <DeviceLogoGlyph logo={logo} size={Math.round(size * 0.58)} color={color} />
    </span>
  )
}

/** Figma-style colored remote cursor with custom Logo & Device Name pill. */
export const RemoteMultiplayerCursor: React.FC<{
  cursor: RemoteCursorInfo
  compact?: boolean
}> = ({ cursor, compact = false }) => {
  if (!cursor) return null
  const color = /^#[0-9a-f]{6}$/i.test(cursor.color || '') ? cursor.color : '#365ce5'
  const cx = Number.isFinite(cursor.x) ? Math.max(0, Math.min(1, cursor.x)) : 0.5
  const cy = Number.isFinite(cursor.y) ? Math.max(0, Math.min(1, cursor.y)) : 0.5
  return (
    <div
      className="pointer-events-none absolute z-30 will-change-transform"
      data-remote-cursor={cursor.id}
      data-cursor-color={color}
      style={{
        left: `${(cx * 100).toFixed(2)}%`,
        top: `${(cy * 100).toFixed(2)}%`,
        transformOrigin: '0 0',
      }}
    >
      {cursor.clicking && (
        <span
          className="absolute -left-2.5 -top-2.5 size-5 rounded-full animate-ping opacity-55"
          style={{ backgroundColor: color }}
        />
      )}
      <svg
        width={compact ? 14 : 18}
        height={compact ? 18 : 22}
        viewBox="0 0 18 22"
        className="drop-shadow-[0_1.5px_3px_rgba(15,23,42,0.38)]"
        style={{ marginLeft: -1, marginTop: -1 }}
        aria-hidden="true"
      >
        <path
          d="M1.5 1.5L15.6 12.2L9.4 13.1L6.2 19.6L1.5 1.5Z"
          fill={color}
          stroke="#ffffff"
          strokeWidth="1.9"
          strokeLinejoin="round"
        />
      </svg>
      <div
        className="inline-flex items-center gap-1 rounded-full px-1.5 py-0.5 text-white shadow-md whitespace-nowrap"
        style={{
          backgroundColor: color,
          color: '#ffffff',
          marginLeft: compact ? 8 : 11,
          marginTop: -4,
          fontSize: compact ? 9 : 10.5,
          lineHeight: 1.15,
        }}
      >
        <DeviceLogoGlyph logo={cursor.logo} size={compact ? 9 : 11} color="#ffffff" />
        <span className="font-medium max-w-[96px] truncate" style={{ color: '#ffffff' }}>{cursor.label}</span>
      </div>
    </div>
  )
}
