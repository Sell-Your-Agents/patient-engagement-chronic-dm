import { useState } from 'react'
import { useCreatePatient, useUpdatePatient, type Patient } from '../hooks/usePatients'
import { Modal, Spinner } from './ui'
import { toast, errorText } from './toast'
import { MOBILE_HINT, toIndianMobile } from '../lib/phone'

const LANGUAGES: [string, string][] = [
  ['en', 'English'],
  ['hi', 'Hindi'],
  ['te', 'Telugu'],
]

/** '' = not known (saved as empty) */
const GENDERS: [string, string][] = [
  ['', 'Not known'],
  ['male', 'Male'],
  ['female', 'Female'],
]

export function PatientFormModal({ open, onClose, patient, onSaved }: { open: boolean; onClose: () => void; patient?: Patient; onSaved?: (p: Patient) => void }) {
  const editing = Boolean(patient)
  const create = useCreatePatient()
  const update = useUpdatePatient()
  const [name, setName] = useState(patient?.name || '')
  const [phone, setPhone] = useState(patient?.phone_number || '')
  const [lang, setLang] = useState(patient?.preferred_language || 'en')
  const [gender, setGender] = useState(patient?.gender || '')
  const [age, setAge] = useState(patient?.age != null ? String(patient.age) : '')
  const [notes, setNotes] = useState(patient?.notes || '')
  const [error, setError] = useState<string | null>(null)

  const busy = create.isPending || update.isPending
  // Saved as +91XXXXXXXXXX. When editing, an unchanged number is left as it is (an old caller ID may not be a
  // mobile number) and only a new one must be a valid mobile number.
  const phoneChanged = !editing || phone.trim() !== (patient?.phone_number || '')
  const mobile = toIndianMobile(phone)
  const phoneOk = !phoneChanged || mobile !== null
  // Empty = not known
  const ageOk = age.trim() === '' || (/^\d{1,3}$/.test(age.trim()) && Number(age) <= 130)
  const valid = name.trim() && phoneOk && ageOk

  const save = (e: React.FormEvent) => {
    e.preventDefault()
    if (!valid) return
    setError(null)
    const data = {
      name: name.trim(),
      ...(phoneChanged ? { phone_number: mobile! } : {}),
      preferred_language: lang,
      gender,
      age: age.trim() === '' ? null : Number(age),
      notes: notes.trim() || null,
    }
    const done = {
      onSuccess: (p: Patient) => {
        toast.success(editing ? 'Patient updated' : 'Patient added', data.name)
        onSaved?.(p)
        onClose()
      },
      onError: (err: unknown) => setError(errorText(err, 'Could not save. Check the phone number is not already used by another patient.')),
    }
    if (editing && patient) update.mutate({ id: patient.id, updates: data }, done)
    // A new patient always has a changed (and so valid) number
    else create.mutate({ ...data, phone_number: mobile! }, done)
  }

  return (
    <Modal open={open} onClose={onClose} title={editing ? 'Edit patient' : 'Add patient'} subtitle={editing ? patient!.phone_number : 'Callers are added automatically after a call; add someone by hand here'}>
      <form onSubmit={save} className="space-y-3.5">
        <label className="block">
          <span className="lbl mb-1.5 block">Full name</span>
          <input className="field" value={name} onChange={(e) => setName(e.target.value)} required autoFocus />
        </label>
        <div className="grid grid-cols-2 gap-3">
          <label>
            <span className="lbl mb-1.5 block">Phone</span>
            <input className="field" value={phone} onChange={(e) => setPhone(e.target.value)} placeholder="98765 43210" inputMode="tel" required />
            {phone && !phoneOk && <small className="mt-1 block text-[11.5px] text-bad">Enter a {MOBILE_HINT}.</small>}
            {phoneChanged && mobile && mobile !== phone.trim() && <small className="mt-1 block text-[11.5px] text-ink-muted">Saved as {mobile}</small>}
          </label>
          <label>
            <span className="lbl mb-1.5 block">Preferred language</span>
            <select className="field" value={lang} onChange={(e) => setLang(e.target.value)}>
              {LANGUAGES.map(([k, v]) => (
                <option key={k} value={k}>
                  {v}
                </option>
              ))}
            </select>
          </label>
          <label>
            <span className="lbl mb-1.5 block">Gender</span>
            <select className="field" value={gender} onChange={(e) => setGender(e.target.value)}>
              {GENDERS.map(([k, v]) => (
                <option key={k} value={k}>
                  {v}
                </option>
              ))}
            </select>
          </label>
          <label>
            <span className="lbl mb-1.5 block">Age (years)</span>
            <input className="field" type="number" inputMode="numeric" min={0} max={130} value={age} onChange={(e) => setAge(e.target.value)} placeholder="Not known" />
            {!ageOk && <small className="mt-1 block text-[11.5px] text-bad">Enter an age from 0 to 130.</small>}
          </label>
        </div>
        <label className="block">
          <span className="lbl mb-1.5 block">Notes (optional)</span>
          <textarea className="field !h-20 py-2" value={notes} onChange={(e) => setNotes(e.target.value)} />
        </label>
        {error && <p className="alertbox !text-[13px]">{error}</p>}
        <div className="flex justify-end gap-2 pt-1">
          <button type="button" className="btn" onClick={onClose}>
            Cancel
          </button>
          <button type="submit" className="btn p" disabled={!valid || busy}>
            {busy && <Spinner />} {editing ? 'Save changes' : 'Add patient'}
          </button>
        </div>
      </form>
    </Modal>
  )
}
