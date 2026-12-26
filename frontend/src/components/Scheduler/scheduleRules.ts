import { t } from '../../locale'
import type { Schedule } from '../../types'

export type TriggerType = Schedule['trigger_type']
export type CronCadence = 'daily' | 'weekly' | 'monthly' | 'hourly' | 'custom'

export interface ParsedCron {
  cadence: CronCadence
  time: string
  weekdays: number[]
  dayOfMonth: number
  minute: number
}

export const TRIGGER_MODES: Record<TriggerType, string> = {
  cron: t('周期计划', 'Recurring'),
  interval: t('固定间隔', 'Interval'),
  once: t('单次执行', 'Once'),
  file_watch: t('目录新文件', 'File watch'),
  window_watch: t('窗口弹出', 'Window watch'),
}

export const TRIGGER_HINTS: Record<TriggerType, string> = {
  cron: t('每天 / 每周 / 每月', 'Daily, weekly, monthly'),
  interval: t('每几分钟或小时', 'Every N min or hr'),
  once: t('指定日期时间跑一次', 'Run once at a date'),
  file_watch: t('文件夹出现新文件时', 'When a new file arrives'),
  window_watch: t('指定窗口弹出时', 'When a window opens'),
}

export const TIME_TRIGGERS: TriggerType[] = ['cron', 'interval', 'once']
export const EVENT_TRIGGERS: TriggerType[] = ['file_watch', 'window_watch']

export const WEEKDAYS = [
  t('一', 'Mo'),
  t('二', 'Tu'),
  t('三', 'We'),
  t('四', 'Th'),
  t('五', 'Fr'),
  t('六', 'Sa'),
  t('日', 'Su'),
]

export const CRON_PRESETS: Array<[string, string]> = [
  ['0 9 * * 1-5', t('工作日 09:00', 'Weekdays 09:00')],
  ['0 9 * * *', t('每天 09:00', 'Daily 09:00')],
  ['0 18 * * 1-5', t('工作日 18:00', 'Weekdays 18:00')],
  ['30 8 * * 1', t('周一 08:30', 'Mondays 08:30')],
]

export const INTERVAL_PRESETS: Array<{ value: number; unit: 1 | 60 | 3600; label: string }> = [
  { value: 5, unit: 60, label: t('每 5 分钟', '5 min') },
  { value: 15, unit: 60, label: t('每 15 分钟', '15 min') },
  { value: 30, unit: 60, label: t('每 30 分钟', '30 min') },
  { value: 1, unit: 3600, label: t('每 1 小时', '1 hr') },
  { value: 6, unit: 3600, label: t('每 6 小时', '6 hr') },
]

export const FILE_PATTERN_PRESETS: Array<[string, string]> = [
  ['*', t('全部文件', 'All files')],
  ['*.xlsx', 'Excel (.xlsx)'],
  ['*.csv', 'CSV (.csv)'],
  ['*.pdf', 'PDF (.pdf)'],
  ['*.png', t('图片 (.png)', 'Image (.png)')],
]

export const COMMON_TIMEZONES: Array<[string, string]> = [
  ['', t('跟随本机时间（默认）', 'Host PC local time (default)')],
  ['Asia/Shanghai', t('中国标准时间 · Asia/Shanghai', 'China · Asia/Shanghai')],
  ['Asia/Tokyo', t('东京 · Asia/Tokyo', 'Tokyo · Asia/Tokyo')],
  ['Asia/Singapore', t('新加坡 · Asia/Singapore', 'Singapore · Asia/Singapore')],
  ['Europe/London', t('伦敦 · Europe/London', 'London · Europe/London')],
  ['America/New_York', t('纽约 · America/New_York', 'New York · America/New_York')],
  ['America/Los_Angeles', t('洛杉矶 · America/Los_Angeles', 'Los Angeles · America/Los_Angeles')],
  ['UTC', 'UTC'],
]

export function isEventTrigger(type: TriggerType) {
  return type === 'file_watch' || type === 'window_watch'
}

