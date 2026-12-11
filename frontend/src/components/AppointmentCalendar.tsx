/**
 * Calendar views of the Appointments page: Day (one column per doctor), Week (one column per day) and
 * Month. It only shows appointments; clicking one hands it back to the page (onOpen), which opens the same
 * details and the same Confirm / Reschedule / Cancel buttons and dialogs the list uses.
 *
 * Visits have no end time (patients come any time within the doctor's hours), so each block is drawn as a
 * nominal half hour starting at the visit's rough arrival time. `start_at` is clinic-local "YYYY-MM-DDTHH:MM",
 * read as text so the browser's time zone never moves a visit.
 */
import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type ReactNode } from 'react'
import type { Appointment } from '../hooks/useAppointments'
import type { Doctor } from '../hooks/useClinic'
import { savedAndHeard } from '../hooks/useFollowUps'
import { Modal } from './ui'
import { Icon } from './Icon'
import { AppointmentStatusBadge, WEEKDAYS, hoursLabel, localISODate, mondayIndex } from './clinic'

export type CalendarMode = 'day' | 'week' | 'month'
export type AppointmentsView = 'list' | CalendarMode

const VIEWS: AppointmentsView[] = ['list', 'day', 'week', 'month']
const VIEW_KEY = 'appointments-view'
/** The calendar's last Day / Week / Month, so Calendar reopens the way it was left (Week the first time) */
const CAL_KEY = 'appointments-calendar-mode'

function readSaved<T extends string>(key: string, allowed: readonly T[], fallback: T): T {
  try {
    const v = localStorage.getItem(key) as T | null
    if (v && allowed.includes(v)) return v
  } catch {
    /* storage unavailable */
  }
  return fallback
}
function save(key: string, value: string) {
  try {
    localStorage.setItem(key, value)
  } catch {
    /* not remembered: fine */
  }
}

/**
 * The page's view, remembered in this browser: 'list', or the calendar in Day / Week / Month.
 * List until the user picks Calendar. `showCalendar` opens the calendar in its last mode.
 */
export function useAppointmentsView() {
  const [view, setView] = useState<AppointmentsView>(() => readSaved(VIEW_KEY, VIEWS, 'list'))
  const [calMode, setCalMode] = useState<CalendarMode>(() => readSaved<CalendarMode>(CAL_KEY, ['day', 'week', 'month'], 'week'))
  const setMode = (v: AppointmentsView) => {
    setView(v)
    save(VIEW_KEY, v)
    if (v !== 'list') {
      setCalMode(v)
      save(CAL_KEY, v)
    }
  }
  return { view, setMode, showList: () => setMode('list'), showCalendar: () => setMode(calMode) }
}

// ---------- dates ("YYYY-MM-DD" strings, local) ----------

const DAY_NAMES = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday']
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
const MONTHS_LONG = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December']

function parseDay(s: string) {
  const [y, m, d] = s.split('-').map(Number)
  return new Date(y || 1970, (m || 1) - 1, d || 1)
}
const addDays = (s: string, n: number) => {
  const d = parseDay(s)
  d.setDate(d.getDate() + n)
  return localISODate(d)
}
const weekStart = (s: string) => addDays(s, -mondayIndex(parseDay(s)))
const weekday = (s: string) => mondayIndex(parseDay(s))
const minutesOf = (hhmm: string) => {
  const [h, m] = hhmm.split(':').map(Number)
  return (h || 0) * 60 + (m || 0)
}
/** 600 -> "10 AM", 630 -> "10:30 AM" */
function timeLabel(min: number) {
  const h = Math.floor(min / 60)
  const m = min % 60
  const h12 = h % 12 || 12
  return `${h12}${m ? `:${String(m).padStart(2, '0')}` : ''} ${h >= 12 ? 'PM' : 'AM'}`
}
const visitDay = (a: Appointment) => (a.start_at || '').slice(0, 10)
const visitMin = (a: Appointment) => minutesOf((a.start_at || '').slice(11, 16))

/** The date the arrows move to: a day, a week or a month at a time. */
export function stepCalendar(mode: CalendarMode, cursor: string, dir: -1 | 1) {
  if (mode === 'day') return addDays(cursor, dir)
  if (mode === 'week') return addDays(cursor, 7 * dir)
  const d = parseDay(cursor)
  return localISODate(new Date(d.getFullYear(), d.getMonth() + dir, 1))
}

