import { useEffect, useRef, useState, type CSSProperties } from 'react'
import { Icon } from './Icon'
import { Spinner } from './ui'
import { API_BASE } from '../lib/paths'

/** Public "Book an appointment" chat for the login page. Uses plain fetch on purpose: apiClient attaches staff
 *  tokens and sends a 401 to the login page, neither of which applies to a visitor. */

interface Msg {
  role: 'user' | 'assistant'
  text: string
}
interface PublicDoctor {
  id: number
  name: string
  specialty: string
  working_days: number[] // 0 = Monday
  start_time: string
  end_time: string
}
interface Booking {
  name: string
  doctor: string
  when: string
}

/** Dark green for the patient booking chat, so it stands apart from the blue staff Sign in button.
 *  Overriding --accent here recolours everything inside that uses it (launcher, header, send button). */
const BOOKING_THEME = { '--accent': '#15803d', '--accent-2': '#166534' } as CSSProperties

const GREETING: Msg = {
  role: 'assistant',
  text: 'Hi! I can help you send an appointment request to the clinic. Which doctor would you like to see, or what is the visit for?',
}
const DAYS_AHEAD = 14
const SHORT_DAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']

const isoDate = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
// JS getDay(): 0 = Sunday; the clinic's working_days use 0 = Monday
const mondayFirst = (d: Date) => (d.getDay() + 6) % 7