function pad2(n: number) {
  return String(n).padStart(2, '0')
}

export function buildDailyCron(time: string) {
  const [hour = 9, minute = 0] = time.split(':').map(Number)
  return `${minute} ${hour} * * *`
}

export function buildWeeklyCron(time: string, selected: number[]) {
  const [hour = 9, minute = 0] = time.split(':').map(Number)
  const unique = Array.from(new Set(selected)).sort((a, b) => a - b)
  const values = unique.join(',')
  const weekdays = values === '1,2,3,4,5,6,7' ? '*' : values === '1,2,3,4,5' ? '1-5' : values || '1'
  return `${minute} ${hour} * * ${weekdays}`
}

export function buildMonthlyCron(time: string, dayOfMonth: number) {
  const [hour = 9, minute = 0] = time.split(':').map(Number)
  const day = Math.max(1, Math.min(31, Math.floor(dayOfMonth || 1)))
  return `${minute} ${hour} ${day} * *`
}

export function buildHourlyCron(minute: number) {
  const m = Math.max(0, Math.min(59, Math.floor(minute || 0)))
  return `${m} * * * *`
}

function parseWeekdaysField(field: string): number[] | null {
  if (field === '*') return [1, 2, 3, 4, 5, 6, 7]
  if (field === '1-5') return [1, 2, 3, 4, 5]
  const out = new Set<number>()
  for (const part of field.split(',')) {
    const range = /^([0-7])-([0-7])$/.exec(part)
    if (range) {
      const start = Number(range[1]) === 0 ? 7 : Number(range[1])
      const end = Number(range[2]) === 0 ? 7 : Number(range[2])
      if (start > end) return null
      for (let d = start; d <= end; d++) out.add(d)
      continue
    }
    if (!/^[0-7]$/.test(part)) return null
    out.add(Number(part) === 0 ? 7 : Number(part))
  }
  return out.size ? Array.from(out).sort((a, b) => a - b) : null
}

export function parseCronSchedule(expr: string): ParsedCron {
  const trimmed = expr.trim()
  const hourlyMatch = /^(\d{1,2}) \* \* \* \*$/.exec(trimmed)
  if (hourlyMatch && Number(hourlyMatch[1]) <= 59) {
    const minute = Number(hourlyMatch[1])
    return { cadence: 'hourly', time: `09:${pad2(minute)}`, weekdays: [1, 2, 3, 4, 5], dayOfMonth: 1, minute }
  }

  const dailyOrWeekly = /^(\d{1,2}) (\d{1,2}) \* \* (\*|[0-7,\-]+)$/.exec(trimmed)
  if (dailyOrWeekly && Number(dailyOrWeekly[1]) <= 59 && Number(dailyOrWeekly[2]) <= 23) {
    const minute = Number(dailyOrWeekly[1])
    const hour = Number(dailyOrWeekly[2])
    const time = `${pad2(hour)}:${pad2(minute)}`
    if (dailyOrWeekly[3] === '*') {
      return { cadence: 'daily', time, weekdays: [1, 2, 3, 4, 5, 6, 7], dayOfMonth: 1, minute }
    }
    const weekdays = parseWeekdaysField(dailyOrWeekly[3])
    if (weekdays) {
      return { cadence: 'weekly', time, weekdays, dayOfMonth: 1, minute }
    }
  }

  const monthlyMatch = /^(\d{1,2}) (\d{1,2}) (\d{1,2}) \* \*$/.exec(trimmed)
  if (
    monthlyMatch &&
    Number(monthlyMatch[1]) <= 59 &&
    Number(monthlyMatch[2]) <= 23 &&
    Number(monthlyMatch[3]) >= 1 &&
    Number(monthlyMatch[3]) <= 31
  ) {
    const minute = Number(monthlyMatch[1])
    const hour = Number(monthlyMatch[2])
    const dayOfMonth = Number(monthlyMatch[3])
    return {
      cadence: 'monthly',
      time: `${pad2(hour)}:${pad2(minute)}`,
      weekdays: [1, 2, 3, 4, 5],
      dayOfMonth,
      minute,
    }
  }

  return { cadence: 'custom', time: '09:00', weekdays: [1, 2, 3, 4, 5], dayOfMonth: 1, minute: 0 }
}

