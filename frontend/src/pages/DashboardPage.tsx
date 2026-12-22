import { useState } from 'react'
import { Link, useNavigate } from '@tanstack/react-router'
import { useDashboard, type DashboardData } from '../hooks/useKpis'
import { INTENT_LABELS, LANGUAGE_LABELS, useCallPage, callerName } from '../hooks/useCalls'
import { useClinicInfo } from '../hooks/useClinic'
import { PageHeader, Kpi, Panel, Loader, ErrorState, EmptyState, Avatar, formatTime, friendlyTime, formatLength } from '../components/ui'
import { useAppointments } from '../hooks/useAppointments'
import { AppointmentStatusBadge, IntentBadge, BookingBadge, localISODate } from '../components/clinic'

/** Preset dashboard ranges (in days, counted back from today, clinic-local), plus a custom From–To range. */
const RANGES = [
  { days: 1, label: 'Today' },
  { days: 7, label: 'Last 7 days' },
  { days: 30, label: 'Last 30 days' },
] as const
type RangeDays = (typeof RANGES)[number]['days']
type RangeState = { kind: 'preset'; days: RangeDays } | { kind: 'custom'; from: string; to: string }
const RANGE_KEY = 'dashboard-range'
const ISO_DAY = /^\d{4}-\d{2}-\d{2}$/

const todayISO = () => localISODate(new Date())

function readRange(): RangeState {
  try {
    const raw = localStorage.getItem(RANGE_KEY) || ''
    const n = Number(raw)
    if (RANGES.some((r) => r.days === n)) return { kind: 'preset', days: n as RangeDays }
    const saved = JSON.parse(raw)
    if (saved?.kind === 'custom' && ISO_DAY.test(saved.from) && ISO_DAY.test(saved.to) && saved.from <= saved.to) {
      return { kind: 'custom', from: saved.from, to: saved.to }
    }
  } catch {
    /* storage unavailable or old value: use the default */
  }
  return { kind: 'preset', days: 7 }
}

/** "11 Dec" (with the year when it is not this year). */
function shortDate(iso: string) {
  const d = new Date(`${iso}T00:00:00`)
  return d.toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: d.getFullYear() === new Date().getFullYear() ? undefined : 'numeric' })
}

/** The period as a label: "today", "last 7 days", "11 Dec", "1 Dec – 5 Dec". */
function periodLabel(d: { days: number; date_from: string; date_to: string }) {
  if (d.date_to === todayISO()) return d.days === 1 ? 'today' : `last ${d.days} days`
  return d.days === 1 ? shortDate(d.date_from) : `${shortDate(d.date_from)} – ${shortDate(d.date_to)}`
}

/** The period inside a sentence: "today", "in the last 7 days", "on 11 Dec", "from 1 Dec to 5 Dec". */
function periodWhen(d: { days: number; date_from: string; date_to: string }) {
  if (d.date_to === todayISO()) return d.days === 1 ? 'today' : `in the last ${d.days} days`
  return d.days === 1 ? `on ${shortDate(d.date_from)}` : `from ${shortDate(d.date_from)} to ${shortDate(d.date_to)}`
}

/** Period picker: a preset, or Custom range with From and To dates (To can never be before From). */
function RangePicker({ value, onChange }: { value: RangeState; onChange: (r: RangeState) => void }) {
  const today = todayISO()
  const pick = (v: string) => {
    if (v === 'custom') {
      onChange(value.kind === 'custom' ? value : { kind: 'custom', from: today, to: today })
    } else {
      onChange({ kind: 'preset', days: Number(v) as RangeDays })
    }
  }
  const setFrom = (from: string) => {
    if (!ISO_DAY.test(from) || value.kind !== 'custom') return
    // Moving From past To drags To along, so the range is never backwards
    onChange({ kind: 'custom', from, to: value.to < from ? from : value.to })
  }
  const setTo = (to: string) => {
    if (!ISO_DAY.test(to) || value.kind !== 'custom' || to < value.from) return
    onChange({ kind: 'custom', from: value.from, to })
  }
  return (
    <div className="flex flex-wrap items-center gap-2">
      <select
        className="field !h-[42px] !w-auto font-bold"
        value={value.kind === 'preset' ? value.days : 'custom'}
        onChange={(e) => pick(e.target.value)}
        aria-label="Dashboard period"
        title="Period shown on the dashboard (Latest calls always shows the newest calls)"
      >
        {RANGES.map((r) => (
          <option key={r.days} value={r.days}>
            {r.label}
          </option>
        ))}
        <option value="custom">Custom range</option>
      </select>
      {value.kind === 'custom' && (
        <>
          <label className="flex items-center gap-1.5 text-[13px] font-semibold text-ink-soft">
            From
            <input type="date" className="field !h-[42px] !w-auto" value={value.from} onChange={(e) => setFrom(e.target.value)} aria-label="From date" />
          </label>
          <label className="flex items-center gap-1.5 text-[13px] font-semibold text-ink-soft">
            To
            <input type="date" className="field !h-[42px] !w-auto" value={value.to} min={value.from} onChange={(e) => setTo(e.target.value)} aria-label="To date" />
          </label>
        </>
      )}
    </div>
  )
}

