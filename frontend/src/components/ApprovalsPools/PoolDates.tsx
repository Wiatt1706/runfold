import { useState } from 'react'
import * as Popover from '@radix-ui/react-popover'
import { CalendarDays, ChevronLeft, ChevronRight, X } from 'lucide-react'
import type { PoolDateRange, PoolTimestamp } from '../../api/client'
import { t } from '../../locale'

export const times: Record<PoolTimestamp, string> = {
  created_at: t('创建时间', 'Created at'),
  updated_at: t('修改时间', 'Updated at'),
  consumed_at: t('取用时间', 'Consumed at'),
}
export const timeKeys = Object.keys(times) as PoolTimestamp[]

function iso(day: Date) {
  return [day.getFullYear().toString().padStart(4, '0'), String(day.getMonth() + 1).padStart(2, '0'),
    String(day.getDate()).padStart(2, '0')].join('-')
}

function valid(day: string) {
  return /^\d{4}-\d{2}-\d{2}$/.test(day) && !day.startsWith('0000') && iso(new Date(day + 'T12:00:00')) === day
}

export function dateLabel({ date_field, date_from, date_to, time_from, time_to }: PoolDateRange) {
  const from = [date_from, time_from].filter(Boolean).join(' ')
  const to = [date_to, time_to].filter(Boolean).join(' ')
  const range = from === to ? from : (from || '…') + ' – ' + (to || '…')
  return times[date_field] + ' · ' + range
}

type Props = { value: PoolDateRange | null; change: (value: PoolDateRange | null) => void }

