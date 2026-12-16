/**
 * What counts as a match when staff search. The Search page and each list page (Appointments, Follow-ups)
 * use these same rules, so a search shows the same rows, and the same counts, everywhere.
 *
 * A term matches a name (as said on the call or as saved), a call ID (SS-1042), an MRN (MRN-1003, also while
 * it is being typed: "mrn", "mrn-10") or, with 3 or more digits, part of a phone number. An MRN search
 * matches only patients by MRN, never phone numbers with the same digits.
 * Upper and lower case never matter, and in an ID the dash is optional ("ss1042", "mrn 1003").
 */
import type { Appointment } from '../hooks/useAppointments'
import type { FollowUp } from '../hooks/useFollowUps'
import type { Doctor } from '../hooks/useClinic'

/** The start of an MRN a search term asks for, typed in full or still being typed: "mrn" -> "MRN-" (every
 * patient), "mrn10" -> "MRN-10", "Mrn 1003" or the old "pt-1003" -> "MRN-1003"; null if it is not an MRN.
 * Same rule as the backend's patient_code_prefix. */
export function patientCodePrefix(q: string) {
  const m = /^(?:mrn-?(\d*)|pt-?(\d+))$/i.exec(q.replace(/\s/g, ''))
  return m ? `MRN-${m[1] ?? m[2]}` : null
}

/** A search term as a call ID ("ss1042", "Ss-1042" -> "SS-1042"), or null. */
function asCallRef(q: string) {
  const m = /^ss-?(\d+)$/i.exec(q.replace(/\s/g, ''))
  return m ? `SS-${Number(m[1])}` : null
}

function parts(q: string) {
  const term = q.trim().toLowerCase()
  return { term, digits: term.replace(/\D/g, '') }
}

function matchPerson(
  q: string,
  patientCode: string | null | undefined,
  callRef: string | null | undefined,
  names: (string | null | undefined)[],
  phone: string | null | undefined,
) {
  const { term, digits } = parts(q)
  if (!term) return true
  // An MRN (whole or being typed) means the patients whose MRN starts so, not phone numbers with those digits
  const code = patientCodePrefix(term)
  if (code) return !!patientCode && patientCode.toUpperCase().startsWith(code)
  const ref = asCallRef(term)
  if (ref && callRef?.toUpperCase() === ref) return true
  if (names.filter(Boolean).join(' ').toLowerCase().includes(term)) return true
  return digits.length >= 3 && (phone || '').replace(/\D/g, '').includes(digits)
}

export function matchAppointment(a: Appointment, q: string) {
  return matchPerson(q, a.patient_code, a.call_ref, [a.patient_name, a.patient_saved_name, a.call_ref], a.phone_number)
}

export function matchFollowUp(t: FollowUp, q: string) {
  return matchPerson(q, t.patient_code, t.call_ref, [t.patient_name, t.patient_saved_name, t.call_ref], t.phone_number)
}

/** Doctors by name, specialty or what they treat ("cardio", "diabetes"). */
export function matchDoctor(d: Doctor, q: string) {
  const { term } = parts(q)
  if (!term) return true
  return [d.name, d.specialty, d.treats].join(' ').toLowerCase().includes(term)
}