/** "Thursday 10 Dec 2026" / "7 – 13 Dec 2026" / "December 2026" */
export function calendarLabel(mode: CalendarMode, cursor: string) {
  const d = parseDay(cursor)
  if (mode === 'day') return `${DAY_NAMES[weekday(cursor)]} ${d.getDate()} ${MONTHS[d.getMonth()]} ${d.getFullYear()}`
  if (mode === 'month') return `${MONTHS_LONG[d.getMonth()]} ${d.getFullYear()}`
  const s = parseDay(weekStart(cursor))
  const e = parseDay(addDays(weekStart(cursor), 6))
  const sameMonth = s.getMonth() === e.getMonth()
  return `${s.getDate()}${sameMonth ? '' : ` ${MONTHS[s.getMonth()]}`} – ${e.getDate()} ${MONTHS[e.getMonth()]} ${e.getFullYear()}`
}

/** Status colours: the same tones as the status badges in the list. */
const TONE: Record<string, string> = { pending: 'warn', confirmed: 'ok', cancel_requested: 'bad', completed: 'info', cancelled: 'mute' }

const patientLabel = (a: Appointment) => savedAndHeard(a).name || 'Patient'
const doctorLabel = (a: Appointment) => (a.doctor_id ? a.doctor_name : a.doctor_requested || 'Doctor not chosen')

// ---------- the calendar ----------

/** One block's nominal length: visits have no end time. */
const BLOCK_MIN = 30
const HOUR_PX = 72
const PX = HOUR_PX / 60

interface Column {
  key: string
  date: string
  header: ReactNode
  events: Appointment[]
  /** Shaded "not working" parts, in minutes from midnight */
  off: { from: number; to: number; label?: string }[]
}

export function AppointmentCalendar({
  mode,
  cursor,
  appointments,
  doctors,
  doctorId,
  onOpen,
  onPickDay,
}: {
  mode: CalendarMode
  cursor: string
  /** Already filtered by the page (list chip, doctor, search, patient); those without a day are skipped */
  appointments: Appointment[]
  doctors: Doctor[]
  /** The page's doctor filter ("" = all doctors) */
  doctorId: string
  onOpen: (a: Appointment) => void
  /** A day header / month date was clicked: show that day */
  onPickDay: (date: string) => void
}) {
  const [more, setMore] = useState<{ title: string; items: Appointment[] } | null>(null)
  const dated = appointments.filter((a) => /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/.test(a.start_at || ''))
  const today = localISODate(new Date())
  const filteredDoctor = doctorId ? doctors.find((d) => String(d.id) === doctorId) : undefined
  const openMore = (title: string, items: Appointment[]) => setMore({ title, items: [...items].sort((a, b) => visitMin(a) - visitMin(b)) })

  let body: ReactNode
  if (mode === 'month') {
    body = <MonthGrid cursor={cursor} today={today} events={dated} onOpen={onOpen} onPickDay={onPickDay} onMore={openMore} />
  } else {
    const columns = mode === 'day' ? dayColumns(cursor, dated, doctors, doctorId) : weekColumns(cursor, dated, doctors, filteredDoctor, today, onPickDay)
    body = columns.length ? (
      <TimeGrid columns={columns} today={today} mode={mode} scrollKey={`${mode}|${cursor}`} onOpen={onOpen} onMore={openMore} />
    ) : (
      <p className="cal-empty">{doctorId ? `${filteredDoctor?.name || 'This doctor'} does not work on ${DAY_NAMES[weekday(cursor)]}s and has no appointments that day.` : 'No doctor works on this day and there are no appointments.'}</p>
    )
  }

  return (
    <>
      {body}
      {mode === 'day' && <DayFootnote cursor={cursor} events={dated} doctors={doctors} doctorId={doctorId} />}
      <Modal open={!!more} onClose={() => setMore(null)} title={more?.title || ''} subtitle={more ? `${more.items.length} appointments` : ''}>
        <div className="cal-more-list">
          {more?.items.map((a) => (
            <button
              key={a.id}
              type="button"
              className="cal-more-item"
              onClick={() => {
                setMore(null)
                onOpen(a)
              }}
            >
              <span className="cal-more-time">{timeLabel(visitMin(a))}</span>
              <span className="min-w-0 flex-1">
                <b className="block truncate">{patientLabel(a)}</b>
                <small className="block truncate text-ink-soft">{doctorLabel(a)}</small>
              </span>
              <AppointmentStatusBadge status={a.status} />
            </button>
          ))}
        </div>
      </Modal>
    </>
  )
}

