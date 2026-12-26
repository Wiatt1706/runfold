import { useEffect, useMemo, useState } from 'react'
import {
  AppWindow,
  CalendarClock,
  CalendarDays,
  ChevronRight,
  Clock3,
  FolderSearch,
  RefreshCw,
  SlidersHorizontal,
  Timer,
} from 'lucide-react'
import { OpsDialog } from '../Operations'
import { api } from '../../api/client'
import { t } from '../../locale'
import type { Schedule, WindowInfo, Workflow, WorkflowVersionRef } from '../../types'
import type { VersionSummary } from '../../types/workflowVersions'
import {
  COMMON_TIMEZONES,
  CRON_PRESETS,
  EVENT_TRIGGERS,
  FILE_PATTERN_PRESETS,
  INTERVAL_PRESETS,
  TIME_TRIGGERS,
  TRIGGER_HINTS,
  TRIGGER_MODES,
  WEEKDAYS,
  buildDailyCron,
  buildHourlyCron,
  buildMonthlyCron,
  buildWeeklyCron,
  decomposeInterval,
  defaultOnceDateTime,
  formatIntervalSeconds,
  formatLocalDateTimeInput,
  formatScheduleRule,
  isEventTrigger,
  parseCronSchedule,
  type CronCadence,
  type TriggerType,
} from './scheduleRules'

const modeIcons = {
  cron: CalendarDays,
  interval: Timer,
  once: Clock3,
  file_watch: FolderSearch,
  window_watch: AppWindow,
}

const followDraft = t('跟随草稿', 'Follow draft')
const commonTzValues = new Set(COMMON_TIMEZONES.map(([v]) => v))

export function versionLabel(item: WorkflowVersionRef) {
  if (item.version_number) return 'v' + item.version_number
  return item.version_id ? t('已绑定版本', 'Pinned version') : followDraft
}

function useVersionOptions(workflowId: string | undefined) {
  const [result, setResult] = useState<{ workflowId: string; versions: VersionSummary[]; failed?: boolean }>()
  const [revision, refresh] = useState(0)
  useEffect(() => {
    if (!workflowId) return
    let active = true
    const controller = new AbortController()
    const timer = window.setTimeout(async () => {
      const timeout = window.setTimeout(() => controller.abort(), 12000)
      try {
        const data = await api.listWorkflowVersions(workflowId, controller.signal)
        if (active) setResult({ workflowId, versions: data.versions ?? [] })
      } catch {
        if (active) setResult({ workflowId, versions: [], failed: true })
      } finally {
        clearTimeout(timeout)
      }
    }, 0)
    return () => {
      active = false
      clearTimeout(timer)
      controller.abort()
    }
  }, [workflowId, revision])
  return {
    result: result?.workflowId === workflowId ? result : undefined,
    retry: () => {
      setResult(undefined)
      refresh((n) => n + 1)
    },
  }
}

function quickOnceTime(kind: '10m' | '1h' | 'today18' | 'tomorrow9'): string {
  const now = new Date()
  if (kind === '10m') {
    const d = new Date(now.getTime() + 10 * 60 * 1000)
    d.setSeconds(0, 0)
    return formatLocalDateTimeInput(d)
  }
  if (kind === '1h') {
    const d = new Date(now.getTime() + 60 * 60 * 1000)
    d.setSeconds(0, 0)
    return formatLocalDateTimeInput(d)
  }
  if (kind === 'today18') {
    const d = new Date(now)
    d.setHours(18, 0, 0, 0)
    if (d.getTime() <= now.getTime()) d.setDate(d.getDate() + 1)
    return formatLocalDateTimeInput(d)
  }
  const d = new Date(now)
  d.setDate(d.getDate() + 1)
  d.setHours(9, 0, 0, 0)
  return formatLocalDateTimeInput(d)
}

