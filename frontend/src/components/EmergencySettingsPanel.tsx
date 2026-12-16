import { useEffect, useState } from 'react'
import {
  useEmergencySettings,
  useSaveEmergencySettings,
  type EmergencySettings,
  type EmergencySettingsInput,
  type HoursDay,
} from '../hooks/useClinic'
import { Panel, Spinner } from './ui'
import { WEEKDAYS } from './clinic'
import { toast, errorText } from './toast'

type Form = EmergencySettingsInput

const MODES: { key: Form['emergency_mode']; name: string; note: string }[] = [
  { key: 'always', name: '24/7 Clinic', note: 'Emergency help is on 24 hours a day, 7 days a week. The agent asks every caller if it is an emergency and forwards emergency calls at any time.' },
  {
    key: 'after_hours',
    name: 'Off-Duty Hours',
    note: 'Emergency help is on only when the clinic is closed. During opening hours the agent does not ask; if a caller has an emergency, it gives the emergency number and adds an urgent follow-up for staff.',
  },
]

function toForm(s: EmergencySettings): Form {
  return {
    emergency_mode: s.emergency_mode,
    contact_choice: s.contact_choice,
    doctor_number: s.doctor_number,
    emergency_number: s.emergency_number,
    hours: s.hours.map((h) => ({ ...h })),
  }
}

export function EmergencySettingsPanel() {
  const { data } = useEmergencySettings()
  const save = useSaveEmergencySettings()
  const [form, setForm] = useState<Form | null>(null)
  const [err, setErr] = useState<string | null>(null)

  useEffect(() => {
    if (data) setForm(toForm(data))
  }, [data])

  if (!form || !data) {
    return (
      <Panel title="Emergency calls" subtitle="How the agent handles emergencies">
        <div className="px-[18px] pb-[18px]">
          <Spinner />
        </div>
      </Panel>
    )
  }

  const set = <K extends keyof Form>(key: K, value: Form[K]) => setForm((f) => (f ? { ...f, [key]: value } : f))
  const setDay = (day: number, patch: Partial<HoursDay>) =>
    set('hours', form.hours.map((h) => (h.day === day ? { ...h, ...patch } : h)))

  const hoursOk = form.hours.every((h) => !h.open || h.start < h.end)
  const doctorOk = form.contact_choice !== 'doctor' || form.doctor_number.trim() !== ''
  const dirty = JSON.stringify(form) !== JSON.stringify(toForm(data))

  const submit = (e: React.FormEvent) => {
    e.preventDefault()
    setErr(null)
    save.mutate(form, {
      onSuccess: () => toast.success('Emergency settings saved'),
      onError: (er) => setErr(errorText(er, 'Could not save the settings.')),
    })
  }

  const afterHours = form.emergency_mode === 'after_hours'

  return (
    <Panel
      title="Emergency calls"
      subtitle="How the agent handles an emergency, and where the call is forwarded"
      right={
        afterHours ? (
          <span className={`pill ${data.is_open_now ? 'ok' : 'warn'}`}>{data.is_open_now ? 'Clinic open now' : 'Clinic closed now'}</span>
        ) : undefined
      }
    >
      <form onSubmit={submit} className="space-y-4 px-[18px] pb-[18px]">
        <div>
          <span className="lbl mb-1.5 block">When are emergencies handled?</span>
          <div className="grid gap-3 sm:grid-cols-2">
            {MODES.map((m) => (
              <button
                type="button"
                key={m.key}
                className={`swatch ${form.emergency_mode === m.key ? 'on' : ''}`}
                onClick={() => set('emergency_mode', m.key)}
              >
                <span className="min-w-0 flex-1 text-left">
                  <b>{m.name}</b>
                  <small>{m.note}</small>
                </span>
              </button>
            ))}
          </div>
        </div>

        <div>
          <span className="lbl mb-1.5 block">Forward emergency calls to</span>
          <div className="grid gap-3 sm:grid-cols-2">
            {(
              [
                { key: 'doctor', label: 'Doctor number', field: 'doctor_number', placeholder: '+919876543210' },
                {
                  key: 'emergency',
                  label: 'Emergency number',
                  field: 'emergency_number',
                  placeholder: data.default_emergency_number || '+919876543210',
                },
              ] as const
            ).map((n) => (
              <label key={n.key} className={`swatch block cursor-pointer ${form.contact_choice === n.key ? 'on' : ''}`}>
                <span className="mb-1.5 flex items-center gap-2">
                  <input
                    type="radio"
                    name="contact_choice"
                    checked={form.contact_choice === n.key}
                    onChange={() => set('contact_choice', n.key)}
                  />
                  <b>{n.label}</b>
                  {form.contact_choice === n.key && <span className="pill acc ml-auto">Selected</span>}
                </span>
                <input
                  className="field"
                  inputMode="tel"
                  value={form[n.field]}
                  onChange={(e) => set(n.field, e.target.value)}
                  placeholder={n.placeholder}
                />
              </label>
            ))}
          </div>
          <p className="mt-1.5 text-[12.5px] text-ink-muted">
            Only the selected number rings. If nobody answers, the caller is told the emergency number
            {data.emergency_number ? '' : ` (${data.default_emergency_number} until one is saved here)`}. The doctor's number is never
            read out to callers.
          </p>
        </div>

        <div>
          <span className="lbl mb-1.5 block">Clinic opening hours {afterHours ? '' : '(used only in “Off-Duty Hours” mode)'}</span>
          <div className="space-y-1.5">
            {form.hours.map((h) => (
              <div key={h.day} className="flex flex-wrap items-center gap-2.5">
                <label className="flex w-24 items-center gap-2">
                  <input type="checkbox" checked={h.open} onChange={(e) => setDay(h.day, { open: e.target.checked })} />
                  <span className="text-[13.5px] font-bold">{WEEKDAYS[h.day]}</span>
                </label>
                {h.open ? (
                  <>
                    <input type="time" className="field !w-32" value={h.start} onChange={(e) => setDay(h.day, { start: e.target.value })} />
                    <span className="text-ink-muted">to</span>
                    <input type="time" className="field !w-32" value={h.end} onChange={(e) => setDay(h.day, { end: e.target.value })} />
                  </>
                ) : (
                  <span className="text-[13px] text-ink-muted">Closed all day</span>
                )}
              </div>
            ))}
          </div>
        </div>

        {!hoursOk && <p className="text-[12.5px] text-bad">Closing time must be after opening time.</p>}
        {!doctorOk && <p className="text-[12.5px] text-bad">Enter the doctor's number, or select the emergency number.</p>}
        {err && <p className="alertbox !text-[13px]">{err}</p>}
        <div className="flex justify-end">
          <button type="submit" className="btn p" disabled={!dirty || !hoursOk || !doctorOk || save.isPending}>
            {save.isPending && <Spinner />} Save emergency settings
          </button>
        </div>
      </form>
    </Panel>
  )
}