export function decomposeInterval(seconds?: number | null): { value: number; unit: 1 | 60 | 3600 } {
  if (!seconds || seconds < 5) return { value: 5, unit: 60 }
  if (seconds % 3600 === 0) return { value: seconds / 3600, unit: 3600 }
  if (seconds % 60 === 0) return { value: seconds / 60, unit: 60 }
  return { value: seconds, unit: 1 }
}

export function formatIntervalSeconds(seconds?: number | null): string {
  const total = Math.max(0, Math.floor(seconds || 0))
  if (!total) return t('未设置间隔', 'No interval')
  if (total % 3600 === 0) {
    const hours = total / 3600
    return t(`每 ${hours} 小时`, `Every ${hours} hr`)
  }
  if (total % 60 === 0) {
    const mins = total / 60
    return t(`每 ${mins} 分钟`, `Every ${mins} min`)
  }
  return t(`每 ${total} 秒`, `Every ${total} s`)
}

export function formatLocalDateTimeInput(date: Date): string {
  return `${date.getFullYear()}-${pad2(date.getMonth() + 1)}-${pad2(date.getDate())}T${pad2(date.getHours())}:${pad2(date.getMinutes())}:00`
}

export function defaultOnceDateTime(): string {
  const d = new Date(Date.now() + 60 * 60 * 1000)
  d.setSeconds(0, 0)
  return formatLocalDateTimeInput(d)
}

export function formatCronSummary(expr: string): string {
  const parsed = parseCronSchedule(expr)
  if (parsed.cadence === 'daily') return t('每天 ', 'Daily ') + parsed.time
  if (parsed.cadence === 'hourly') {
    return parsed.minute === 0
      ? t('每小时整点', 'Hourly')
      : t(`每小时 :${pad2(parsed.minute)}`, `Hourly :${pad2(parsed.minute)}`)
  }
  if (parsed.cadence === 'monthly') {
    return t(`每月 ${parsed.dayOfMonth} 日 ${parsed.time}`, `Monthly day ${parsed.dayOfMonth} · ${parsed.time}`)
  }
  if (parsed.cadence === 'weekly') {
    const key = parsed.weekdays.join(',')
    const dayText =
      key === '1,2,3,4,5,6,7'
        ? t('每天', 'Daily')
        : key === '1,2,3,4,5'
          ? t('工作日', 'Weekdays')
          : t('周', '') + parsed.weekdays.map((d) => WEEKDAYS[d - 1]).join(t('、', ', '))
    return `${dayText} ${parsed.time}`
  }
  return CRON_PRESETS.find(([value]) => value === expr.trim())?.[1] || expr.trim() || t('自定义 Cron', 'Custom cron')
}

export function formatScheduleRule(s: Pick<Schedule, 'trigger_type' | 'cron_expr' | 'interval_seconds' | 'run_at' | 'event_config'>): string {
  if (s.trigger_type === 'file_watch') {
    const cfg = s.event_config || {}
    return `${cfg.pattern || '*'} @ ${cfg.directory || '—'}`
  }
  if (s.trigger_type === 'window_watch') {
    const cfg = s.event_config || {}
    const parts = [cfg.title_pattern, cfg.process_pattern].filter(Boolean)
    return parts.join(' · ') || t('未配置窗口规则', 'No window pattern')
  }
  if (s.trigger_type === 'interval') return formatIntervalSeconds(s.interval_seconds)
  if (s.trigger_type === 'once') return s.run_at?.replace('T', ' ') || t('未设置时间', 'No time set')
  return formatCronSummary(s.cron_expr || '')
}
