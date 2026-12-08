/**
 * What counts as a match when staff search. The Search page and each list page (Appointments, Follow-ups)
 * use these same rules, so a search shows the same rows, and the same counts, everywhere.
 *
 * A term matches a name (as said on the call or as saved), a call ID (SS-1042), or, with 3 or more digits,
 * part of a phone number.
 */
import type { Appointment } from '../hooks/useAppointments'
import type { FollowUp } from '../hooks/useFollowUps'
import type { Doctor } from '../hooks/useClinic'

function parts(q: string) {
  const term = q.trim().toLowerCase()
  return { term, digits: term.replace(/\D/g, '') }
}

function matchPerson(q: string, names: (string | null | undefined)[], phone: string | null | undefined) {
  const { term, digits } = parts(q)
  if (!term) return true
  if (names.filter(Boolean).join(' ').toLowerCase().includes(term)) return true
  return digits.length >= 3 && (phone || '').replace(/\D/g, '').includes(digits)
}

export function matchAppointment(a: Appointment, q: string) {
  return matchPerson(q, [a.patient_name, a.patient_saved_name, a.call_ref], a.phone_number)
}

export function matchFollowUp(t: FollowUp, q: string) {
  return matchPerson(q, [t.patient_name, t.patient_saved_name, t.call_ref], t.phone_number)
}

/** Doctors by name, specialty or what they treat ("cardio", "diabetes"). */
export function matchDoctor(d: Doctor, q: string) {
  const { term } = parts(q)
  if (!term) return true
  return [d.name, d.specialty, d.treats].join(' ').toLowerCase().includes(term)
}
