import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { apiClient } from '../lib/apiClient'

export interface Appointment {
  id: number
  doctor_id: number | null
  doctor_name: string
  doctor_specialty: string | null
  /** The doctor or specialty as the caller asked for it */
  doctor_requested: string | null
  patient_id: number | null
  patient_name: string
  /** male | female, worked out on the call; null when it could not be told */
  patient_gender?: string | null
  /** How the patient is related to the caller: self, daughter, son, friend ... */
  patient_relation?: string | null
  /** What the gender was taken from: relation | caller said | name | caller's voice */
  gender_source?: string | null
  phone_number: string | null
  call_log_id: number | null
  call_ref: string | null
  reason: string | null
  /** The caller's preferred time in words */
  preferred_time: string | null
  /** Visit day and rough arrival time (clinic-local), null until a day is set */
  start_at: string | null
  end_at: string | null
  /** pending | confirmed | cancel_requested (patient asked to cancel) | cancelled | completed */
  status: string
  /** agent (phone call) | staff | web_chat (login-page chat) */
  source: string
  staff_notes: string | null
  /** Last change the patient made by phone, e.g. "Moved by patient: was Fri 21 Nov, around 2 PM" */
  change_note: string | null
  /** Latest decision on the visit: "cancelled" | "rescheduled", with its reason and time (UTC) */
  last_action?: string | null
  last_action_reason?: string | null
  last_action_at?: string | null
  confirmed_at: string | null
  created_at: string
  /** Summary of the call the agent recorded this on (the conversation context); null until summarised */
  call_summary?: string | null
  /** When that call happened (UTC) */
  call_at?: string | null
  /** en | hi | te */
  call_language?: string | null
  /** Name on the patient record (patient_name is the name as heard on the call) */
  patient_saved_name?: string | null
  /** Unique MRN (MRN-1003); null for callers not saved as a patient */
  patient_code?: string | null
  /** Later calls that moved or cancelled this appointment (call_log_id is the booking call), oldest first */
  related_calls?: { call_log_id: number; call_ref: string; kind: string; at: string }[]
  /** Everything that happened to it, oldest first: calls (with each call's summary) and staff actions */
  timeline?: AppointmentEvent[]
  /** The online chat the request was made in (source web_chat), oldest message first */
  chat_transcript?: { role: 'user' | 'assistant'; text: string }[] | null
}

export interface AppointmentEvent {
  /** booked | rescheduled | cancel_requested | confirmed | cancelled | kept */
  kind: string
  /** patient (on a call) | staff */
  actor: 'patient' | 'staff'
  at: string
  staff_name?: string | null
  call_log_id?: number | null
  call_ref?: string | null
  call_summary?: string | null
  detail?: string | null
  reason?: string | null
}

export interface AppointmentParams {
  patient_id?: number
  doctor_id?: number
  status?: string
  source?: string
  date_from?: string
  date_to?: string
}

export function useAppointments(params: AppointmentParams = {}) {
  return useQuery({
    queryKey: ['appointments', params],
    queryFn: async () => (await apiClient.listAppointments(params)) as Appointment[],
    refetchInterval: 60000,
  })
}

function invalidateAll(qc: ReturnType<typeof useQueryClient>) {
  qc.invalidateQueries({ queryKey: ['appointments'] })
  qc.invalidateQueries({ queryKey: ['follow-ups'] })
  qc.invalidateQueries({ queryKey: ['notifications'] })
  qc.invalidateQueries({ queryKey: ['dashboard'] })
}

export function useUpdateAppointment() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ id, ...data }: { id: number; status?: string; doctor_id?: number; start_at?: string; staff_notes?: string; reason?: string }) =>
      apiClient.updateAppointment(id, data) as Promise<Appointment>,
    onSuccess: () => invalidateAll(qc),
  })
}

export function useCreateAppointment() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (data: { patient_name: string; phone_number: string; doctor_id: number; start_at: string; reason?: string; confirmed?: boolean }) =>
      apiClient.createAppointment(data) as Promise<Appointment>,
    onSuccess: () => invalidateAll(qc),
  })
}