export function DashboardPage() {
  const [range, setRangeState] = useState<RangeState>(readRange)
  const setRange = (r: RangeState) => {
    setRangeState(r)
    try {
      localStorage.setItem(RANGE_KEY, r.kind === 'preset' ? String(r.days) : JSON.stringify(r))
    } catch {
      /* not remembered: fine */
    }
  }
  const { data, isLoading, error, refetch } = useDashboard(range.kind === 'preset' ? range.days : { date_from: range.from, date_to: range.to })
  const { data: info } = useClinicInfo()

  if (isLoading) return <Loader text="Loading dashboard…" variant="dashboard" />
  if (error || !data) return <ErrorState text="Could not load the dashboard" onRetry={() => refetch()} />

  const when = periodWhen(data)
  const label = periodLabel(data)
  const endsToday = data.date_to === todayISO()
  const todayOnly = endsToday && data.days === 1
  const pendingNote =
    info?.appointment_integration === 'none' ? 'No clinic booking system connected: staff confirms every request' : 'Pending until staff confirms'

  return (
    <div>
      <PageHeader title="Dashboard" tools={<RangePicker value={range} onChange={setRange} />} />

      {/* Scorecards are read-only: they do not link anywhere */}
      <div className="grid g4 mb-3.5">
        <Kpi
          label="Inquiries"
          value={data.pending_follow_ups}
          hint={data.urgent_follow_ups ? `${data.urgent_follow_ups} urgent: call now` : `People to call back · raised ${when}`}
          icon={data.urgent_follow_ups ? 'alert' : 'phoneCall'}
          tone={data.urgent_follow_ups ? 'bad' : 'warn'}
          valueTone={data.urgent_follow_ups ? 'bad' : undefined}
        />
        <Kpi label="Pending appointments" value={data.pending_appointments} hint={`Requested ${when} · ${pendingNote}`} icon="calendar" tone="violet" />
        <Kpi label="Confirmed appointments" value={data.confirmed_upcoming} hint={`Requested ${when} and confirmed by staff`} icon="checkCircle" tone="ok" />
        <Kpi
          label="Inbound Calls"
          value={data.calls_period}
          hint={
            data.live_calls
              ? `${data.live_calls} in progress now`
              : todayOnly
                ? 'Today'
                : endsToday
                  ? `In the last ${data.days} days · ${data.calls_today} today`
                  : when.charAt(0).toUpperCase() + when.slice(1)
          }
          icon="phoneIncoming"
          tone="a"
        />
      </div>

      {/* Row 2: schedule for the period | calls per day (per hour for a single day) */}
      <div className="grid g2 mb-3.5">
        <Schedule from={data.date_from} to={data.date_to} />
        <Panel
          title={data.days === 1 ? `Calls per hour · ${label}` : `Calls per day · ${label}`}
          subtitle={`${data.calls_period} calls · ${data.appointment_requests_period} appointment requests (${data.request_rate}% of calls) · ${data.online_bookings_period} online bookings`}
        >
          <CallsChart data={data} />
        </Panel>
      </div>

      {/* Row 3: why people called | the latest ten calls */}
      <div className="grid g2">
        <Panel title="Patient Inquiries" subtitle={`Why people called · ${label}`}>
          <ShareBars counts={data.intents} labels={INTENT_LABELS} empty="No calls yet" days={endsToday ? data.days : 0} />
          <div className="mx-4 mb-4 border-t border-line-soft pt-3">
            <div className="lbl mb-2">Languages</div>
            {Object.keys(data.languages).length === 0 ? (
              <span className="text-[13px] text-ink-muted">No calls yet</span>
            ) : (
              <div className="flex flex-wrap gap-2">
                {Object.entries(data.languages)
                  .sort((a, b) => b[1] - a[1])
                  .map(([code, n]) => {
                    const total = Object.values(data.languages).reduce((x, y) => x + y, 0)
                    return (
                      <span key={code} className="chip">
                        {LANGUAGE_LABELS[code] || code} <b>{n}</b>
                        <span className="text-ink-muted">· {Math.round((n / total) * 100)}%</span>
                      </span>
                    )
                  })}
              </div>
            )}
          </div>
        </Panel>
        <RecentCalls />
      </div>
    </div>
  )
}

