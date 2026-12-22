import { Fragment, useEffect, useState, type ReactNode } from 'react'
import { Link, useNavigate, useSearch } from '@tanstack/react-router'
import { useAppointments, useUpdateAppointment, useCreateAppointment, type Appointment } from '../hooks/useAppointments'
import { useDoctors, type Doctor } from '../hooks/useClinic'
import {
  PageHeader,
  Modal,
  EmptyState,
  ErrorState,
  TableSkeleton,
  Pagination,
  Spinner,
  paginate,
  friendlyTime,
  sentenceCase,
  plainTime,
  usePageSize,
  Drawer,
} from '../components/ui'
import { AppointmentStatusBadge, PatientFilterChip, appointmentList, WEEKDAYS, hoursLabel, localISODate, mondayIndex } from '../components/clinic'
import { toast, errorText } from '../components/toast'
import { Icon } from '../components/Icon'
import { savedAndHeard } from '../hooks/useFollowUps'
import { matchAppointment } from '../lib/search'
import { MOBILE_HINT, toIndianMobile } from '../lib/phone'
import { backTarget, useListState, useOnChange, useScrollMemory, type From } from '../lib/backNav'
import { LANGUAGE_LABELS } from '../hooks/useCalls'
import { AppointmentCalendar, CalendarToolbar, ViewToggle, useAppointmentsView } from '../components/AppointmentCalendar'

type Tab = 'all' | 'pending' | 'cancel' | 'upcoming' | 'past' | 'cancelled'

/** "Mon – Sat" for a run of days, otherwise "Mon, Wed, Fri". */
function daysLabel(days: number[]) {
  const s = [...days].sort((a, b) => a - b)
  if (!s.length) return 'no fixed days'
  const run = s.every((d, i) => i === 0 || d === s[i - 1]! + 1)
  return run && s.length >= 3 ? `${WEEKDAYS[s[0]!]} – ${WEEKDAYS[s[s.length - 1]!]}` : s.map((d) => WEEKDAYS[d]).join(', ')
}

/** "Mon – Sat, 10 AM – 2 PM" */
function availabilityLabel(d: Doctor) {
  return `${daysLabel(d.working_days)}, ${hoursLabel(d.start_time, d.end_time)}`
}

/** Why the doctor can't be visited then (null = fine). value: "YYYY-MM-DDTHH:MM". */
function visitProblem(d: Doctor, value: string): string | null {
  if (!value) return null
  const when = new Date(value)
  if (Number.isNaN(when.getTime())) return 'Choose a day and time'
  if (!d.working_days.includes(mondayIndex(when))) return `${d.name} does not work on ${WEEKDAYS[mondayIndex(when)]}. Available ${availabilityLabel(d)}.`
  const hhmm = value.slice(11, 16)
  if (hhmm < d.start_time || hhmm >= d.end_time) return `That time is outside ${d.name}'s working hours (${hoursLabel(d.start_time, d.end_time)}).`
  if (value.slice(0, 10) < localISODate(new Date())) return 'That day has already passed.'
  return null
}

/** The visit as staff read it: "Fri 21 Nov, around 2 PM". */
function visitLabel(start: string) {
  const d = new Date(start)
  const day = d.toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric', month: 'short' })
  const time = d.toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' }).replace(':00', '')
  return `${day}, ${time}`
}

const tabOf = (a: Appointment, today: string): Exclude<Tab, 'all'> => appointmentList(a, today)

const CHIPS: { key: Tab; title: string; sub: string; tone: string }[] = [
  { key: 'pending', title: 'Pending', sub: 'Booked by the AI agent', tone: 't-warn' },
  { key: 'all', title: 'All', sub: 'Every appointment', tone: 't-acc' },
  { key: 'upcoming', title: 'Confirmed', sub: 'Confirmed visits', tone: 't-ok' },
  { key: 'past', title: 'Past', sub: 'Completed and Missed visits', tone: 't-info' },
  { key: 'cancelled', title: 'Cancelled', sub: 'No longer coming', tone: 't-mute' },
]

/** Quick picks for the cancel box; staff can also type their own. */
const CANCEL_REASONS = ['Patient requested on call', 'Patient not reachable', 'Doctor unavailable', 'Duplicate booking', 'Booked by mistake']

const EMPTY_TEXT: Record<Tab, string> = {
  all: 'No appointments yet.',
  pending: 'No pending appointments. New requests from calls appear here.',
  cancel: 'No cancel requests. When a patient asks to cancel by phone, it appears here.',
  upcoming: 'No upcoming confirmed visits.',
  past: 'No past appointments yet.',
  cancelled: 'No cancelled appointments.',
}