/** Day view: a column for each doctor working that day (or with visits that day); visits nobody is assigned to get their own column. */
function dayColumns(date: string, events: Appointment[], doctors: Doctor[], doctorId: string): Column[] {
  const day = weekday(date)
  const todays = events.filter((a) => visitDay(a) === date)
  const known = new Set(doctors.map((d) => d.id))
  const cols: Column[] = []
  for (const d of doctors) {
    if (doctorId && String(d.id) !== doctorId) continue
    const mine = todays.filter((a) => a.doctor_id === d.id)
    const works = d.is_active && d.working_days.includes(day)
    if (!works && !mine.length) continue
    cols.push({
      key: `d${d.id}`,
      date,
      events: mine,
      off: offFor(d, date),
      header: (
        <div className="cal-hd">
          <b className="truncate" title={d.name}>
            {d.name}
          </b>
          <small className="truncate">{works ? `${d.specialty} · ${hoursLabel(d.start_time, d.end_time)}` : `${d.specialty} · not working`}</small>
          <small className="cal-hd-count">{countLabel(mine)}</small>
        </div>
      ),
    })
  }
  const unassigned = doctorId ? [] : todays.filter((a) => !a.doctor_id || !known.has(a.doctor_id))
  if (unassigned.length)
    cols.unshift({
      key: 'none',
      date,
      events: unassigned,
      off: [],
      header: (
        <div className="cal-hd">
          <b>Doctor not chosen</b>
          <small>Caller had no doctor in mind</small>
          <small className="cal-hd-count">{countLabel(unassigned)}</small>
        </div>
      ),
    })
  return cols
}

/** Week view: Monday to Saturday (and Sunday when anyone works or is booked then). */
function weekColumns(cursor: string, events: Appointment[], doctors: Doctor[], doctor: Doctor | undefined, today: string, onPickDay: (d: string) => void): Column[] {
  const start = weekStart(cursor)
  const days = Array.from({ length: 7 }, (_, i) => addDays(start, i))
  const sunday = days[6]!
  const sundayUsed = doctors.some((d) => d.is_active && d.working_days.includes(6)) || events.some((a) => visitDay(a) === sunday)
  return days
    .filter((d) => d !== sunday || sundayUsed)
    .map((date) => {
      const mine = events.filter((a) => visitDay(a) === date)
      const p = parseDay(date)
      return {
        key: date,
        date,
        events: mine,
        // One doctor chosen: shade their hours; with everyone, the hours differ per doctor so nothing is shaded
        off: doctor ? offFor(doctor, date) : [],
        header: (
          <button type="button" className={`cal-hd cal-hd-btn ${date === today ? 'today' : ''}`} onClick={() => onPickDay(date)} title="Open this day">
            <b>
              {WEEKDAYS[weekday(date)]} {p.getDate()} {MONTHS[p.getMonth()]}
            </b>
            <small>{date === today ? 'Today' : ' '}</small>
            <small className="cal-hd-count">{countLabel(mine)}</small>
          </button>
        ),
      }
    })
}

function countLabel(items: Appointment[]) {
  const n = items.filter((a) => a.status !== 'cancelled').length
  return n === 1 ? '1 appointment' : `${n} appointments`
}

/** The parts of the day a doctor does not work (the whole day on a day off). */
function offFor(d: Doctor, date: string): Column['off'] {
  if (!d.is_active || !d.working_days.includes(weekday(date))) return [{ from: 0, to: 24 * 60, label: `Not working on ${DAY_NAMES[weekday(date)]}s` }]
  return [
    { from: 0, to: minutesOf(d.start_time) },
    { from: minutesOf(d.end_time), to: 24 * 60 },
  ]
}