/** Appointments in the period by time (pending requests with a slot, confirmed and completed); scrolls when long. */
function Schedule({ from, to }: { from: string; to: string }) {
  const dayAfter = new Date(`${to}T00:00:00`)
  dayAfter.setDate(dayAfter.getDate() + 1)
  const days = Math.round((dayAfter.getTime() - new Date(`${from}T00:00:00`).getTime()) / 86400000)
  const period = { days, date_from: from, date_to: to }
  const { data, isLoading } = useAppointments({ date_from: from, date_to: localISODate(dayAfter) })
  const items = (data || [])
    .filter((a) => a.start_at && a.status !== 'cancelled')
    .sort((x, y) => (x.start_at! < y.start_at! ? -1 : 1))
  const doctors = new Set(items.map((a) => a.doctor_id)).size
  const dot: Record<string, string> = { completed: 'var(--ok)', confirmed: 'var(--accent)', pending: 'var(--warn)' }
  const multiDay = days > 1
  const todayOnly = !multiDay && to === todayISO()
  const dayLabel = (iso: string) => new Date(iso).toLocaleDateString('en-GB', { day: 'numeric', month: 'short' })

  return (
    <Panel
      className="flex min-w-0 flex-col"
      title={todayOnly ? "Today's schedule" : `Schedule · ${periodLabel(period)}`}
      subtitle={
        items.length ? (
          <Link to="/appointments" search={{ from: 'dashboard' }} className={LINK} title="Open Appointments">
            {items.length} Appointment{items.length === 1 ? '' : 's'} Scheduled with {doctors} Doctor{doctors === 1 ? '' : 's'}
          </Link>
        ) : (
          `No appointments ${periodWhen(period)}`
        )
      }
      right={
        <Link to="/appointments" search={{ from: 'dashboard' }} className={`btn sm ${LINK}`}>
          All
        </Link>
      }
    >
      {isLoading ? null : items.length === 0 ? (
        <EmptyState icon="calendar" text={todayOnly ? 'Nothing booked for today yet.' : `Nothing booked ${periodWhen(period)}.`} />
      ) : (
        <div className="max-h-[300px] overflow-y-auto px-4 pb-4">
          {items.map((a) => (
            <Link
              key={a.id}
              to="/appointments"
              search={{ open: a.id, from: 'dashboard' }}
              className="group -mx-2 flex gap-3 rounded-md px-2 pt-1 hover:bg-line-soft"
              title="Open this appointment"
            >
              <span className="w-[72px] shrink-0 pt-0.5 text-right text-[13px] font-bold tabular-nums">
                {multiDay && <span className="block text-[11.5px] font-semibold text-ink-muted">{dayLabel(a.start_at!)}</span>}
                {formatTime(a.start_at)}
              </span>
              <div className="relative flex w-3 shrink-0 justify-center">
                <span className="absolute inset-y-0 w-px bg-line" />
                <span className="relative mt-1.5 h-2.5 w-2.5 rounded-full" style={{ background: dot[a.status] || 'var(--mute)' }} />
              </div>
              <div className="min-w-0 flex-1 pb-4">
                <b className="block truncate text-[14px] text-[var(--accent)] group-hover:underline">{a.patient_saved_name || a.patient_name}</b>
                <small className="block truncate text-[12.5px] text-ink-muted" title={[a.doctor_name, a.reason].filter(Boolean).join(' · ')}>
                  {[a.doctor_name, a.reason].filter(Boolean).join(' · ')}
                </small>
                <span className="mt-1 inline-block">
                  <AppointmentStatusBadge status={a.status} />
                </span>
              </div>
            </Link>
          ))}
        </div>
      )}
    </Panel>
  )
}