export function ScheduleForm({
  value,
  workflows,
  save,
  busy,
  close,
}: {
  value: Schedule | null
  workflows: Workflow[]
  save: (data: Partial<Schedule>) => Promise<void>
  busy: boolean
  close: () => void
}) {
  const initialCron = value?.cron_expr || CRON_PRESETS[0][0]
  const initialParsed = useMemo(() => parseCronSchedule(initialCron), [initialCron])
  const initialInterval = useMemo(() => decomposeInterval(value?.interval_seconds), [value?.interval_seconds])
  const initialTz = value?.timezone || ''

  const [workflow, setWorkflow] = useState(value?.workflow_id || workflows[0]?.id || '')
  const [choice, setChoice] = useState(value ? value.version_id ?? '' : undefined)
  const [name, setName] = useState(value?.name || '')
  const [mode, setMode] = useState<TriggerType>(value?.trigger_type || 'cron')

  // Cron visual builder state
  const [cron, setCron] = useState(initialCron)
  const [cadence, setCadence] = useState<CronCadence>(initialParsed.cadence)
  const [timeOfDay, setTimeOfDay] = useState(initialParsed.time)
  const [weekdays, setWeekdays] = useState<number[]>(initialParsed.weekdays)
  const [dayOfMonth, setDayOfMonth] = useState(initialParsed.dayOfMonth)
  const [hourlyMinute, setHourlyMinute] = useState(initialParsed.minute)

  // Interval & once state
  const [interval, setIntervalValue] = useState(initialInterval.value)
  const [unit, setUnit] = useState<1 | 60 | 3600>(initialInterval.unit)
  const [once, setOnce] = useState(value?.run_at?.replace(' ', 'T') || '')

  // Event trigger state
  const [eventCfg, setEventCfg] = useState<Record<string, any>>(value?.event_config || {})
  const [windowPickerOpen, setWindowPickerOpen] = useState(false)
  const [windowList, setWindowList] = useState<WindowInfo[]>([])
  const [windowLoading, setWindowLoading] = useState(false)
  const [windowError, setWindowError] = useState('')

  // Advanced state
  const [overlap, setOverlap] = useState(value?.prevent_overlap ?? true)
  const [timezone, setTimezone] = useState(initialTz)
  const [customTz, setCustomTz] = useState(!!initialTz && !commonTzValues.has(initialTz))
  const [retries, setRetries] = useState(value?.max_retries ?? 0)
  const [catchUp, setCatchUp] = useState(value?.catch_up_missed ?? false)
  const [vars, setVars] = useState(JSON.stringify(value?.variables || {}, null, 2))
  const [error, setError] = useState('')
  const [preview, setPreview] = useState<{ expr: string; next_times: string[]; valid: boolean }>()

  const id = workflow || workflows[0]?.id
  const activeWorkflow = useMemo(() => workflows.find((w) => w.id === id), [workflows, id])
  const { result, retry } = useVersionOptions(id)
  // An explicit empty choice means draft, even if a newer version is available.
  const versionId = choice ?? (result && !result.failed ? result.versions[0]?.id ?? '' : undefined)
  const selected = result?.versions.find((item) => item.id === versionId)
  const changed = value && versionId !== (value.version_id ?? '')
  const versionReady = !!result && versionId !== undefined

  useEffect(() => {
    if (mode !== 'cron') return
    let valid = true
    setPreview(undefined)
    const timer = setTimeout(async () => {
      try {
        const data = await api.cronPreview(cron, 5, timezone.trim())
        if (valid) setPreview({ ...data, expr: cron })
      } catch {
        if (valid) setPreview({ expr: cron, valid: false, next_times: [] })
      }
    }, 220)
    return () => {
      valid = false
      clearTimeout(timer)
    }
  }, [cron, mode, timezone])

  function applyCronPreset(expr: string) {
    const parsed = parseCronSchedule(expr)
    setCron(expr)
    setCadence(parsed.cadence)
    setTimeOfDay(parsed.time)
    setWeekdays(parsed.weekdays)
    setDayOfMonth(parsed.dayOfMonth)
    setHourlyMinute(parsed.minute)
  }

  function switchCadence(next: CronCadence) {
    setCadence(next)
    if (next === 'daily') {
      setCron(buildDailyCron(timeOfDay))
    } else if (next === 'weekly') {
      const nextDays = weekdays.length ? weekdays : [1, 2, 3, 4, 5]
      setWeekdays(nextDays)
      setCron(buildWeeklyCron(timeOfDay, nextDays))
    } else if (next === 'monthly') {
      setCron(buildMonthlyCron(timeOfDay, dayOfMonth))
    } else if (next === 'hourly') {
      setCron(buildHourlyCron(hourlyMinute))
    }
  }

  function updateTime(nextTime: string) {
    if (!nextTime) return
    setTimeOfDay(nextTime)
    if (cadence === 'daily') setCron(buildDailyCron(nextTime))
    else if (cadence === 'weekly') setCron(buildWeeklyCron(nextTime, weekdays))
    else if (cadence === 'monthly') setCron(buildMonthlyCron(nextTime, dayOfMonth))
  }

  function toggleWeekday(dayNum: number) {
    const picked = weekdays.includes(dayNum)
    if (picked && weekdays.length === 1) return
    const nextDays = picked ? weekdays.filter((d) => d !== dayNum) : [...weekdays, dayNum].sort((a, b) => a - b)
    setWeekdays(nextDays)
    setCron(buildWeeklyCron(timeOfDay, nextDays))
  }

  function setWeekdayGroup(nextDays: number[]) {
    setWeekdays(nextDays)
    setCron(buildWeeklyCron(timeOfDay, nextDays))
  }

  function switchMode(next: TriggerType) {
    setMode(next)
    if (next === 'once' && !once) {
      setOnce(defaultOnceDateTime())
    }
  }

  async function loadWindows() {
    setWindowPickerOpen(true)
    setWindowLoading(true)
    setWindowError('')
    try {
      const wins = await api.listWindows()
      setWindowList(wins.filter((w) => w.title || w.process))
    } catch {
      setWindowList([])
      setWindowError(t('无法读取当前窗口列表，可直接手动输入。', 'Could not load open windows. You can type manually.'))
    } finally {
      setWindowLoading(false)
    }
  }

  function fillWorkflowVariables() {
    const defaults: Record<string, any> = { ...(activeWorkflow?.variables || {}) }
    for (const inp of activeWorkflow?.inputs || []) {
      if (!(inp.key in defaults)) {
        defaults[inp.key] = inp.default ?? (inp.type === 'number' ? 0 : inp.type === 'boolean' ? false : '')
      }
    }
    setVars(JSON.stringify(defaults, null, 2))
  }

  const intervalSeconds = Math.max(0, Math.floor((interval || 0) * unit))
  const eventReady =
    mode === 'file_watch'
      ? !!String(eventCfg.directory || '').trim()
      : mode === 'window_watch'
        ? !!(String(eventCfg.title_pattern || '').trim() || String(eventCfg.process_pattern || '').trim())
        : true
  const intervalReady = mode !== 'interval' || intervalSeconds >= 5
  const onceReady = mode !== 'once' || !!once.trim()
  const cronReady = mode !== 'cron' || (!!preview?.valid && preview.expr === cron)
  const ready = cronReady && eventReady && intervalReady && onceReady

  const blockerHint = useMemo(() => {
    if (!id) return t('请先创建一个流程', 'Create a workflow first')
    if (!versionReady) return t('正在加载流程版本…', 'Loading workflow versions…')
    if (mode === 'cron' && !cronReady) {
      return !preview ? t('正在校验触发时间…', 'Checking schedule…') : t('请检查 Cron 表达式格式', 'Check cron expression')
    }
    if (mode === 'interval' && !intervalReady) return t('执行间隔至少 5 秒', 'Minimum interval is 5 seconds')
    if (mode === 'once' && !onceReady) return t('请选择执行日期与时间', 'Choose a date and time')
    if (mode === 'file_watch' && !eventReady) return t('请填写要监听的文件夹绝对路径', 'Enter an absolute folder path')
    if (mode === 'window_watch' && !eventReady) return t('请至少填写窗口标题或进程名', 'Enter a window title or process')
    return ''
  }, [id, versionReady, mode, cronReady, preview, intervalReady, onceReady, eventReady])

  const liveRuleSummary = useMemo(
    () =>
      formatScheduleRule({
        trigger_type: mode,
        cron_expr: mode === 'cron' ? cron : null,
        interval_seconds: mode === 'interval' ? intervalSeconds : null,
        run_at: mode === 'once' ? once : null,
        event_config: eventCfg,
      }),
    [mode, cron, intervalSeconds, once, eventCfg],
  )

  const parsedVarsCount = useMemo(() => {
    try {
      const parsed = JSON.parse(vars || '{}')
      return parsed && typeof parsed === 'object' && !Array.isArray(parsed) ? Object.keys(parsed).length : -1
    } catch {
      return -1
    }
  }, [vars])

  const advancedBadges = useMemo(() => {
    const items: string[] = []
    if (overlap) items.push(t('防重叠', 'Skip overlaps'))
    if (retries > 0) items.push(t(`重试 ${retries} 次`, `${retries} retries`))
    if (!isEventTrigger(mode)) {
      if (catchUp) items.push(t('错过补跑', 'Catch up'))
      items.push(timezone.trim() || t('本机时间', 'Local time'))
    } else {
      const cd = Number(eventCfg.cooldown_sec || (mode === 'file_watch' ? 3 : 5))
      items.push(t(`冷却 ${cd}s`, `${cd}s cooldown`))
      if (String(eventCfg.var_name || '').trim()) items.push(String(eventCfg.var_name).trim())
    }
    if (parsedVarsCount > 0) items.push(t(`${parsedVarsCount} 个变量`, `${parsedVarsCount} vars`))
    else if (parsedVarsCount < 0) items.push(t('变量格式有误', 'Invalid JSON'))
    return items
  }, [overlap, retries, mode, catchUp, timezone, eventCfg, parsedVarsCount])

  const hasWorkflowDefaults =
    (activeWorkflow?.inputs?.length || 0) > 0 || Object.keys(activeWorkflow?.variables || {}).length > 0

  const renderTriggerCard = (key: TriggerType) => {
    const Icon = modeIcons[key]
    return (
      <button
        key={key}
        type="button"
        className="schedule-mode-card"
        data-mode={key}
        title={TRIGGER_HINTS[key]}
        aria-label={TRIGGER_MODES[key]}
        aria-pressed={key === mode}
        onClick={() => switchMode(key)}
      >
        <span className="schedule-mode-icon" aria-hidden="true">
          <Icon size={14} />
        </span>
        <span className="schedule-mode-label" aria-hidden="true">
          {TRIGGER_MODES[key]}
        </span>
      </button>
    )
  }

  return (
    <OpsDialog
      title={value ? t('编辑计划', 'Edit schedule') : t('新建计划', 'New schedule')}
      icon={CalendarClock}
      close={close}
      busy={busy}
      variant="schedule-form"
    >
      <form
        onSubmit={(e) => {
          e.preventDefault()
          if (!id || busy || !ready || !versionReady) return
          let variables
          try {
            variables = JSON.parse(vars || '{}')
            if (!variables || Array.isArray(variables) || typeof variables !== 'object') throw Error()
          } catch {
            setError(t('运行变量必须是合法的 JSON 对象，例如 {"keyword": "手机"}', 'Enter a JSON object for variables'))
            return
          }
          setError('')
          void save({
            ...(value ? {} : { workflow_id: id }),
            ...(!value || changed ? { version_id: versionId } : {}),
            name: name.trim() || activeWorkflow?.name || 'Schedule',
            enabled: value?.enabled ?? true,
            trigger_type: mode,
            variables,
            prevent_overlap: overlap,
            max_retries: Math.max(0, Math.min(5, Math.floor(retries || 0))),
            timezone: isEventTrigger(mode) ? '' : timezone.trim(),
            catch_up_missed: isEventTrigger(mode) ? false : catchUp,
            cron_expr: mode === 'cron' ? cron.trim() : null,
            interval_seconds: mode === 'interval' ? intervalSeconds : null,
            run_at: mode === 'once' ? once : null,
            event_config: isEventTrigger(mode)
              ? {
                  ...eventCfg,
                  ...(mode === 'file_watch'
                    ? {
                        pattern: String(eventCfg.pattern || '*').trim() || '*',
                        cooldown_sec: Number(eventCfg.cooldown_sec || 3),
                      }
                    : {}),
                  ...(mode === 'window_watch' ? { cooldown_sec: Number(eventCfg.cooldown_sec || 5) } : {}),
                }
              : {},
          })
        }}
      >
        <div className="ops-body stack scroll">
          {/* Step 1: What to run */}
          <section className="schedule-step-card">
            <div className="schedule-step-head">
              <span className="schedule-step-num">1</span>
              <div className="min-w-0">
                <strong>{t('选择要运行的流程', 'What to run')}</strong>
              </div>
            </div>
            <div className="two">
              <label className="field">
                {t('执行流程', 'Workflow')}
                <select
                  required
                  disabled={!!value || busy}
                  value={id || ''}
                  onChange={(e) => {
                    setWorkflow(e.target.value)
                    setChoice(undefined)
                  }}
                >
                  {!workflows.length && <option value="">{t('请先创建流程', 'Create a workflow first')}</option>}
                  {workflows.map((w) => (
                    <option key={w.id} value={w.id}>
                      {w.name}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                {t('计划名称（选填）', 'Schedule name')}
                <input
                  value={name}
                  placeholder={t('默认使用流程名称', 'Defaults to workflow name')}
                  onChange={(e) => setName(e.target.value)}
                />
              </label>
            </div>
            {id && (
              <div className="schedule-version-box">
                <label className="field">
                  {t('执行版本', 'Execution version')}
                  <select
                    aria-label={t('执行版本', 'Execution version')}
                    aria-describedby="schedule-version-help"
                    disabled={busy || !result}
                    value={versionId ?? 'pending'}
                    onChange={(e) => setChoice(e.target.value)}
                  >
                    {versionId === undefined && (
                      <option disabled value="pending">
                        {result?.failed ? t('请选择执行版本', 'Choose a version') : t('加载版本中…', 'Loading versions…')}
                      </option>
                    )}
                    {value?.version_id && !result?.versions.some((v) => v.id === value.version_id) && (
                      <option value={value.version_id}>
                        {versionLabel(value)} · {t('当前绑定', 'Current')}
                      </option>
                    )}
                    {result?.versions.map((item, index) => (
                      <option key={item.id} value={item.id}>
                        {versionLabel(item)}
                        {index === 0 && t('（最新）', ' (latest)')} · {item.created_at}
                        {item.note && ' · ' + item.note.slice(0, 72)}
                      </option>
                    ))}
                    <option value="">{followDraft}</option>
                  </select>
                </label>
                <div id="schedule-version-help" aria-live="polite">
                  {result?.failed && (
                    <div className="tools">
                      <small role="alert">
                        {t('无法加载版本，请重试或使用当前选项。', 'Could not load versions. Retry or use the available option.')}
                      </small>
                      <button type="button" className="ghost" onClick={retry} disabled={busy}>
                        {t('重试', 'Retry')}
                      </button>
                    </div>
                  )}
                  {versionReady && (
                    <small className="block break-words">
                      {changed && (
                        <b>
                          {versionLabel(value)} → {selected ? versionLabel(selected) : followDraft} ·{' '}
                        </b>
                      )}
                      {versionId
                        ? choice === undefined
                          ? t(
                              '默认固定到最新发布的版本。后续发布不会自动切换。',
                              'The latest release is selected by default. Future releases will not change this schedule.',
                            )
                          : t(
                              '保存后只运行所选版本，编辑草稿或发布新版本不会影响此计划。',
                              'This schedule will stay on the selected release across edits and new releases.',
                            )
                        : t(
                            '每次触发都会读取最新保存的草稿，后续修改会直接生效。',
                            'Each run uses the latest saved draft. Future edits will affect this schedule.',
                          )}
                    </small>
                  )}
                </div>
              </div>
            )}
          </section>

          {/* Step 2: When to run */}
          <section className="schedule-step-card">
            <div className="schedule-step-head bar">
              <div className="tools">
                <span className="schedule-step-num">2</span>
                <strong>{t('设置触发方式与时间', 'When to run')}</strong>
              </div>
              <span className="badge info schedule-live-pill" title={liveRuleSummary}>
                {liveRuleSummary}
              </span>
            </div>

            <div className="schedule-mode-groups">
              <div className="schedule-mode-group">
                <span className="schedule-group-label">{t('按时间触发', 'Time-based')}</span>
                <div className="schedule-mode-grid schedule-mode-grid-3">{TIME_TRIGGERS.map(renderTriggerCard)}</div>
              </div>
              <div className="schedule-mode-group">
                <span className="schedule-group-label">{t('按事件触发', 'Event-based')}</span>
                <div className="schedule-mode-grid schedule-mode-grid-2">{EVENT_TRIGGERS.map(renderTriggerCard)}</div>
              </div>
            </div>

            <div className="schedule-mode-body stack">
              {mode === 'cron' ? (
                <>
                  <div className="schedule-subrow">
                    <span className="schedule-inline-label">{t('常用预设', 'Presets')}</span>
                    <div className="tools schedule-presets">
                      {CRON_PRESETS.map(([expr, label]) => (
                        <button
                          type="button"
                          key={expr}
                          aria-pressed={cron.trim() === expr}
                          onClick={() => applyCronPreset(expr)}
                        >
                          {label}
                        </button>
                      ))}
                    </div>
                  </div>

                  <div className="schedule-subrow">
                    <span className="schedule-inline-label">{t('重复频率', 'Repeat')}</span>
                    <div className="segments">
                      {(
                        [
                          ['daily', t('每天', 'Daily')],
                          ['weekly', t('每周', 'Weekly')],
                          ['monthly', t('每月', 'Monthly')],
                          ['hourly', t('每小时', 'Hourly')],
                          ['custom', t('自定义 Cron', 'Custom cron')],
                        ] as Array<[CronCadence, string]>
                      ).map(([key, label]) => (
                        <button key={key} type="button" aria-pressed={cadence === key} onClick={() => switchCadence(key)}>
                          {label}
                        </button>
                      ))}
                    </div>
                  </div>

                  {cadence === 'daily' && (
                    <div className="schedule-builder-row">
                      <label className="field schedule-time-field">
                        {t('每天执行时间', 'Time of day')}
                        <input
                          aria-label={t('每天执行时间', 'Time of day')}
                          type="time"
                          value={timeOfDay}
                          onChange={(e) => updateTime(e.target.value)}
                        />
                      </label>
                    </div>
                  )}

                  {cadence === 'weekly' && (
                    <div className="schedule-weekly-builder">
                      <div className="schedule-builder-row">
                        <label className="field schedule-time-field">
                          {t('执行时间', 'Time of day')}
                          <input
                            aria-label={t('每天执行时间', 'Time of day')}
                            type="time"
                            value={timeOfDay}
                            onChange={(e) => updateTime(e.target.value)}
                          />
                        </label>
                        <div className="field grow">
                          <div className="bar">
                            <span>{t('选择星期', 'Days of week')}</span>
                            <div className="tools schedule-day-shortcuts">
                              <button
                                type="button"
                                className="ghost"
                                onClick={() => setWeekdayGroup([1, 2, 3, 4, 5])}
                              >
                                {t('工作日', 'Weekdays')}
                              </button>
                              <button
                                type="button"
                                className="ghost"
                                onClick={() => setWeekdayGroup([1, 2, 3, 4, 5, 6, 7])}
                              >
                                {t('每天', 'Every day')}
                              </button>
                            </div>
                          </div>
                          <div className="tools weekdays">
                            {WEEKDAYS.map((day, index) => {
                              const n = index + 1
                              const picked = weekdays.includes(n)
                              return (
                                <button
                                  key={n}
                                  type="button"
                                  aria-pressed={picked}
                                  aria-label={t('周', '') + day}
                                  disabled={picked && weekdays.length === 1}
                                  onClick={() => toggleWeekday(n)}
                                >
                                  {day}
                                </button>
                              )
                            })}
                          </div>
                        </div>
                      </div>
                    </div>
                  )}

                  {cadence === 'monthly' && (
                    <div className="two">
                      <label className="field">
                        {t('每月第几天', 'Day of month')}
                        <select
                          value={dayOfMonth}
                          onChange={(e) => {
                            const nextDay = Number(e.target.value)
                            setDayOfMonth(nextDay)
                            setCron(buildMonthlyCron(timeOfDay, nextDay))
                          }}
                        >
                          {Array.from({ length: 31 }, (_, i) => i + 1).map((d) => (
                            <option key={d} value={d}>
                              {t(`每月 ${d} 日`, `Day ${d}`)}
                            </option>
                          ))}
                        </select>
                      </label>
                      <label className="field">
                        {t('执行时间', 'Time of day')}
                        <input type="time" value={timeOfDay} onChange={(e) => updateTime(e.target.value)} />
                      </label>
                    </div>
                  )}

                  {cadence === 'hourly' && (
                    <div className="schedule-builder-row">
                      <label className="field schedule-time-field">
                        {t('每小时第几分钟运行', 'Minute of hour')}
                        <select
                          value={hourlyMinute}
                          onChange={(e) => {
                            const m = Number(e.target.value)
                            setHourlyMinute(m)
                            setCron(buildHourlyCron(m))
                          }}
                        >
                          {Array.from({ length: 60 }, (_, m) => m).map((m) => (
                            <option key={m} value={m}>
                              {t(`第 ${String(m).padStart(2, '0')} 分`, `:${String(m).padStart(2, '0')}`)}
                            </option>
                          ))}
                        </select>
                      </label>
                    </div>
                  )}

                  {cadence === 'custom' && (
                    <label className="field">
                      {t(
                        'Cron 表达式 · 分 时 日 月 周（支持 6 位含秒）',
                        'Cron · minute hour day month weekday (optional seconds first)',
                      )}
                      <input
                        required
                        className="font-mono"
                        value={cron}
                        placeholder="0 9 * * 1-5"
                        onChange={(e) => setCron(e.target.value)}
                      />
                      <small>
                        {t(
                          '示例：*/5 * * * *（每 5 分钟） · 0 9,18 * * 1-5（工作日 9 点与 18 点）',
                          'Examples: */5 * * * * (every 5 min) · 0 9,18 * * 1-5 (weekdays 9:00 & 18:00)',
                        )}
                      </small>
                    </label>
                  )}

                  <div className={'note ' + (preview && !cronReady ? 'bad' : 'info')}>
                    <div className="bar">
                      <strong>
                        {t('未来 5 次执行', 'Next 5 runs')}
                        {timezone.trim() && ' · ' + timezone.trim()}
                      </strong>
                      {cadence !== 'custom' && (
                        <code className="schedule-cron-pill" title={t('自动生成的 Cron 表达式', 'Generated cron expression')}>
                          {cron}
                        </code>
                      )}
                    </div>
                    <div className="time-preview">
                      {!preview
                        ? '…'
                        : cronReady
                          ? preview.next_times.map((time) => (
                              <span key={time}>
                                {time.slice(0, 10)}
                                <b>{time.slice(11)}</b>
                              </span>
                            ))
                          : t('无法生成执行时间，请检查规则', 'Unable to preview this rule')}
                    </div>
                  </div>
                </>
              ) : mode === 'interval' ? (
                <>
                  <div className="schedule-subrow">
                    <span className="schedule-inline-label">{t('常用间隔', 'Quick picks')}</span>
                    <div className="tools schedule-presets">
                      {INTERVAL_PRESETS.map((preset) => (
                        <button
                          key={preset.label}
                          type="button"
                          aria-pressed={interval === preset.value && unit === preset.unit}
                          onClick={() => {
                            setIntervalValue(preset.value)
                            setUnit(preset.unit)
                          }}
                        >
                          {preset.label}
                        </button>
                      ))}
                    </div>
                  </div>
                  <div className="two">
                    <label className="field">
                      {t('执行间隔（至少 5 秒）', 'Interval (minimum 5 seconds)')}
                      <input
                        type="number"
                        min={unit === 1 ? 5 : 1}
                        required
                        step="1"
                        value={interval || ''}
                        onChange={(e) => setIntervalValue(Number(e.target.value))}
                      />
                    </label>
                    <label className="field">
                      {t('时间单位', 'Unit')}
                      <select value={unit} onChange={(e) => setUnit(Number(e.target.value) as 1 | 60 | 3600)}>
                        <option value={1}>{t('秒', 'Seconds')}</option>
                        <option value={60}>{t('分钟', 'Minutes')}</option>
                        <option value={3600}>{t('小时', 'Hours')}</option>
                      </select>
                    </label>
                  </div>
                  <div className="note info">
                    {intervalReady
                      ? t(
                          `保存启用后，将${formatIntervalSeconds(intervalSeconds)}自动运行一次。`,
                          `Once enabled, this workflow runs ${formatIntervalSeconds(intervalSeconds).toLowerCase()}.`,
                        )
                      : t('间隔时间不能少于 5 秒。', 'Interval must be at least 5 seconds.')}
                  </div>
                </>
              ) : mode === 'once' ? (
                <>
                  <div className="schedule-subrow">
                    <span className="schedule-inline-label">{t('快捷时间', 'Quick picks')}</span>
                    <div className="tools schedule-presets">
                      <button type="button" onClick={() => setOnce(quickOnceTime('10m'))}>
                        {t('10 分钟后', 'In 10 min')}
                      </button>
                      <button type="button" onClick={() => setOnce(quickOnceTime('1h'))}>
                        {t('1 小时后', 'In 1 hour')}
                      </button>
                      <button type="button" onClick={() => setOnce(quickOnceTime('today18'))}>
                        {t('今天 18:00', 'Today 18:00')}
                      </button>
                      <button type="button" onClick={() => setOnce(quickOnceTime('tomorrow9'))}>
                        {t('明天 09:00', 'Tomorrow 09:00')}
                      </button>
                    </div>
                  </div>
                  <label className="field">
                    {t('执行日期与时间', 'Run at')}
                    <input
                      type="datetime-local"
                      required
                      step="1"
                      value={once}
                      onChange={(e) => setOnce(e.target.value)}
                    />
                  </label>
                  <div className="note info">
                    {t(
                      '将在指定时间执行一次，执行完成后不会重复。默认使用本机时间。',
                      'Runs once at the selected time and does not repeat. Defaults to host PC local time.',
                    )}
                  </div>
                </>
              ) : mode === 'file_watch' ? (
                <>
                  <label className="field">
                    {t('监听文件夹路径（绝对路径）', 'Folder absolute path')}
                    <input
                      required
                      placeholder="D:\Downloads"
                      value={eventCfg.directory ?? ''}
                      onChange={(e) => setEventCfg({ ...eventCfg, directory: e.target.value })}
                    />
                  </label>
                  <div className="schedule-subrow">
                    <span className="schedule-inline-label">{t('文件类型', 'File type')}</span>
                    <div className="tools schedule-presets">
                      {FILE_PATTERN_PRESETS.map(([pat, label]) => (
                        <button
                          key={pat}
                          type="button"
                          aria-pressed={(eventCfg.pattern ?? '*') === pat}
                          onClick={() => setEventCfg({ ...eventCfg, pattern: pat })}
                        >
                          {label}
                        </button>
                      ))}
                    </div>
                  </div>
                  <label className="field">
                    {t('文件名匹配规则（通配符）', 'Filename glob pattern')}
                    <input
                      placeholder="*.xlsx"
                      value={eventCfg.pattern ?? '*'}
                      onChange={(e) => setEventCfg({ ...eventCfg, pattern: e.target.value })}
                    />
                  </label>
                  <div className="note info">
                    {t(
                      '新文件写入完成后自动触发（自动跳过临时下载文件），并默认注入变量 trigger_file、trigger_filename、trigger_dir。',
                      'Triggers when a new file finishes writing (temp download files ignored). Injects trigger_file, trigger_filename, trigger_dir.',
                    )}
                  </div>
                </>
              ) : (
                <>
                  <div className="bar">
                    <small>
                      {t('填写窗口标题或进程名（至少填一项），当匹配的新窗口弹出时触发。', 'Enter a window title or process name (at least one).')}
                    </small>
                    <button type="button" className="ghost" disabled={busy || windowLoading} onClick={loadWindows}>
                      <RefreshCw size={13} className={windowLoading ? 'animate-spin' : ''} />
                      {t('从当前窗口选择', 'Pick open window')}
                    </button>
                  </div>
                  {windowPickerOpen && (
                    <div className="schedule-window-picker">
                      {windowLoading ? (
                        <small>{t('正在获取打开的窗口…', 'Loading open windows…')}</small>
                      ) : windowError ? (
                        <small>{windowError}</small>
                      ) : !windowList.length ? (
                        <small>{t('未获取到可选窗口，请手动填写。', 'No open windows found. Type manually.')}</small>
                      ) : (
                        <div className="schedule-window-list">
                          {windowList.slice(0, 12).map((win) => (
                            <button
                              key={win.hwnd}
                              type="button"
                              className="ghost"
                              onClick={() => {
                                setEventCfg({
                                  ...eventCfg,
                                  title_pattern: win.title || eventCfg.title_pattern || '',
                                  process_pattern: win.process || eventCfg.process_pattern || '',
                                })
                                setWindowPickerOpen(false)
                              }}
                            >
                              <strong className="truncate">{win.title || t('（无标题窗口）', '(Untitled)')}</strong>
                              <small>{win.process}</small>
                            </button>
                          ))}
                        </div>
                      )}
                    </div>
                  )}
                  <div className="two">
                    <label className="field">
                      {t('窗口标题关键字 / 正则', 'Window title pattern / regex')}
                      <input
                        placeholder={t('例如：保存|错误提示', 'e.g. Save|Error')}
                        value={eventCfg.title_pattern ?? ''}
                        onChange={(e) => setEventCfg({ ...eventCfg, title_pattern: e.target.value })}
                      />
                    </label>
                    <label className="field">
                      {t('进程名（选填）', 'Process name (optional)')}
                      <input
                        placeholder="notepad.exe"
                        value={eventCfg.process_pattern ?? ''}
                        onChange={(e) => setEventCfg({ ...eventCfg, process_pattern: e.target.value })}
                      />
                    </label>
                  </div>
                  <label className="tools schedule-check">
                    <input
                      type="checkbox"
                      checked={!!eventCfg.fire_if_present}
                      onChange={(e) => setEventCfg({ ...eventCfg, fire_if_present: e.target.checked })}
                    />
                    {t('启用时若目标窗口已打开也立即触发一次', 'Fire once on enable if window is already open')}
                  </label>
                  <div className="note info">
                    {t(
                      '触发时自动注入变量 trigger_window_title、trigger_window_process、trigger_window_hwnd。',
                      'Injects trigger_window_title, trigger_window_process, and trigger_window_hwnd automatically.',
                    )}
                  </div>
                </>
              )}
            </div>
          </section>

          {/* Step 3: Collapsible Advanced Options */}
          <details className="schedule-advanced">
            <summary>
              <span className="schedule-adv-title">
                <ChevronRight size={15} className="schedule-adv-arrow" />
                <SlidersHorizontal size={14} />
                <span>{t('高级选项', 'Advanced options')}</span>
              </span>
              <span className="schedule-adv-badges">
                {advancedBadges.map((item) => (
                  <span key={item} className="badge">
                    {item}
                  </span>
                ))}
              </span>
            </summary>

            <div className="schedule-adv-body stack">
              <div className="two">
                <label className="tools schedule-check">
                  <input type="checkbox" checked={overlap} onChange={(e) => setOverlap(e.target.checked)} />
                  {t('流程仍在运行时跳过本次执行', 'Skip if the workflow is already running')}
                </label>
                <label className="field">
                  {t('失败自动重试', 'Automatic retries on failure')}
                  <select value={retries} onChange={(e) => setRetries(Number(e.target.value))}>
                    <option value={0}>{t('不重试', 'No retry')}</option>
                    {[1, 2, 3, 4, 5].map((n) => (
                      <option key={n} value={n}>
                        {t(`最多重试 ${n} 次`, `Up to ${n} ${n === 1 ? 'retry' : 'retries'}`)}
                      </option>
                    ))}
                  </select>
                </label>
              </div>

              {!isEventTrigger(mode) && (
                <>
                  <label className="tools schedule-check">
                    <input type="checkbox" checked={catchUp} onChange={(e) => setCatchUp(e.target.checked)} />
                    {t(
                      '启动时若错过最近一次计划，自动补跑一次（最多 24 小时内）',
                      'Catch up the latest missed run once after startup (within 24 hours)',
                    )}
                  </label>
                  <div className="two">
                    <label className="field">
                      {t('执行时区', 'Timezone')}
                      <select
                        value={customTz ? '__custom__' : timezone}
                        onChange={(e) => {
                          if (e.target.value === '__custom__') {
                            setCustomTz(true)
                          } else {
                            setCustomTz(false)
                            setTimezone(e.target.value)
                          }
                        }}
                      >
                        {COMMON_TIMEZONES.map(([tzVal, tzLabel]) => (
                          <option key={tzVal || 'local'} value={tzVal}>
                            {tzLabel}
                          </option>
                        ))}
                        <option value="__custom__">{t('自定义 IANA 时区…', 'Custom IANA timezone…')}</option>
                      </select>
                    </label>
                    {customTz && (
                      <label className="field">
                        {t('自定义 IANA 时区名称', 'Custom IANA timezone')}
                        <input
                          value={timezone}
                          placeholder="Asia/Shanghai"
                          onChange={(e) => setTimezone(e.target.value)}
                        />
                      </label>
                    )}
                  </div>
                </>
              )}

              {isEventTrigger(mode) && (
                <div className="two">
                  <label className="field">
                    {mode === 'file_watch'
                      ? t('触发冷却时间（秒，1–3600）', 'Cooldown seconds (1–3600)')
                      : t('触发冷却时间（秒，2–3600）', 'Cooldown seconds (2–3600)')}
                    <input
                      type="number"
                      min={mode === 'file_watch' ? 1 : 2}
                      max={3600}
                      value={eventCfg.cooldown_sec ?? (mode === 'file_watch' ? 3 : 5)}
                      onChange={(e) =>
                        setEventCfg({
                          ...eventCfg,
                          cooldown_sec: Number(e.target.value) || (mode === 'file_watch' ? 3 : 5),
                        })
                      }
                    />
                  </label>
                  <label className="field">
                    {t('额外写入变量名（选填）', 'Custom variable name (optional)')}
                    <input
                      placeholder={mode === 'file_watch' ? 'new_file_path' : 'popup_title'}
                      value={eventCfg.var_name ?? ''}
                      onChange={(e) => setEventCfg({ ...eventCfg, var_name: e.target.value })}
                    />
                  </label>
                </div>
              )}

              <div className="field">
                <div className="bar">
                  <span>{t('运行变量（JSON，选填）', 'Run variables (JSON, optional)')}</span>
                  {hasWorkflowDefaults && (
                    <button type="button" className="ghost schedule-mini-btn" onClick={fillWorkflowVariables}>
                      {t('填入流程默认参数', 'Fill workflow defaults')}
                    </button>
                  )}
                </div>
                <textarea
                  className="wide font-mono"
                  rows={4}
                  value={vars}
                  onChange={(e) => setVars(e.target.value)}
                />
              </div>
            </div>
          </details>

          {error && (
            <p role="alert" className="note bad">
              {error}
            </p>
          )}
        </div>

        <div className="ops-bottom bar schedule-form-footer">
          <small className={'schedule-footer-hint ' + (blockerHint ? 'warn-text' : '')}>
            {blockerHint || t(`将按「${liveRuleSummary}」触发`, `Ready · ${liveRuleSummary}`)}
          </small>
          <div className="tools">
            <button type="button" disabled={busy} onClick={close}>
              {t('取消', 'Cancel')}
            </button>
            <button className="primary" disabled={!id || busy || !ready || !versionReady}>
              {t('保存计划', 'Save schedule')}
            </button>
          </div>
        </div>
      </form>
    </OpsDialog>
  )
}