/** Doctors who don't work that day and have no visits are left out of the Day view; say so. */
function DayFootnote({ cursor, events, doctors, doctorId }: { cursor: string; events: Appointment[]; doctors: Doctor[]; doctorId: string }) {
  if (doctorId) return null
  const day = weekday(cursor)
  const away = doctors.filter((d) => d.is_active && !d.working_days.includes(day) && !events.some((a) => a.doctor_id === d.id && visitDay(a) === cursor))
  if (!away.length) return null
  return (
    <p className="cal-foot">
      Not working on {DAY_NAMES[day]}s: {away.map((d) => d.name).join(', ')}
    </p>
  )
}

/** Day and Week: hours down the side, one column each, visits placed at their time. */
function TimeGrid({
  columns,
  today,
  mode,
  scrollKey,
  onOpen,
  onMore,
}: {
  columns: Column[]
  today: string
  mode: 'day' | 'week'
  scrollKey: string
  onOpen: (a: Appointment) => void
  onMore: (title: string, items: Appointment[]) => void
}) {
  const scroller = useRef<HTMLDivElement>(null)
  const all = columns.flatMap((c) => c.events)
  // The hours shown: the working day (doctors' hours), widened to fit any visit outside it
  const workStarts = columns.flatMap((c) => c.off.filter((o) => o.from === 0 && o.to < 24 * 60).map((o) => o.to))
  const workEnds = columns.flatMap((c) => c.off.filter((o) => o.to === 24 * 60 && o.from > 0).map((o) => o.from))
  const first = Math.min(9 * 60, ...workStarts, ...all.map(visitMin))
  const last = Math.max(18 * 60, ...workEnds, ...all.map((a) => visitMin(a) + BLOCK_MIN))
  const h0 = Math.max(0, Math.floor(first / 60))
  const h1 = Math.min(24, Math.ceil(last / 60))
  const height = (h1 - h0) * HOUR_PX
  const y = (min: number) => (min - h0 * 60) * PX

  const [now, setNow] = useState(() => new Date())
  useEffect(() => {
    const t = window.setInterval(() => setNow(new Date()), 60000)
    return () => window.clearInterval(t)
  }, [])
  const nowMin = now.getHours() * 60 + now.getMinutes()

  // Opening a day/week: scroll to the first visit (or the current time today, or the start of the day)
  useLayoutEffect(() => {
    const el = scroller.current
    if (!el) return
    const showsToday = columns.some((c) => c.date === today)
    const target = all.length ? Math.min(...all.map(visitMin)) : showsToday ? nowMin : h0 * 60
    el.scrollTop = Math.max(0, y(target) - 40)
    el.scrollLeft = 0
  }, [scrollKey]) // eslint-disable-line react-hooks/exhaustive-deps

  const hours = Array.from({ length: h1 - h0 }, (_, i) => h0 + i)
  return (
    <div className="cal-scroll" ref={scroller}>
      <div className="cal-grid" style={{ gridTemplateColumns: `60px repeat(${columns.length}, minmax(${mode === 'day' ? 190 : 130}px, 1fr))`, '--cal-hour': `${HOUR_PX}px` } as CSSProperties}>
        <div className="cal-corner" />
        {columns.map((c) => (
          <div key={c.key} className="cal-head">
            {c.header}
          </div>
        ))}
        <div className="cal-times" style={{ height }}>
          {hours.map((h) => h > h0 && (
            <span key={h} style={{ top: y(h * 60) }}>
              {timeLabel(h * 60)}
            </span>
          ))}
        </div>
        {columns.map((c) => (
          <div key={c.key} className="cal-col" style={{ height }}>
            {c.off.map((o, i) => {
              const from = Math.max(o.from, h0 * 60)
              const to = Math.min(o.to, h1 * 60)
              if (to <= from) return null
              return (
                <div key={i} className="cal-off" style={{ top: y(from), height: y(to) - y(from) }}>
                  {o.label && <span>{o.label}</span>}
                </div>
              )
            })}
            <Blocks events={c.events} y={y} maxLanes={mode === 'day' ? 4 : 3} showDoctor={mode === 'week'} onOpen={onOpen} onMore={(items) => onMore(dayTitle(c.date), items)} />
            {c.date === today && nowMin >= h0 * 60 && nowMin <= h1 * 60 && <div className="cal-now" style={{ top: y(nowMin) }} />}
          </div>
        ))}
      </div>
    </div>
  )
}