function Calendar({ value, change }: Props) {
  const now = new Date()
  const [field, setField] = useState<PoolTimestamp>(value?.date_field || 'created_at')
  const [start, setStart] = useState(value?.date_from || '')
  const [end, setEnd] = useState(value?.date_to || '')
  const [fromTime, setFromTime] = useState(value?.time_from || '')
  const [toTime, setToTime] = useState(value?.time_to || '')
  const [target, setTarget] = useState<'start' | 'end'>('start')
  const [month, show] = useState(() => new Date((start || end || iso(now)) + 'T12:00:00'))
  const year = month.getFullYear()
  const index = month.getMonth()
  const first = (new Date(year, index, 1).getDay() + 6) % 7
  const count = new Date(year, index + 1, 0).getDate()
  const error = (start && !valid(start)) || (end && !valid(end))
    ? t('请输入有效日期，格式为 YYYY-MM-DD', 'Enter a valid date in YYYY-MM-DD format')
    : [fromTime, toTime].some(time => time && !/^([01]\d|2[0-3]):[0-5]\d$/.test(time))
      ? t('请输入 24 小时时间，例如 09:30', 'Enter a time such as 09:30')
    : (fromTime && !start) || (toTime && !end) ? t('请填写对应日期', 'A time requires a date')
    : start && end && end + (toTime || '23:59') < start + (fromTime || '00:00')
      ? t('结束时间不能早于开始时间', 'End time precedes start time') : ''
  function pick(day: string) {
    if (target === 'start') {
      setStart(day)
      setEnd(day)
      setTarget('end')
    } else {
      if (start && day < start) { setEnd(start); setStart(day) }
      else setEnd(day)
      setTarget('start')
    }
  }
  return <form className="pool-calendar" onSubmit={e => {
    e.preventDefault()
    if (!error && (start || end)) change({
      date_field: field, ...(start && { date_from: start }), ...(end && { date_to: end }),
      ...(fromTime && { time_from: fromTime }), ...(toTime && { time_to: toTime }),
    })
  }}>
    <div className="segments">
      {timeKeys.map(key => <button key={key} type="button" aria-pressed={key === field}
        onClick={() => setField(key)}>{times[key]}</button>)}
    </div>
    <div className="pool-periods">
      {[t('今天', 'Today'), t('昨天', 'Yesterday'), t('近 7 天', 'Last 7 days'), t('近 30 天', 'Last 30 days')].map((label, i) =>
        <button key={label} type="button" className="ghost" onClick={() => {
          const from = new Date(now.getFullYear(), now.getMonth(), now.getDate() - [0, 1, 6, 29][i])
          setStart(iso(from))
          setEnd(iso(i === 1 ? from : now))
          setFromTime('')
          setToTime('')
          show(i === 1 ? from : now)
          setTarget('start')
        }}>{label}</button>)}
    </div>
    <div className="pool-date-inputs">
      {(['start', 'end'] as const).map(side => <label key={side} className="field">
        {side === 'start' ? t('开始日期', 'Start date') : t('结束日期', 'End date')}
        <input placeholder="YYYY-MM-DD" value={side === 'start' ? start : end} maxLength={10}
          data-active={side === target} onFocus={() => setTarget(side)}
          onChange={e => {
            const day = e.target.value
            if (side === 'start') setStart(day)
            else setEnd(day)
            if (valid(day)) show(new Date(day + 'T12:00:00'))
          }} />
      </label>)}
      <input aria-label={t('开始时分', 'Start time')} placeholder="00:00" maxLength={5} value={fromTime}
        onChange={e => setFromTime(e.target.value)} />
      <input aria-label={t('结束时分', 'End time')} placeholder="23:59" maxLength={5} value={toTime}
        onChange={e => setToTime(e.target.value)} />
    </div>
    <div className="bar">
      <button type="button" className="icon-btn ghost" aria-label={t('上个月', 'Previous month')}
        onClick={() => show(new Date(year, index - 1, 1))}><ChevronLeft /></button>
      <strong>{month.toLocaleDateString(t('zh-CN', 'en-US'), { year: 'numeric', month: 'long' })}</strong>
      <button type="button" className="icon-btn ghost" aria-label={t('下个月', 'Next month')}
        onClick={() => show(new Date(year, index + 1, 1))}><ChevronRight /></button>
    </div>
    <div className="pool-days">
      {t('一 二 三 四 五 六 日', 'Mo Tu We Th Fr Sa Su').split(' ').map(d => <small key={d}>{d}</small>)}
      {Array.from({ length: count }, (_, i) => {
        const day = iso(new Date(year, index, i + 1))
        return <button key={day} type="button" className="ghost" style={!i ? { gridColumnStart: first + 1 } : undefined}
          aria-label={day} aria-current={day === iso(now) ? 'date' : undefined} aria-pressed={day === start || day === end}
          data-between={!!start && !!end && day > start && day < end} onClick={() => pick(day)}>{i + 1}</button>
      })}
    </div>
    {error ? <small role="alert">{error}</small> :
      <small>{t('时分选填，默认整天。留空一端表示不限。', 'Time is optional. Leave either date blank for no limit.')}</small>}
    <div className="bar">
      <button type="button" className="ghost" onClick={() => change(null)}>{t('清除日期', 'Clear dates')}</button>
      <button className="primary" disabled={!!error || (!start && !end)}>{t('应用筛选', 'Apply filter')}</button>
    </div>
  </form>
}

export function PoolDates({ value, change }: Props) {
  const [open, setOpen] = useState(false)
  const label = t('日期筛选', 'Filter by date')
  return <Popover.Root open={open} onOpenChange={setOpen}>
    <Popover.Trigger className="pool-date-trigger" aria-label={label} aria-pressed={!!value}
      title={value ? dateLabel(value) : label}><CalendarDays /><span>{t('日期', 'Date')}</span></Popover.Trigger>
    <Popover.Portal>
      <Popover.Content className="ops-ui pool-menu pool-date-popup" sideOffset={6} collisionPadding={10} align="end" aria-label={label}>
        <Calendar value={value} change={next => { change(next); setOpen(false) }} />
      </Popover.Content>
    </Popover.Portal>
  </Popover.Root>
}

export function DateSummary({ value, change }: Props) {
  return value && <div className="pool-date-summary">
    <button className="ghost" title={t('清除日期', 'Clear dates')} aria-label={t('清除日期', 'Clear dates')} onClick={() => change(null)}>
      <CalendarDays />{dateLabel(value)}<X />
    </button>
  </div>
}