/** Link styling for dashboard hyperlinks: accent colour, underline on hover. */
const LINK = 'font-semibold text-[var(--accent)] hover:underline'

/** The last ten finished calls (not tied to the dashboard period); click one to open it, or All for Call Records. */
function RecentCalls() {
  const navigate = useNavigate()
  const { data, isLoading } = useCallPage({ page: 1, page_size: 10, finished_only: true })
  const calls = data?.items || []
  return (
    <Panel
      className="flex min-w-0 flex-col"
      title="Latest calls"
      subtitle={
        <Link to="/calls" className={LINK} title="Open Call Records">
          The 10 most recent calls to the clinic
        </Link>
      }
      right={
        <Link to="/calls" className={`btn sm ${LINK}`}>
          All
        </Link>
      }
    >
      {isLoading ? null : calls.length === 0 ? (
        <EmptyState icon="phone" text="No calls yet." />
      ) : (
        // Out of flow so this panel takes the height of Patient Inquiries next to it; the list scrolls inside
        <div className="relative min-h-[320px] flex-1">
        <div className="absolute inset-0 overflow-y-auto px-2 pb-3">
          {calls.map((c) => {
            const name = callerName(c) || 'Unknown caller'
            return (
              <button
                key={c.id}
                type="button"
                className="recent-call group"
                onClick={() => navigate({ to: '/calls/$id', params: { id: String(c.id) }, search: { from: 'dashboard' } })}
                title="Open this call: transcript and recording"
              >
                <Avatar name={name} size={32} />
                <span className="min-w-0 flex-1">
                  <b className="block truncate text-[13.5px] text-[var(--accent)] group-hover:underline">{name}</b>
                  <small className="block truncate text-[12px] text-ink-muted">
                    <span className="group-hover:text-[var(--ink-2)] group-hover:underline">{c.call_ref}</span> · {friendlyTime(c.started_at || c.created_at, true)} · {formatLength(c.duration_seconds)}
                    {c.language ? ` · ${LANGUAGE_LABELS[c.language] || c.language}` : ''}
                  </small>
                </span>
                <span className="flex shrink-0 flex-col items-end gap-1">
                  <IntentBadge intent={c.intent} />
                  {c.booking_status && c.booking_status !== 'not_applicable' && <BookingBadge status={c.booking_status} />}
                </span>
              </button>
            )
          })}
        </div>
        </div>
      )}
    </Panel>
  )
}