const dayTitle = (date: string) => {
  const p = parseDay(date)
  return `${DAY_NAMES[weekday(date)]} ${p.getDate()} ${MONTHS[p.getMonth()]}`
}

/** Visits in one column. Visits at the same time sit side by side; past `maxLanes` they fold into "+N more". */
function Blocks({
  events,
  y,
  maxLanes,
  showDoctor,
  onOpen,
  onMore,
}: {
  events: Appointment[]
  y: (min: number) => number
  maxLanes: number
  showDoctor: boolean
  onOpen: (a: Appointment) => void
  onMore: (items: Appointment[]) => void
}) {
  const sorted = [...events].sort((a, b) => visitMin(a) - visitMin(b) || a.id - b.id)
  // Group visits that overlap into clusters, and give each visit a lane within its cluster
  const clusters: Appointment[][] = []
  let end = -1
  for (const a of sorted) {
    const s = visitMin(a)
    if (!clusters.length || s >= end) clusters.push([])
    clusters[clusters.length - 1]!.push(a)
    end = Math.max(end, s + BLOCK_MIN)
  }
  const out: ReactNode[] = []
  for (const cluster of clusters) {
    const laneEnds: number[] = []
    const lane = new Map<number, number>()
    for (const a of cluster) {
      let i = laneEnds.findIndex((e) => e <= visitMin(a))
      if (i < 0) {
        i = laneEnds.length
        laneEnds.push(0)
      }
      laneEnds[i] = visitMin(a) + BLOCK_MIN
      lane.set(a.id, i)
    }
    const lanes = laneEnds.length
    const fold = lanes > maxLanes
    const width = fold ? maxLanes : lanes
    const shown = fold ? cluster.filter((a) => lane.get(a.id)! < maxLanes - 1) : cluster
    const hidden = fold ? cluster.filter((a) => lane.get(a.id)! >= maxLanes - 1) : []
    for (const a of shown) {
      const l = lane.get(a.id)!
      out.push(
        <button
          key={a.id}
          type="button"
          className={`cal-ev ${TONE[a.status] || 'mute'} ${a.status === 'cancelled' ? 'is-cancelled' : ''}`}
          style={{ top: y(visitMin(a)) + 1, height: BLOCK_MIN * PX - 2, left: `calc(${(l * 100) / width}% + 2px)`, width: `calc(${100 / width}% - 4px)` }}
          title={`${timeLabel(visitMin(a))} · ${patientLabel(a)} · ${doctorLabel(a)}${a.reason ? ` · ${a.reason}` : ''}`}
          onClick={() => onOpen(a)}
        >
          <span className="cal-ev-l1">
            <span className="cal-ev-time">{timeLabel(visitMin(a))}</span>
            <b>{patientLabel(a)}</b>
          </span>
          <small>{showDoctor ? doctorLabel(a) : a.reason || doctorLabel(a)}</small>
        </button>,
      )
    }
    if (hidden.length) {
      const first = Math.min(...hidden.map(visitMin))
      out.push(
        <button
          key={`more-${cluster[0]!.id}`}
          type="button"
          className="cal-more"
          style={{ top: y(first) + 1, height: BLOCK_MIN * PX - 2, left: `calc(${((maxLanes - 1) * 100) / width}% + 2px)`, width: `calc(${100 / width}% - 4px)` }}
          onClick={() => onMore(cluster)}
          title="See every appointment at this time"
        >
          +{hidden.length} more
        </button>,
      )
    }
  }
  return <>{out}</>
}

