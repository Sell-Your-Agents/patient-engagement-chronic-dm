/**
 * Everything that matches one search term: patients, appointments, follow-ups, calls and doctors.
 *
 * It reads the same data the list pages use (same requests, shared cache) and matches it with the same rules
 * (lib/search.ts), so the numbers here are the numbers each page shows when opened with that search.
 */
import { useAppointments, type Appointment } from './useAppointments'
import { useFollowUps, followUpRowKey, type FollowUp } from './useFollowUps'
import { usePatients, type Patient } from './usePatients'
import { useDoctors, type Doctor } from './useClinic'
import { useCallPage, type Call } from './useCalls'
import { appointmentList, localISODate, type AppointmentList } from '../components/clinic'
import { matchAppointment, matchDoctor, matchFollowUp } from '../lib/search'
import { rangeStart, type Range } from '../lib/callRange'

/** The Appointments page's lists (cancel requests have no chip there and show under All). */
export type AppointmentFilter = Exclude<AppointmentList, 'cancel'>
/** The Follow-ups page's tabs: pending = still to call back, done = every task finished. */
export type FollowUpFilter = 'pending' | 'done'

/** One row per call, as on the Follow-ups page. */
export interface FollowUpRow {
  key: string
  items: FollowUp[]
  lead: FollowUp
  open: boolean
  urgent: boolean
}

function rowsByCall(items: FollowUp[]): FollowUpRow[] {
  const map = new Map<string, FollowUp[]>()
  for (const t of items) {
    const key = followUpRowKey(t)
    const list = map.get(key)
    if (list) list.push(t)
    else map.set(key, [t])
  }
  return [...map.entries()].map(([key, list]) => ({
    key,
    items: list,
    lead: list[0]!,
    open: list.some((t) => t.status === 'pending'),
    urgent: list.some((t) => t.status === 'pending' && t.priority === 'urgent'),
  }))
}

const newestFirst = (a: { created_at: string }, b: { created_at: string }) => (a.created_at < b.created_at ? 1 : a.created_at > b.created_at ? -1 : 0)

export interface SearchOptions {
  status?: AppointmentFilter
  fu?: FollowUpFilter
  range?: Range
  callPage?: number
  callPageSize?: number
}

export function useSearchResults(q: string, opts: SearchOptions = {}) {
  const term = q.trim()
  const patientsQ = usePatients(term)
  const appointmentsQ = useAppointments()
  const followUpsQ = useFollowUps()
  const doctorsQ = useDoctors()
  const callsQ = useCallPage({
    q: term || undefined,
    page: opts.callPage || 1,
    page_size: opts.callPageSize || 5,
    date_from: rangeStart(opts.range || 'all'),
    finished_only: true,
  })

  const today = localISODate(new Date())
  const apptMatches = term ? (appointmentsQ.data || []).filter((a) => matchAppointment(a, term)) : []
  const apptCounts: Record<AppointmentFilter | 'all', number> = { all: apptMatches.length, pending: 0, upcoming: 0, past: 0, cancelled: 0 }
  for (const a of apptMatches) {
    const list = appointmentList(a, today)
    if (list !== 'cancel') apptCounts[list]++
  }
  const appointments: Appointment[] = opts.status ? apptMatches.filter((a) => appointmentList(a, today) === opts.status) : apptMatches

  const fuRows = term ? rowsByCall((followUpsQ.data || []).filter((t) => matchFollowUp(t, term)).sort(newestFirst)) : []
  const fuCounts = { all: fuRows.length, pending: fuRows.filter((r) => r.open).length, done: fuRows.filter((r) => !r.open).length }
  const followUps = opts.fu === 'pending' ? fuRows.filter((r) => r.open) : opts.fu === 'done' ? fuRows.filter((r) => !r.open) : fuRows

  const patients: Patient[] = term ? patientsQ.data || [] : []
  const doctors: Doctor[] = term ? (doctorsQ.data || []).filter((d) => matchDoctor(d, term)) : []
  const calls: Call[] = term ? callsQ.data?.items || [] : []
  const callTotal = term ? callsQ.data?.total || 0 : 0

  return {
    term,
    patients,
    appointments,
    apptCounts,
    followUps,
    fuCounts,
    calls,
    callTotal,
    doctors,
    counts: {
      patients: patients.length,
      appointments: appointments.length,
      'follow-ups': followUps.length,
      calls: callTotal,
      doctors: doctors.length,
    },
    loading: patientsQ.isLoading || appointmentsQ.isLoading || followUpsQ.isLoading || doctorsQ.isLoading || callsQ.isLoading,
    callsFetching: callsQ.isFetching,
  }
}