/** One series (calls per day, or per hour for today) on one axis; the tooltip adds appointment requests. */
function CallsChart({ data }: { data: DashboardData }) {
  const [hover, setHover] = useState<number | null>(null)
  const hourLabel = (h: number) => `${h % 12 || 12} ${h < 12 ? 'AM' : 'PM'}`
  const dayLabel = (iso: string) => new Date(`${iso}T00:00:00`).toLocaleDateString('en-GB', { day: 'numeric', month: 'short' })
  const weekday = (iso: string) => new Date(`${iso}T00:00:00`).toLocaleDateString('en-GB', { weekday: 'short' })
  const dayName = data.date_to === todayISO() ? 'Today' : `${weekday(data.date_to)} ${dayLabel(data.date_to)}`
  // Bars: one per hour of a single day, or one per day of the period
  const bars =
    data.days === 1 && data.hourly
      ? data.hourly.map((h) => ({ key: String(h.hour), label: hourLabel(h.hour), long: `${dayName} ${hourLabel(h.hour)}`, calls: h.calls, requests: h.requests }))
      : data.trend.map((d) => ({ key: d.date, label: dayLabel(d.date), long: `${weekday(d.date)} ${dayLabel(d.date)}`, calls: d.calls, requests: d.requests }))
  const max = Math.max(1, ...bars.map((d) => d.calls))
  const ticks = max <= 4 ? Array.from({ length: max + 1 }, (_, i) => i) : [0, Math.round(max / 2), max]
  const active = hover !== null ? bars[hover] : null
  const unit = data.days === 1 ? 'an hour' : 'a day'

  if (data.calls_period === 0) return <EmptyState icon="phone" text="No calls in this period yet. Try a test call from Call the Agent." />

  return (
    <div className="px-4 pb-4">
      <div className="mb-2 h-5 text-[12.5px] text-ink-soft" aria-live="polite">
        {active ? (
          <>
            <b className="text-ink">{active.long}</b> · {active.calls} call{active.calls === 1 ? '' : 's'} · {active.requests} appointment request
            {active.requests === 1 ? '' : 's'}
          </>
        ) : (
          `Hover ${unit} for details`
        )}
      </div>
      <div className="relative flex h-[180px] gap-2">
        <div className="flex w-6 flex-col-reverse justify-between text-right text-[11px] text-ink-muted">
          {ticks.map((t) => (
            <span key={t} className="leading-none">
              {t}
            </span>
          ))}
        </div>
        <div className="relative flex flex-1 items-end gap-[2px] border-b border-line" role="img" aria-label={data.days === 1 ? `Calls per hour · ${dayName}` : `Calls per day · ${periodLabel(data)}`}>
          {ticks.slice(1).map((t) => (
            <div key={t} className="pointer-events-none absolute inset-x-0 border-t border-dashed border-line-soft" style={{ bottom: `${(t / max) * 100}%` }} />
          ))}
          {bars.map((d, i) => (
            <button
              key={d.key}
              type="button"
              className="relative flex h-full flex-1 items-end justify-center focus:outline-none"
              onMouseEnter={() => setHover(i)}
              onMouseLeave={() => setHover(null)}
              onFocus={() => setHover(i)}
              onBlur={() => setHover(null)}
              aria-label={`${d.long}: ${d.calls} calls, ${d.requests} appointment requests`}
            >
              <span
                className="block w-full max-w-[26px] rounded-t-[4px] transition-opacity"
                style={{
                  height: d.calls ? `${(d.calls / max) * 100}%` : 0,
                  minHeight: d.calls ? 3 : 0,
                  background: 'var(--accent)',
                  opacity: hover === null || hover === i ? 1 : 0.45,
                }}
              />
            </button>
          ))}
        </div>
      </div>
      <div className="ml-8 mt-1.5 flex gap-[2px] text-[10.5px] text-ink-muted">
        {bars.map((d, i) => (
          <span key={d.key} className="flex-1 whitespace-nowrap text-center">
            {i === 0 || i === bars.length - 1 || i === Math.floor(bars.length / 2) ? d.label : ''}
          </span>
        ))}
      </div>
    </div>
  )
}

/** Share of calls per category, largest first with "Other" always last; each row opens Call Records filtered to it. */
/** Patient Inquiries in priority order: what staff must act on soonest comes first. */
const INTENT_ORDER = [
  'emergency',
  'appointment_booking',
  'human_assistance',
  'appointment_change',
  'missed_call_callback',
  'doctor_enquiry',
  'clinic_info',
]

function ShareBars({ counts, labels, empty, days }: { counts: Record<string, number>; labels: Record<string, string>; empty: string; days: number }) {
  // Fixed priority order (most urgent first); "Other" always last; any unknown reason just before Other
  const rank = (key: string) => (key === 'other' ? 999 : INTENT_ORDER.indexOf(key) === -1 ? 998 : INTENT_ORDER.indexOf(key))
  const rows = Object.entries(counts).sort((a, b) => rank(a[0]) - rank(b[0]) || b[1] - a[1])
  const total = rows.reduce((sum, [, n]) => sum + n, 0)
  // days = 0: a custom range not ending today, which Call Records cannot filter by, so it opens all calls
  const range = days === 1 ? 'today' : days >= 2 && days <= 7 ? '7d' : days >= 2 && days <= 30 ? '30d' : 'all'
  if (!total) return <div className="px-4 pb-5 text-[13px] text-ink-muted">{empty}</div>
  return (
    <div className="space-y-1 px-2 pb-4">
      {rows.map(([key, n]) => (
        <Link
          key={key}
          to="/calls"
          search={{ intent: key, range }}
          className="group block rounded-md px-2 py-1.5 hover:bg-line-soft focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
          title={`${labels[key] || key}: ${n} of ${total} calls · view these calls`}
        >
          <div className="mb-1 flex justify-between gap-2 text-[13px]">
            <span className="truncate text-ink-soft group-hover:text-[var(--accent)] group-hover:underline">{labels[key] || key.replace(/_/g, ' ')}</span>
            <b>
              {n} <span className="font-normal text-ink-muted">· {Math.round((n / total) * 100)}%</span>
            </b>
          </div>
          <span className="bar">
            <i style={{ width: `${(n / total) * 100}%` }} />
          </span>
        </Link>
      ))}
    </div>
  )
}