/** Month: a square per day with its first visits; click the date to open that day. */
function MonthGrid({
  cursor,
  today,
  events,
  onOpen,
  onPickDay,
  onMore,
}: {
  cursor: string
  today: string
  events: Appointment[]
  onOpen: (a: Appointment) => void
  onPickDay: (date: string) => void
  onMore: (title: string, items: Appointment[]) => void
}) {
  const PER_DAY = 3
  const month = parseDay(cursor).getMonth()
  const first = localISODate(new Date(parseDay(cursor).getFullYear(), month, 1))
  const start = weekStart(first)
  const weeks: string[][] = []
  for (let w = 0; w < 6; w++) {
    const days = Array.from({ length: 7 }, (_, i) => addDays(start, w * 7 + i))
    if (w > 0 && parseDay(days[0]!).getMonth() !== month) break
    weeks.push(days)
  }
  const byDay = new Map<string, Appointment[]>()
  for (const a of [...events].sort((x, y) => visitMin(x) - visitMin(y))) {
    const d = visitDay(a)
    byDay.set(d, [...(byDay.get(d) || []), a])
  }
  return (
    <div className="cal-scroll">
      <div className="cal-month">
        {WEEKDAYS.map((d) => (
          <div key={d} className="cal-month-head">
            {d}
          </div>
        ))}
        {weeks.flat().map((date) => {
          const items = byDay.get(date) || []
          const p = parseDay(date)
          return (
            <div key={date} className={`cal-day ${p.getMonth() !== month ? 'other' : ''}`}>
              <button type="button" className={`cal-day-num ${date === today ? 'today' : ''}`} onClick={() => onPickDay(date)} title="Open this day">
                {p.getDate()}
              </button>
              {items.slice(0, PER_DAY).map((a) => (
                <button
                  key={a.id}
                  type="button"
                  className={`cal-chip ${TONE[a.status] || 'mute'} ${a.status === 'cancelled' ? 'is-cancelled' : ''}`}
                  title={`${timeLabel(visitMin(a))} · ${patientLabel(a)} · ${doctorLabel(a)}`}
                  onClick={() => onOpen(a)}
                >
                  <span className="cal-ev-time">{timeLabel(visitMin(a))}</span>
                  <b className="truncate">{patientLabel(a)}</b>
                </button>
              ))}
              {items.length > PER_DAY && (
                <button type="button" className="cal-day-more" onClick={() => onMore(dayTitle(date), items)}>
                  +{items.length - PER_DAY} more
                </button>
              )}
            </div>
          )
        })}
      </div>
    </div>
  )
}

/** The calendar's own bar: Today and the arrows, the period shown, and Day / Week / Month. */
export function CalendarToolbar({ mode, cursor, onCursor, onMode }: { mode: CalendarMode; cursor: string; onCursor: (d: string) => void; onMode: (m: CalendarMode) => void }) {
  const today = localISODate(new Date())
  const unit = mode === 'day' ? 'day' : mode === 'week' ? 'week' : 'month'
  const modes: { key: CalendarMode; label: string }[] = [
    { key: 'day', label: 'Day' },
    { key: 'week', label: 'Week' },
    { key: 'month', label: 'Month' },
  ]
  return (
    <div className="cal-toolbar">
      <div className="flex items-center gap-1.5">
        <button type="button" className="btn !h-[34px]" onClick={() => onCursor(today)} disabled={cursor === today}>
          Today
        </button>
        <button type="button" className="btn ic !h-[34px]" onClick={() => onCursor(stepCalendar(mode, cursor, -1))} title={`Previous ${unit}`} aria-label={`Previous ${unit}`}>
          <Icon name="chevronRight" className="h-4 w-4 rotate-180" />
        </button>
        <button type="button" className="btn ic !h-[34px]" onClick={() => onCursor(stepCalendar(mode, cursor, 1))} title={`Next ${unit}`} aria-label={`Next ${unit}`}>
          <Icon name="chevronRight" className="h-4 w-4" />
        </button>
        <b className="ml-2 whitespace-nowrap text-[16px] font-black">{calendarLabel(mode, cursor)}</b>
      </div>
      <div className="view-toggle" role="group" aria-label="Calendar period">
        {modes.map((m) => (
          <button key={m.key} type="button" aria-pressed={mode === m.key} className={mode === m.key ? 'on' : ''} onClick={() => onMode(m.key)}>
            {m.label}
          </button>
        ))}
      </div>
    </div>
  )
}

/** List | Calendar: the page's two views */
export function ViewToggle({ calendar, onList, onCalendar }: { calendar: boolean; onList: () => void; onCalendar: () => void }) {
  return (
    <div className="view-toggle" role="group" aria-label="View">
      <button type="button" aria-pressed={!calendar} className={!calendar ? 'on' : ''} onClick={onList}>
        <Icon name="menu" className="h-4 w-4" /> List
      </button>
      <button type="button" aria-pressed={calendar} className={calendar ? 'on' : ''} onClick={onCalendar}>
        <Icon name="calendar" className="h-4 w-4" /> Calendar
      </button>
    </div>
  )
}