export function AppointmentsPage() {
  const search = useSearch({ strict: false }) as {
    doctor?: number
    patient?: number
    open?: number
    call?: number
    q?: string
    tab?: Tab
    from?: From
  }
  const navigate = useNavigate()
  // Tab, doctor, search, page and the open notes: kept while a call is open, so coming back shows the list as it was
  const { state: view, set, restored } = useListState('/appointments', {
    tab: (search.tab || (search.q ? 'all' : 'pending')) as Tab,
    doctorId: search.doctor ? String(search.doctor) : '',
    // One patient only (from a patient's page); Clear or a refresh shows everyone again
    patientId: (search.patient || null) as number | null,
    // How the request came in: '' = all, agent (phone call), staff, web_chat (login-page chat)
    source: '',
    q: search.q || '',
    page: 1,
    expanded: null as number | null,
    // The day the calendar views are showing (Day / Week / Month around it)
    calDate: localISODate(new Date()),
    // Opened from another page (Search, Call Records, Follow-ups, Doctors, a patient): a button back there.
    // Kept with the list (the URL is cleaned), so it is still there after looking at a call and coming back.
    from: search.from as From | undefined,
  })
  const { tab, doctorId, patientId, source, q, page, expanded, calDate, from: cameFrom } = view
  // List, Day, Week or Month: remembered in this browser (List until another is picked)
  const { view: mode, setMode, showList, showCalendar } = useAppointmentsView()
  const calendar = mode !== 'list'
  // The appointment opened from the calendar (its details and buttons, in a side panel)
  const [openId, setOpenId] = useState<number | null>(null)
  useEffect(() => {
    if (search.from) set('from', search.from)
  }, [search.from]) // eslint-disable-line react-hooks/exhaustive-deps
  // A search link (Search page): show those matches, in the chosen list
  useEffect(() => {
    if (!search.q) return
    set('q', search.q)
    set('tab', search.tab || 'all')
    set('doctorId', '')
    set('patientId', null)
  }, [search.q, search.tab]) // eslint-disable-line react-hooks/exhaustive-deps
  const setPatientId = (v: number | null) => set('patientId', v)
  const setTab = (v: Tab) => set('tab', v)
  const setDoctorId = (v: string) => set('doctorId', v)
  const setQ = (v: string) => set('q', v)
  const setSource = (v: string) => set('source', v)
  const setPage = (v: number) => set('page', v)
  const [PAGE_SIZE, setPageSize] = usePageSize('appointments')
  const setExpanded = (v: number | null) => set('expanded', v)
  // A doctor link wins over a remembered doctor
  useEffect(() => {
    if (search.doctor) setDoctorId(String(search.doctor))
  }, [search.doctor]) // eslint-disable-line react-hooks/exhaustive-deps
  // A patient link (patient page) shows that patient's pending appointments
  useEffect(() => {
    if (!search.patient) return
    setPatientId(search.patient)
    setDoctorId('')
    setQ('')
    setTab('pending')
  }, [search.patient]) // eslint-disable-line react-hooks/exhaustive-deps
  // A doctor link (Doctors page) filters once; the URL is cleaned so a refresh shows every doctor again
  useEffect(() => {
    if ((search.doctor || search.patient || search.q || search.from) && !search.open && !search.call) navigate({ to: '/appointments', search: {}, replace: true })
  }, [search.doctor, search.patient, search.q]) // eslint-disable-line react-hooks/exhaustive-deps
  const [confirming, setConfirming] = useState<Appointment | null>(null)
  const [rescheduling, setRescheduling] = useState<Appointment | null>(null)
  const [cancelling, setCancelling] = useState<Appointment | null>(null)
  const [cancelReason, setCancelReason] = useState('')
  // A fresh reason each time the cancel box opens; a patient's own request on a call is pre-filled
  useEffect(() => {
    setCancelReason(cancelling?.status === 'cancel_requested' ? 'Patient requested on call' : '')
  }, [cancelling])
  const [creating, setCreating] = useState(false)
  // The online chat popup (an appointment booked through the login-page chat)
  const [chatFor, setChatFor] = useState<Appointment | null>(null)
  // A row opened from a link (Call Records, notifications): briefly highlighted
  const [flash, setFlash] = useState<number | null>(null)
  // An appointment opened from a link: once its list is on screen, go to the page it is on and scroll to it
  const [jumpTo, setJumpTo] = useState<number | null>(null)

  const { data: all, isLoading, error, refetch } = useAppointments()
  const { data: doctors } = useDoctors()
  const update = useUpdateAppointment()

  // Back to page 1 when the list changes (not when it is first shown, so a restored page stays)
  useOnChange(`${tab}|${doctorId}|${patientId}|${source}|${q}`, () => setPage(1))
  const patientName = patientId ? (all || []).filter((a) => a.patient_id === patientId).map((a) => a.patient_saved_name || a.patient_name)[0] || 'this patient' : ''
  useScrollMemory('/appointments', restored && !search.open && !search.call, !!all)

  const today = localISODate(new Date())
  const list = (all || []).filter((a) => {
    if (patientId && a.patient_id !== patientId) return false
    if (doctorId && String(a.doctor_id) !== doctorId) return false
    if (source && a.source !== source) return false
    return matchAppointment(a, q)
  })
  const counts: Record<Tab, number> = { all: list.length, pending: 0, cancel: 0, upcoming: 0, past: 0, cancelled: 0 }
  for (const a of list) counts[tabOf(a, today)]++
  const shown = (tab === 'all' ? list : list.filter((a) => tabOf(a, today) === tab)).sort((a, b) => {
    // Pending: soonest visit first (no visit time yet: last, oldest request first)
    // Confirmed: soonest first; Past: most recent first
    // Cancel requests: oldest request first (the patient is waiting for staff)
    // Cancelled: most recently cancelled first
    // All: upcoming visits (soonest first), then past visits (most recent first), then no visit time
    const cmp = (x: string, y: string) => (x < y ? -1 : x > y ? 1 : 0)
    let order = 0
    if (tab === 'pending') {
      order = a.start_at && b.start_at ? cmp(a.start_at, b.start_at) : a.start_at ? -1 : b.start_at ? 1 : cmp(a.created_at, b.created_at)
    } else if (tab === 'upcoming') order = cmp(a.start_at || '', b.start_at || '')
    else if (tab === 'past') order = cmp(b.start_at || '', a.start_at || '')
    else if (tab === 'cancel') order = cmp(a.created_at, b.created_at)
    else if (tab === 'cancelled') order = cmp(b.last_action_at || b.created_at, a.last_action_at || a.created_at)
    else {
      // All
      const group = (x: Appointment) => (!x.start_at ? 2 : x.start_at.slice(0, 10) >= today ? 0 : 1)
      const ga = group(a)
      const gb = group(b)
      if (ga !== gb) return ga - gb
      order = ga === 1 ? cmp(b.start_at!, a.start_at!) : ga === 0 ? cmp(a.start_at!, b.start_at!) : cmp(b.created_at, a.created_at)
    }
    return order || b.id - a.id
  })
  const doctorById = new Map((doctors || []).map((d) => [d.id, d]))
  const keepStatus = (a: Appointment) => (a.confirmed_at ? 'confirmed' : 'pending')
  const paged = paginate(shown, page, setPage, PAGE_SIZE)

  // Opened from a link: ?open=<appointment id> or ?call=<call id>. Show it in its own list, open its notes, scroll to it.
  const target = search.open || search.call
  useEffect(() => {
    if (!target || !all) return
    const a = search.open ? all.find((x) => x.id === search.open) : all.find((x) => x.call_log_id === search.call)
    navigate({ to: '/appointments', search: {}, replace: true })
    if (!a) {
      toast.info('No appointment found for that call', 'It may have been removed.')
      return
    }
    // Calendar views: show the day it is on and open its details there
    if (calendar) {
      if (a.start_at) set('calDate', a.start_at.slice(0, 10))
      setOpenId(a.id)
      return
    }
    // Cancel requests have no chip here (staff handle them from Follow-ups), so they open under All
    const own_tab = tabOf(a, localISODate(new Date()))
    setTab(own_tab === 'cancel' ? 'all' : own_tab)
    setDoctorId('')
    setPatientId(null)
    setQ('')
    setExpanded(a.id)
    setFlash(a.id)
    setJumpTo(a.id)
    window.setTimeout(() => setFlash(null), 2400)
  }, [target, all]) // eslint-disable-line react-hooks/exhaustive-deps

  // Runs after the list has switched to the appointment's tab (and after "back to page 1" above), so the page set
  // here wins. The position comes from the sorted list on screen, so the right page is opened whatever the page size.
  useEffect(() => {
    if (jumpTo === null || !all) return
    const i = shown.findIndex((x) => x.id === jumpTo)
    setJumpTo(null)
    if (i === -1) return
    setPage(Math.floor(i / PAGE_SIZE) + 1)
    const id = jumpTo
    window.setTimeout(() => document.getElementById(`appt-${id}`)?.scrollIntoView({ behavior: 'smooth', block: 'center' }), 150)
  }, [jumpTo, all, tab, doctorId, patientId, q, PAGE_SIZE]) // eslint-disable-line react-hooks/exhaustive-deps

  const done = (msg: string, who: string) => ({
    onSuccess: () => toast.success(msg, who),
    onError: (err: unknown) => toast.error('Could not update the appointment', errorText(err, 'Please try again.')),
  })
  // The same buttons in the list rows and in the calendar's details panel
  const actionsFor = (a: Appointment) => {
    const label = savedAndHeard(a).name || 'Patient'
    return (
      <RowActions
        a={a}
        onConfirm={setConfirming}
        onReschedule={setRescheduling}
        onCancel={setCancelling}
        onVisited={() => update.mutate({ id: a.id, status: 'completed' }, done('Marked as visited', label))}
        onKeep={() => update.mutate({ id: a.id, status: keepStatus(a) }, done('Appointment kept', label))}
        busy={update.isPending}
      />
    )
  }
  const opened = openId ? (all || []).find((a) => a.id === openId) : undefined
  const undated = shown.filter((a) => !a.start_at).length

  return (
    <div>
      <PageHeader
        title="Appointments"
        back={cameFrom ? backTarget(cameFrom, { to: '/appointments', label: 'Appointments' }) : undefined}
        // With a back button there is no room for the instruction line on one row, so it is left out then
        subtitle={cameFrom ? undefined : 'Call the patient, agree the day and time, then press Confirm. Click a row to read the notes from the call.'}
        actions={
          <div className="flex flex-wrap items-center justify-end gap-2">
            <select
              className={`field doctor-pick !h-[38px] !w-auto max-w-[220px] ${doctorId ? 'on' : ''}`}
              title={doctorId ? 'Showing only this doctor. Choose All doctors to see everyone.' : 'Show one doctor only'}
              value={doctorId} onChange={(e) => setDoctorId(e.target.value)} aria-label="Doctor">
              <option value="">All doctors</option>
              {doctors?.map((d) => (
                <option key={d.id} value={d.id}>
                  {d.name}
                </option>
              ))}
            </select>
            <select
              className={`field doctor-pick !h-[38px] !w-auto max-w-[180px] ${source ? 'on' : ''}`}
              title="Show only requests that came in this way"
              value={source || ''} onChange={(e) => setSource(e.target.value)} aria-label="Source">
              <option value="">All sources</option>
              <option value="agent">Phone call</option>
              <option value="web_chat">Online (login page)</option>
              <option value="staff">Staff</option>
            </select>
            <input className="field !h-[38px] !w-52" placeholder="Name, phone or SS-1125" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search appointments" />
            <button className="btn p" onClick={() => setCreating(true)}>
              <Icon name="plus" className="h-4 w-4" /> New appointment
            </button>
          </div>
        }
      />

      {patientId && (
        <div className="mb-2.5">
          <PatientFilterChip name={patientName} onClear={() => setPatientId(null)} />
        </div>
      )}

      {/* One row: every list as a coloured chip (its count; click to show that list) */}
      <div className="mb-3.5">
        <div className="glance glance-fill" role="tablist" aria-label="Appointment lists">
          {CHIPS.map((c) => (
            <button key={c.key} type="button" role="tab" aria-selected={tab === c.key} className={`chip-stat ${tab === c.key ? 'on' : ''}`} onClick={() => setTab(c.key)}>
              <span className={`num ${c.tone}`}>{counts[c.key]}</span>
              <span>
                <b>{c.title}</b>
                <small>{c.sub}</small>
              </span>
            </button>
          ))}
        </div>
      </div>

      {/* List or calendar; the calendar shows the same appointments as the chosen chip, doctor and search */}
      <div className="mb-3 flex flex-wrap items-center gap-x-4 gap-y-2">
        <ViewToggle calendar={calendar} onList={showList} onCalendar={showCalendar} />
        {calendar && undated > 0 && (
          <small className="ml-auto text-ink-soft">
            {undated === 1 ? '1 appointment has' : `${undated} appointments have`} no day yet, so {undated === 1 ? 'it is' : 'they are'} only in the{' '}
            <button type="button" className="font-bold text-brand hover:underline" onClick={showList}>
              List
            </button>
            .
          </small>
        )}
      </div>

      {mode !== 'list' ? (
        <div className="card cal-card">
          <CalendarToolbar mode={mode} cursor={calDate} onCursor={(d) => set('calDate', d)} onMode={setMode} />
          {isLoading ? (
            <TableSkeleton rows={7} />
          ) : error ? (
            <div className="p-4">
              <ErrorState text="Could not load appointments" onRetry={() => refetch()} />
            </div>
          ) : (
            <AppointmentCalendar
              mode={mode}
              cursor={calDate}
              appointments={shown}
              doctors={doctors || []}
              doctorId={doctorId}
              onOpen={(a) => setOpenId(a.id)}
              onPickDay={(d) => {
                set('calDate', d)
                setMode('day')
              }}
            />
          )}
        </div>
      ) : (
      <div className="card">
        {isLoading ? (
          <TableSkeleton rows={7} />
        ) : error ? (
          <div className="p-4">
            <ErrorState text="Could not load appointments" onRetry={() => refetch()} />
          </div>
        ) : shown.length === 0 ? (
          <EmptyState icon="calendar" text={q.trim() || doctorId || patientId ? 'No appointments match.' : EMPTY_TEXT[tab]} />
        ) : (
          <div className="scroll">
            {/* Each row is short; click it to open the appointment notes underneath */}
            <table className="t table-fixed w-full min-w-[1000px]">
              <colgroup>
                <col style={{ width: '18%' }} />
                <col style={{ width: '17%' }} />
                <col style={{ width: '19%' }} />
                <col style={{ width: '12%' }} />
                <col style={{ width: '10%' }} />
                <col style={{ width: '24%' }} />
              </colgroup>
              <thead>
                <tr>
                  <th>Patient</th>
                  <th>Visiting Date</th>
                  <th>Purpose of visit</th>
                  <th>Status</th>
                  <th>Caller ID</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {paged.pageItems.map((a) => {
                  const doctor = a.doctor_id ? a.doctor_name : a.doctor_requested || 'Doctor not chosen'
                  const doc = a.doctor_id ? doctorById.get(a.doctor_id) : undefined
                  const isOpen = expanded === a.id
                  const toggle = () => setExpanded(isOpen ? null : a.id)
                  const { name, said } = savedAndHeard(a)
                  const label = name || 'Patient'
                  return (
                    <Fragment key={a.id}>
                      <tr
                        id={`appt-${a.id}`}
                        className={`appt-row cursor-pointer ${isOpen ? 'appt-open' : ''} ${flash === a.id ? 'row-flash' : ''}`}
                        onClick={toggle}
                        aria-expanded={isOpen}
                        title={isOpen ? 'Click to close the notes' : 'Click to open the appointment notes'}
                      >
                        <td>
                          <b className={`person-name ${label.length > 22 ? 'long' : ''}`}>{label}</b>
                          {said && <span className="said-as">Name said on the call: {said}</span>}
                          {a.patient_code && a.patient_id && (
                            <Link
                              to="/patients/$id"
                              params={{ id: String(a.patient_id) }}
                              search={{ from: 'appointments' }}
                              onClick={(e) => e.stopPropagation()}
                              className="block w-fit whitespace-nowrap text-[12px] font-bold text-brand hover:underline"
                              title={`Open patient ${a.patient_code}`}
                            >
                              {a.patient_code}
                            </Link>
                          )}
                          <small className="block whitespace-nowrap text-ink-soft">{a.phone_number || 'No number'}</small>
                        </td>
                        <td>
                          {a.start_at ? <b className="block">{visitLabel(a.start_at)}</b> : <span className="block text-ink-muted">Day not set yet</span>}
                          <small className={`block ${a.doctor_id ? 'text-ink-soft' : 'text-ink-muted'}`}>
                            {doctor}
                            {a.doctor_id && a.doctor_specialty ? ` · ${a.doctor_specialty}` : ''}
                          </small>
                        </td>
                        <td>
                          <span className="clamp2 text-[13.5px]">{a.reason ? sentenceCase(a.reason) : <span className="text-ink-muted">No reason given</span>}</span>
                          {a.change_note && (
                            <small className={`block break-words font-bold ${a.status === 'cancel_requested' ? 'text-bad' : 'text-warn'}`}>{plainTime(a.change_note)}</small>
                          )}
                          <span className="mt-1 inline-block text-[12px] font-bold text-brand">{isOpen ? '▴ Hide appointment details' : '▾ Appointment details'}</span>
                        </td>
                        <td className="overflow-hidden">
                          <AppointmentStatusBadge status={a.status} />
                          {a.status === 'cancelled' && a.last_action === 'cancelled' && a.last_action_at && (
                            <small className="mt-1 block text-ink-soft">Cancelled {cancelledOn(a.last_action_at)}</small>
                          )}
                        </td>
                        <td onClick={(e) => e.stopPropagation()}>
                          {a.call_ref && a.call_log_id ? (
                            <Link
                              to="/calls/$id"
                              params={{ id: String(a.call_log_id) }}
                              search={{ from: 'appointments' }}
                              className="btn sm callref whitespace-nowrap"
                              title="Open the call: transcript and recording"
                            >
                              {a.call_ref} →
                              {!!a.related_calls?.length && <span className="ml-1 text-[11px] font-semibold text-ink-soft">+{a.related_calls.length}</span>}
                            </Link>
                          ) : a.source === 'web_chat' ? (
                            <button type="button" className="pill info whitespace-nowrap cursor-pointer" onClick={() => setChatFor(a)} title="Requested through the chat on the login page. Click to read the chat.">Online ▸ chat</button>
                          ) : a.source === 'staff' ? (
                            <small className="text-ink-muted">Staff</small>
                          ) : (
                            <small className="text-ink-muted">—</small>
                          )}
                        </td>
                        <td onClick={(e) => e.stopPropagation()}>{actionsFor(a)}</td>
                      </tr>
                      {isOpen && (
                        <tr className="appt-notes-row">
                          <td colSpan={6}>
                            <AppointmentNotes a={a} onViewChat={() => setChatFor(a)} doctorHours={doc ? availabilityLabel(doc) : null} />
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}
        {!isLoading && <Pagination paged={paged} noun="appointments" pageSize={PAGE_SIZE} onPageSizeChange={setPageSize} />}
      </div>
      )}

      {/* Calendar: the appointment's details and the same buttons as its row in the list (before the dialogs, so they open on top) */}
      <Drawer
        open={!!opened}
        // Esc in a Confirm / Reschedule / Cancel dialog closes only that dialog
        onClose={() => !confirming && !rescheduling && !cancelling && setOpenId(null)}
        title={opened ? savedAndHeard(opened).name || 'Patient' : ''}
        subtitle={opened ? `${opened.phone_number || 'No number'}${opened.start_at ? ` · ${visitLabel(opened.start_at)}` : ''}` : ''}
        footer={opened ? <div className="flex flex-wrap items-center justify-between gap-2"><AppointmentStatusBadge status={opened.status} />{actionsFor(opened)}</div> : undefined}
      >
        {opened && <AppointmentNotes a={opened} onViewChat={() => setChatFor(opened)} doctorHours={opened.doctor_id && doctorById.get(opened.doctor_id) ? availabilityLabel(doctorById.get(opened.doctor_id)!) : null} />}
      </Drawer>

      {confirming && <ConfirmModal appointment={confirming} doctors={doctors || []} mode="confirm" onClose={() => setConfirming(null)} />}
      {rescheduling && <ConfirmModal appointment={rescheduling} doctors={doctors || []} mode="reschedule" onClose={() => setRescheduling(null)} />}
      <Modal
        open={!!chatFor}
        onClose={() => setChatFor(null)}
        title="Online chat"
        subtitle={chatFor ? `${savedAndHeard(chatFor).name || 'Patient'} · ${chatFor.phone_number || 'no number'} · ${chatFor.chat_transcript?.length ?? 0} messages` : ''}
      >
        {chatFor?.chat_transcript?.length ? <ChatTranscript turns={chatFor.chat_transcript} /> : <p className="text-[13px] text-ink-muted">No chat was saved for this request.</p>}
      </Modal>

      {creating && <CreateModal doctors={doctors || []} onClose={() => setCreating(false)} />}

      <Modal
        open={!!cancelling}
        onClose={() => setCancelling(null)}
        title={cancelling?.status === 'cancel_requested' ? 'Confirm the cancellation?' : 'Cancel this appointment?'}
        subtitle={cancelling ? `${savedAndHeard(cancelling).name || 'Patient'} · ${cancelling.doctor_name}${cancelling.start_at ? ` · ${visitLabel(cancelling.start_at)}` : ''}` : ''}
      >
        <p className="text-ink-soft">
          {cancelling?.status === 'cancel_requested'
            ? 'The patient asked to cancel this appointment on a call. Confirm it, and let the patient know it is cancelled.'
            : 'Let the patient know it is cancelled.'}
        </p>
        <div className="mt-4">
          <span className="lbl mb-1.5 block">Reason for cancelling</span>
          <div className="mb-2 flex flex-wrap gap-1.5">
            {CANCEL_REASONS.map((r) => (
              <button
                key={r}
                type="button"
                className={`chip cursor-pointer ${cancelReason === r ? '!border-[var(--accent)] !text-[var(--accent)] font-semibold' : ''}`}
                onClick={() => setCancelReason(r)}
              >
                {r}
              </button>
            ))}
          </div>
          <textarea
            className="field !h-20 py-2"
            value={cancelReason}
            onChange={(e) => setCancelReason(e.target.value)}
            placeholder="Pick a reason above or type one, e.g. Patient is travelling"
            maxLength={300}
            aria-label="Reason for cancelling"
          />
        </div>
        <div className="mt-5 flex justify-end gap-2">
          <button className="btn" onClick={() => setCancelling(null)}>
            Keep it
          </button>
          <button
            className="btn d"
            disabled={update.isPending || cancelReason.trim().length < 3}
            title={cancelReason.trim().length < 3 ? 'Add a reason first' : undefined}
            onClick={() => {
              if (!cancelling) return
              update.mutate(
                { id: cancelling.id, status: 'cancelled', reason: cancelReason.trim() },
                { ...done('Appointment cancelled', savedAndHeard(cancelling).name || ''), onSettled: () => setCancelling(null) },
              )
            }}
          >
            Cancel appointment
          </button>
        </div>
      </Modal>
    </div>
  )
}

/** The buttons for one appointment, side by side: no hidden menu. */
function RowActions({ a, onConfirm, onReschedule, onCancel, onVisited, onKeep, busy }: {
  a: Appointment
  onConfirm: (a: Appointment) => void
  onReschedule: (a: Appointment) => void
  onCancel: (a: Appointment) => void
  onVisited: () => void
  onKeep: () => void
  busy: boolean
}) {
  const active = a.status === 'pending' || a.status === 'confirmed'
  return (
    <div className="flex flex-wrap items-center gap-1.5">
      {a.status === 'pending' && (
        <button className="btn sm p" onClick={() => onConfirm(a)} title="Mark as confirmed after you have spoken to the patient">
          <Icon name="check" className="h-3.5 w-3.5" /> Confirm
        </button>
      )}
      {a.status === 'cancel_requested' && (
        <>
          <button className="btn sm dfill" onClick={() => onCancel(a)} title="The patient asked to cancel on the phone. Confirm it and let them know">
            Confirm cancel
          </button>
          <button className="btn sm" disabled={busy} onClick={onKeep} title="The patient changed their mind: keep the appointment">
            Keep
          </button>
        </>
      )}
      {active && (
        <button className="btn sm" onClick={() => onReschedule(a)} title="Change the doctor, day or time">
          Reschedule
        </button>
      )}
      {a.status === 'confirmed' && (
        <button className="btn sm okfill" disabled={busy} onClick={onVisited} title="The patient came for the visit">
          Visited
        </button>
      )}
      {active && (
        <button className="btn sm d" onClick={() => onCancel(a)} title="Cancel this appointment and let the patient know">
          Cancel
        </button>
      )}
    </div>
  )
}

/** The real date of the decision (never "Today"): "Thu 3 Dec 2026, 10:15:56 PM" (saved in UTC, shown in local time). */
function decisionTime(value: string): string {
  const d = new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(value) ? value : `${value}Z`)
  const date = d.toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' }).replace(',', '')
  const time = d.toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit', second: '2-digit' })
  return `${date}, ${time}`
}

const MONTH_IN_TEXT =/\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b/i

/**
 * What the patient asked for, in their words ("Tuesday 5:30 PM"), with the calendar date added when the words
 * don't carry one. Only while the visit is still the one they asked for (staff/patient moves change the date).
 */
function askedFor(a: Appointment): string {
  const words = plainTime(a.preferred_time)
  if (!words || !a.start_at || a.last_action || MONTH_IN_TEXT.test(words)) return words
  const date = new Date(a.start_at).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' })
  return `${words} · ${date}`
}

/** "8 Dec" (saved in UTC, shown in local time): when the appointment was cancelled, under its status. */
function cancelledOn(value: string): string {
  const d = new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(value) ? value : `${value}Z`)
  return d.toLocaleDateString('en-GB', { day: 'numeric', month: 'short' })
}

const EVENT_TITLES: Record<string, [string, string]> = {
  booked: ['Appointment requested', 'Booked by staff'],
  rescheduled: ['Patient moved the appointment', 'Staff rescheduled the appointment'],
  cancel_requested: ['Patient asked to cancel', 'Cancellation requested'],
  confirmed: ['Appointment confirmed', 'Staff confirmed the appointment'],
  cancelled: ['Appointment cancelled', 'Staff cancelled the appointment'],
  kept: ['Cancellation declined', 'Staff kept the appointment'],
}

/** Colour of an event's dot on the history rail */
const EVENT_TONE: Record<string, string> = {
  booked: 'accent', rescheduled: 'warn', cancel_requested: 'bad', cancelled: 'bad', confirmed: 'ok', kept: 'ok',
}

/** Every step in order, in a scrolling list: what happened, when, and the call (button) or the staff member who did it. */
function AppointmentHistory({ a }: { a: Appointment }) {
  const events = a.timeline ?? []
  if (!events.length) {
    return (
      <>
        <span className="lbl">Appointment history</span>
        {a.call_log_id ? (
          <Link to="/calls/$id" params={{ id: String(a.call_log_id) }} search={{ from: 'appointments' }} className="call-btn" title="Open the call: full transcript and recording">
            <b>{a.call_ref}</b>
            <small>{a.call_at ? friendlyTime(a.call_at, true) : 'Booking call'}</small>
          </Link>
        ) : (
          <small className="text-ink-muted">{a.source === 'agent' ? 'No call is linked to this request.' : a.source === 'web_chat' ? 'Booked online from the login page, not on a call.' : 'Booked by clinic staff, not on a call.'}</small>
        )}
        {a.source === 'agent' && a.call_summary && <p className="hist-summary">{a.call_summary}</p>}
      </>
    )
  }
  return (
    <>
      <span className="lbl">Appointment history · {events.length}</span>
      <ol className="hist-list">
        {events.map((e, i) => {
          const [patientTitle, staffTitle] = EVENT_TITLES[e.kind] ?? [e.kind, e.kind]
          const onCall = e.actor === 'patient'
          // A patient step with no call: made through the chat on the login page
          const online = onCall && !e.call_log_id
          return (
            <li key={i} className={`hist-item tone-${EVENT_TONE[e.kind] ?? 'accent'}`}>
              <span className="hist-dot" aria-hidden />
              <div className="hist-head">
                <span className="hist-title">{onCall ? patientTitle : staffTitle}</span>
                {online ? (
                  <span className="hist-chip plain">Online · login page</span>
                ) : onCall && e.call_log_id ? (
                  <Link to="/calls/$id" params={{ id: String(e.call_log_id) }} search={{ from: 'appointments' }} className="hist-chip" title="Open the call: full transcript and recording">
                    {e.call_ref}
                  </Link>
                ) : (
                  <span className="hist-chip plain">By {e.staff_name || 'staff'}</span>
                )}
                <span className="hist-when">{decisionTime(e.at)}</span>
              </div>
              {e.kind === 'rescheduled' && e.detail?.includes('→') && (
                <div className="hist-moved">Moved to <b>{e.detail.split('→').pop()!.trim()}</b></div>
              )}
              {onCall && !online && <p className="hist-summary">{e.call_summary || 'The call summary appears here a few seconds after the call ends.'}</p>}
            </li>
          )
        })}
      </ol>
    </>
  )
}

/** What opens under a row: the details with the call button beside them, then the full story of the call across the whole width. */
function AppointmentNotes({ a, doctorHours, onViewChat }: { a: Appointment; doctorHours: string | null; onViewChat?: () => void }) {
  const { name, said } = savedAndHeard(a)
  const facts: [string, ReactNode][] = [
    ['Patient', [name, a.phone_number].filter(Boolean).join(' · ')],
    [
      'MRN',
      a.patient_code && a.patient_id ? (
        <Link to="/patients/$id" params={{ id: String(a.patient_id) }} search={{ from: 'appointments' }} className="text-brand hover:underline" title={`Open patient ${a.patient_code}`}>
          {a.patient_code}
        </Link>
      ) : null,
    ],
    ['Name said on the call', said],
    ['Gender', a.patient_gender ? sentenceCase(a.patient_gender) : null],
    ['Who booked', a.patient_relation ? (a.patient_relation === 'self' ? 'The patient themselves' : `The patient's ${a.patient_relation}`) : null],
    ['Doctor', a.doctor_id ? `${a.doctor_name}${a.doctor_specialty ? ` · ${a.doctor_specialty}` : ''}` : a.doctor_requested || 'Not chosen yet'],
    ['Doctor available', doctorHours],
    ['Visit', a.start_at ? visitLabel(a.start_at) : 'Day not set yet'],
    ['Asked for', askedFor(a)],
    ['Reason', a.reason ? sentenceCase(a.reason) : null],
    ['Language', a.call_language ? LANGUAGE_LABELS[a.call_language] || a.call_language : null],
  ]

  return (
    <div className="appt-notes">
      <div className="appt-notes-top">
        <div className="min-w-0 p-4">
          <span className="lbl mb-2 block">Appointment details</span>
          <div className="grid grid-cols-[minmax(110px,160px)_minmax(0,1fr)] gap-x-3 gap-y-1.5 text-[13.5px] leading-snug">
            {facts
              .filter(([, v]) => v)
              .map(([k, v]) => (
                <Fragment key={k}>
                  <span className="font-semibold text-ink-soft">{k}</span>
                  <b className="min-w-0 break-words">{v}</b>
                </Fragment>
              ))}
          </div>
          {!!a.chat_transcript?.length && onViewChat && (
            <button type="button" className="btn sm mt-3" onClick={onViewChat}>
              View online chat ({a.chat_transcript.length})
            </button>
          )}
        </div>
        <div className="appt-notes-aside">
          <AppointmentHistory a={a} />
        </div>
      </div>
    </div>
  )
}

/** The online chat the patient had on the login page, like the call transcript for a phone booking. */
function ChatTranscript({ turns }: { turns: NonNullable<Appointment['chat_transcript']> }) {
  return (
    <div>
      <div className="max-h-[60vh] space-y-2 overflow-y-auto rounded-xl bg-card-2 p-3 text-[13px] leading-snug">
        {turns.map((t, i) => (
          <div key={i} className={`flex ${t.role === 'user' ? 'justify-end' : 'justify-start'}`}>
            <div className="max-w-[80%]">
              <small className={`mb-0.5 block text-[11px] font-bold text-ink-muted ${t.role === 'user' ? 'text-right' : ''}`}>
                {t.role === 'user' ? 'Patient' : 'AI assistant'}
              </small>
              <div
                className={`whitespace-pre-wrap break-words rounded-2xl px-3 py-2 ${t.role === 'user' ? 'text-white' : 'border border-line bg-card text-ink'}`}
                style={t.role === 'user' ? { background: 'var(--accent)' } : undefined}
              >
                {t.text}
              </div>
            </div>
          </div>
        ))}
      </div>
    </div>
  )
}

/** Pick a doctor, a day and a rough time within the doctor's working hours (no fixed slots). */
function VisitPicker({ doctors, doctorId, setDoctorId, visit, setVisit, required = false, showErrors = false }: {
  doctors: Doctor[]
  doctorId: number | null
  setDoctorId: (id: number | null) => void
  /** "YYYY-MM-DDTHH:MM" (clinic time) */
  visit: string
  setVisit: (v: string) => void
  /** Mark the fields as required (*) */
  required?: boolean
  /** Show "required" messages for empty fields (after the user tried to save) */
  showErrors?: boolean
}) {
  const doctor = doctors.find((d) => d.id === doctorId)
  const day = visit.slice(0, 10)
  const time = visit.slice(11, 16)
  const problem = doctor ? visitProblem(doctor, visit) : null
  const setPart = (newDay: string, newTime: string) => setVisit(newDay && newTime ? `${newDay}T${newTime}` : newDay ? `${newDay}T` : '')
  const star = required ? <span className="text-bad" aria-hidden> *</span> : null
  const missing = (msg: string) => <small className="mt-1 block text-bad">{msg}</small>

  return (
    <div className="space-y-3">
      <label className="block">
        <span className="lbl mb-1.5 block">Doctor{star}</span>
        <select className="field" required={required} aria-invalid={showErrors && !doctorId} value={doctorId ?? ''} onChange={(e) => setDoctorId(e.target.value ? Number(e.target.value) : null)}>
          <option value="">Choose a doctor…</option>
          {doctors.filter((d) => d.is_active).map((d) => (
            <option key={d.id} value={d.id}>
              {d.name} · {d.specialty}
            </option>
          ))}
        </select>
        {showErrors && !doctorId && missing('Choose a doctor.')}
      </label>
      {doctor && <p className="note !my-0 text-[13px]">Available {availabilityLabel(doctor)}. The patient comes any time within these hours.</p>}
      <div className="grid grid-cols-2 gap-3">
        <label>
          <span className="lbl mb-1.5 block">Day{star}</span>
          <input type="date" className="field" required={required} aria-invalid={showErrors && !day} min={localISODate(new Date())} value={day} onChange={(e) => setPart(e.target.value, time)} />
          {showErrors && !day && missing('Pick a day.')}
        </label>
        <label>
          <span className="lbl mb-1.5 block">Rough time{star}</span>
          <input type="time" className="field" required={required} aria-invalid={showErrors && !time} value={time} onChange={(e) => setPart(day, e.target.value)} />
          {showErrors && !time && missing('Pick a time.')}
        </label>
      </div>
      {problem && <p className="warnbox !text-[13px]">{problem}</p>}
    </div>
  )
}

/** A complete, valid visit for the chosen doctor. */
function visitOk(doctors: Doctor[], doctorId: number | null, visit: string) {
  const doctor = doctors.find((d) => d.id === doctorId)
  return !!doctor && /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(visit) && !visitProblem(doctor, visit)
}

/**
 * mode "confirm": set (or keep) the doctor and visit, and confirm it.
 * mode "reschedule": move the visit to another doctor/day/time; the status stays as it is
 * (a cancel request becomes a kept appointment again).
 */
function ConfirmModal({ appointment: a, doctors, mode, onClose }: { appointment: Appointment; doctors: Doctor[]; mode: 'confirm' | 'reschedule'; onClose: () => void }) {
  const update = useUpdateAppointment()
  const [doctorId, setDoctorId] = useState<number | null>(a.doctor_id)
  const [visit, setVisit] = useState((a.start_at || '').slice(0, 16))
  const [notes, setNotes] = useState(a.staff_notes || '')
  const [reason, setReason] = useState('')
  const [err, setErr] = useState<string | null>(null)
  const rescheduling = mode === 'reschedule'
  // The visit the agent already saved is kept as it is (it was checked when it was recorded)
  const unchanged = doctorId === a.doctor_id && visit === (a.start_at || '').slice(0, 16) && !!a.start_at
  // Rescheduling needs an actual change; confirming may keep the saved visit
  const valid =
    !!doctorId &&
    (rescheduling ? !unchanged && visitOk(doctors, doctorId, visit) && reason.trim().length >= 3 : unchanged || visitOk(doctors, doctorId, visit))
  const status = rescheduling ? (a.status === 'cancel_requested' ? (a.confirmed_at ? 'confirmed' : 'pending') : undefined) : 'confirmed'

  const save = () => {
    if (!valid) return
    setErr(null)
    update.mutate(
      rescheduling
        ? { id: a.id, doctor_id: doctorId!, start_at: visit, reason: reason.trim(), ...(status ? { status } : {}) }
        : { id: a.id, doctor_id: doctorId!, start_at: visit, staff_notes: notes, ...(status ? { status } : {}) },
      {
        onSuccess: () => {
          toast.success(rescheduling ? 'Appointment rescheduled' : 'Appointment confirmed', savedAndHeard(a).name || '')
          onClose()
        },
        onError: (e) => setErr(errorText(e, 'Could not save. Check the day and time are within the doctor\'s working hours.')),
      },
    )
  }

  return (
    <Modal open onClose={onClose} title={rescheduling ? 'Reschedule appointment' : 'Confirm appointment'} subtitle={`${savedAndHeard(a).name || 'Patient'} · ${a.phone_number || 'no number'}`}>
      <div className="dark-labels space-y-3.5">
        <div className="kv !grid-cols-2 text-[13px]">
          <div>
            <span className="lbl">Asked for</span>
            <b>{a.doctor_requested || '—'}</b>
          </div>
          <div>
            <span className="lbl">Preferred time</span>
            <b>{a.start_at ? visitLabel(a.start_at) : plainTime(a.preferred_time) || '—'}</b>
          </div>
          {a.reason && (
            <div className="col-span-2">
              <span className="lbl">Reason</span>
              <b>{sentenceCase(a.reason)}</b>
            </div>
          )}
        </div>
        {/* Staff's own earlier reschedule note isn't needed here; patient changes still show */}
        {!rescheduling && <p className="text-[13px] text-ink">Call the patient first and agree the doctor, day and rough time. Confirm only what they agreed to.</p>}
        <VisitPicker doctors={doctors} doctorId={doctorId} setDoctorId={setDoctorId} visit={visit} setVisit={setVisit} required={rescheduling} showErrors={rescheduling} />
        {rescheduling && unchanged && (
          <p className="warnbox !text-[13px]">Choose a different doctor, day or time. It is the same as the current appointment.</p>
        )}
        {rescheduling ? (
          <label className="block">
            <span className="lbl mb-1.5 block">Reason for rescheduling<span className="text-bad" aria-hidden> *</span></span>
            <textarea
              className="field !h-20 py-2"
              required
              aria-invalid={reason.trim().length < 3}
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              maxLength={500}
              placeholder="e.g. Doctor on leave that day / Patient asked for an evening slot"
            />
            {reason.trim().length < 3 && <small className="mt-1 block text-ink-muted">A reason is required (at least 3 characters) so the team knows why it moved.</small>}
          </label>
        ) : (
          <label className="block">
            <span className="lbl mb-1.5 block">Staff notes (optional)</span>
            <textarea className="field !h-20 py-2" value={notes} onChange={(e) => setNotes(e.target.value)} placeholder="e.g. Spoke to Ravi, prefers evening" />
          </label>
        )}
        {err && <p className="alertbox !text-[13px]">{err}</p>}
        <div className="flex justify-end gap-2">
          <button className="btn" onClick={onClose}>
            Close
          </button>
          <button className="btn p" disabled={!valid || update.isPending} onClick={save}>
            {update.isPending && <Spinner />} {rescheduling ? 'Save new time' : 'Confirm appointment'}
          </button>
        </div>
      </div>
    </Modal>
  )
}

function CreateModal({ doctors, onClose }: { doctors: Doctor[]; onClose: () => void }) {
  const create = useCreateAppointment()
  const [name, setName] = useState('')
  const [phone, setPhone] = useState('')
  const [reason, setReason] = useState('')
  const [doctorId, setDoctorId] = useState<number | null>(null)
  const [visit, setVisit] = useState('')
  const [err, setErr] = useState<string | null>(null)
  // Saved as +91XXXXXXXXXX (lib/phone.ts, same rule as the backend)
  const mobile = toIndianMobile(phone)
  const valid = name.trim() && mobile !== null && visitOk(doctors, doctorId, visit)

  const save = () => {
    if (!valid) return
    setErr(null)
    create.mutate(
      { patient_name: name.trim(), phone_number: mobile!, doctor_id: doctorId!, start_at: visit, reason: reason.trim() || undefined, confirmed: true },
      {
        onSuccess: () => {
          toast.success('Appointment booked', name.trim())
          onClose()
        },
        onError: (e) => setErr(errorText(e, 'Could not book this visit.')),
      },
    )
  }

  return (
    <Modal open onClose={onClose} title="New appointment" subtitle="Book a confirmed appointment for a walk-in or a call staff took">
      <div className="space-y-3.5">
        <div className="grid grid-cols-2 gap-3">
          <label>
            <span className="lbl mb-1.5 block">Patient name</span>
            <input className="field" value={name} onChange={(e) => setName(e.target.value)} autoFocus />
          </label>
          <label>
            <span className="lbl mb-1.5 block">Phone</span>
            <input className="field" value={phone} onChange={(e) => setPhone(e.target.value)} placeholder="98765 43210" inputMode="tel" />
            {phone && !mobile && <small className="mt-1 block text-[11.5px] text-bad">Enter a {MOBILE_HINT}.</small>}
            {mobile && mobile !== phone.trim() && <small className="mt-1 block text-[11.5px] text-ink-muted">Saved as {mobile}</small>}
          </label>
        </div>
        <label className="block">
          <span className="lbl mb-1.5 block">Reason (optional)</span>
          <input className="field" value={reason} onChange={(e) => setReason(e.target.value)} />
        </label>
        <VisitPicker doctors={doctors} doctorId={doctorId} setDoctorId={setDoctorId} visit={visit} setVisit={setVisit} />
        {err && <p className="alertbox !text-[13px]">{err}</p>}
        <div className="flex justify-end gap-2">
          <button className="btn" onClick={onClose}>
            Cancel
          </button>
          <button className="btn p" disabled={!valid || create.isPending} onClick={save}>
            {create.isPending && <Spinner />} Book appointment
          </button>
        </div>
      </div>
    </Modal>
  )
}