export function BookingChatWidget() {
  const [open, setOpen] = useState(false)
  const [messages, setMessages] = useState<Msg[]>([GREETING])
  const [input, setInput] = useState('')
  const [busy, setBusy] = useState(false)
  const [booking, setBooking] = useState<Booking | null>(null)
  const [doctors, setDoctors] = useState<PublicDoctor[]>([])
  const [picking, setPicking] = useState(false)
  const [doctorId, setDoctorId] = useState('')
  const end = useRef<HTMLDivElement>(null)

  useEffect(() => {
    end.current?.scrollIntoView({ behavior: 'smooth', block: 'end' })
  }, [messages, busy, booking, picking, open])

  // Doctors' schedules, only to grey out days they do not work (loaded the first time the chat opens)
  useEffect(() => {
    if (!open || doctors.length) return
    fetch(`${API_BASE}/public/doctors`)
      .then((r) => (r.ok ? r.json() : []))
      .then((d: PublicDoctor[]) => setDoctors(d))
      .catch(() => {})
  }, [open, doctors.length])

  const send = async (text: string) => {
    const clean = text.trim()
    if (!clean || busy || booking) return
    const next: Msg[] = [...messages, { role: 'user', text: clean }]
    setMessages(next)
    setInput('')
    setPicking(false)
    setBusy(true)
    try {
      // The greeting is local: the server only needs the real conversation
      const res = await fetch(`${API_BASE}/public/chat`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ messages: next.slice(1) }),
      })
      if (res.status === 429) {
        const body = await res.json().catch(() => null)
        throw new Error(body?.detail || 'Too many messages. Please wait a few minutes and try again.')
      }
      if (!res.ok) throw new Error('Sorry, something went wrong. Please try again.')
      const data: { reply: string; booking?: Booking | null } = await res.json()
      setMessages([...next, { role: 'assistant', text: data.reply }])
      if (data.booking) setBooking(data.booking)
    } catch (e) {
      setMessages([...next, { role: 'assistant', text: e instanceof Error ? e.message : 'Sorry, something went wrong.' }])
    } finally {
      setBusy(false)
    }
  }

  const doctor = doctors.find((d) => String(d.id) === doctorId)
  const today = new Date()
  today.setHours(0, 0, 0, 0)
  const days = Array.from({ length: DAYS_AHEAD }, (_, i) => {
    const d = new Date(today)
    d.setDate(today.getDate() + i)
    return d
  })

  const pickDay = (d: Date) => {
    const label = `${SHORT_DAYS[mondayFirst(d)]} ${d.toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' })}`
    send(`${doctor ? `I'd like to see ${doctor.name} on` : "I'd like"} ${label} (${isoDate(d)}).`)
  }

  const reset = () => {
    setMessages([GREETING])
    setBooking(null)
    setInput('')
    setPicking(false)
    setDoctorId('')
  }

  return (
    <>
      {!open && (
        <button
          type="button"
          onClick={() => setOpen(true)}
          className="btn p fixed bottom-5 right-5 z-40 !h-12 !rounded-full !px-5 shadow-lift"
          style={BOOKING_THEME}
          aria-label="Book an appointment"
        >
          <Icon name="messages" className="h-[18px] w-[18px]" /> Book an appointment
        </button>
      )}

      {open && (
        <div
          role="dialog"
          aria-label="Book an appointment"
          className="fixed bottom-4 right-4 z-50 flex h-[min(600px,calc(100vh-2rem))] w-[min(380px,calc(100vw-2rem))] flex-col overflow-hidden rounded-2xl border border-line bg-card shadow-lift"
          style={BOOKING_THEME}
        >
          <header className="flex items-center justify-between gap-2 px-4 py-3 text-white" style={{ background: 'var(--accent)' }}>
            <div className="min-w-0">
              <p className="text-sm font-black leading-tight">Book an appointment</p>
              <p className="text-[11.5px] opacity-85">AI assistant · the clinic confirms by phone</p>
            </div>
            <button type="button" onClick={() => setOpen(false)} className="grid h-8 w-8 place-items-center rounded-md hover:bg-white/15" title="Close" aria-label="Close chat">
              <Icon name="x" className="h-4 w-4" />
            </button>
          </header>

          <div className="flex-1 space-y-2.5 overflow-y-auto px-3.5 py-3 text-[13.5px] leading-snug">
            {messages.map((m, i) => (
              <div key={i} className={`flex ${m.role === 'user' ? 'justify-end' : 'justify-start'}`}>
                <div
                  className={`max-w-[85%] whitespace-pre-wrap break-words rounded-2xl px-3 py-2 ${
                    m.role === 'user' ? 'text-white' : 'bg-card-2 text-ink'
                  }`}
                  style={m.role === 'user' ? { background: 'var(--accent)' } : undefined}
                >
                  {m.text}
                </div>
              </div>
            ))}
            {busy && (
              <div className="flex justify-start">
                <div className="flex items-center gap-2 rounded-2xl bg-card-2 px-3 py-2 text-ink-muted">
                  <Spinner /> Typing…
                </div>
              </div>
            )}
            {booking && (
              <div className="rounded-xl border border-ok bg-ok-bg p-3.5 text-ok">
                <p className="flex items-center gap-1.5 text-sm font-black">
                  <Icon name="checkCircle" className="h-4 w-4" /> Request received
                </p>
                <p className="mt-1 text-[13px] text-ink">
                  {booking.name} · {booking.doctor} · {booking.when}
                </p>
                <p className="mt-1 text-[12.5px] text-ink-muted">The clinic will call you to confirm the appointment.</p>
                <button type="button" onClick={reset} className="btn sm mt-2.5">
                  Start a new request
                </button>
              </div>
            )}
            <div ref={end} />
          </div>

          {picking && !booking && (
            <div className="border-t border-line bg-card-2 px-3.5 py-2.5">
              <select className="field !h-9 !text-[13px]" value={doctorId} onChange={(e) => setDoctorId(e.target.value)} aria-label="Doctor">
                <option value="">Choose a doctor…</option>
                {doctors.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.name} · {d.specialty}
                  </option>
                ))}
              </select>
              <div className="mt-2 grid grid-cols-4 gap-1.5">
                {days.map((d) => {
                  const works = !doctor || doctor.working_days.includes(mondayFirst(d))
                  return (
                    <button
                      key={isoDate(d)}
                      type="button"
                      disabled={!works || busy}
                      onClick={() => pickDay(d)}
                      title={works ? undefined : `${doctor?.name} does not work on ${SHORT_DAYS[mondayFirst(d)]}s`}
                      className="rounded-lg border border-line px-1 py-1.5 text-center text-[11.5px] font-bold leading-tight transition hover:border-brand disabled:cursor-not-allowed disabled:opacity-35"
                    >
                      {SHORT_DAYS[mondayFirst(d)]}
                      <span className="block font-semibold text-ink-muted">{d.toLocaleDateString('en-GB', { day: 'numeric', month: 'short' })}</span>
                    </button>
                  )
                })}
              </div>
              {doctor && (
                <p className="mt-1.5 text-[11.5px] text-ink-muted">
                  {doctor.name}: {doctor.start_time}–{doctor.end_time}. Tell me your preferred time in the chat.
                </p>
              )}
            </div>
          )}

          {!booking && (
            <form
              onSubmit={(e) => {
                e.preventDefault()
                send(input)
              }}
              className="flex items-center gap-2 border-t border-line p-2.5"
            >
              <button
                type="button"
                onClick={() => setPicking((p) => !p)}
                className={`grid h-10 w-10 shrink-0 place-items-center rounded-lg border border-line transition hover:border-brand ${picking ? 'bg-card-2' : ''}`}
                title="Pick a day from a doctor's calendar"
                aria-label="Pick a day"
              >
                <Icon name="calendar" className="h-4 w-4" />
              </button>
              <input
                className="field !h-10 flex-1 !text-[13.5px]"
                value={input}
                onChange={(e) => setInput(e.target.value)}
                maxLength={1000}
                placeholder="Type your message…"
                aria-label="Message"
              />
              <button type="submit" disabled={busy || !input.trim()} className="btn p !h-10 !w-10 shrink-0 !p-0" aria-label="Send">
                <Icon name="arrowUp" className="h-4 w-4" />
              </button>
            </form>
          )}
        </div>
      )}
    </>
  )
}
