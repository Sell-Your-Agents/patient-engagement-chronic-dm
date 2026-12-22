import { Fragment, useEffect, useState } from 'react'
import { Link, useNavigate, useSearch } from '@tanstack/react-router'
import { PatientFilterChip } from '../components/clinic'
import {
  useFollowUps,
  useUpdateFollowUp,
  FOLLOW_UP_KIND_LABELS,
  savedAndHeard,
  followUpRowKey,
  followUpOutcome,
  followUpOutcomeTone,
  type FollowUp,
} from '../hooks/useFollowUps'
import { PageHeader, Modal, Avatar, EmptyState, ErrorState, TableSkeleton, Pagination, Spinner, paginate, friendlyTime, sentenceCase, plainTime, usePageSize } from '../components/ui'
import { toast, errorText } from '../components/toast'
import { Icon } from '../components/Icon'
import { matchFollowUp } from '../lib/search'
import { backTarget, useListState, useScrollMemory, type From } from '../lib/backNav'

type Tab = 'pending' | 'done' | 'all'

const PRIORITY_PILL: Record<string, { label: string; cls: string }> = {
  urgent: { label: 'Urgent', cls: 'bad' },
  high: { label: 'High', cls: 'warn' },
  normal: { label: 'Normal', cls: 'mute' },
}
const PRIORITY_RANK: Record<string, number> = { urgent: 0, high: 1, normal: 2 }

/** All follow-ups raised by one call, shown as a single row. */
type CallGroup = {
  key: string
  items: FollowUp[]
  lead: FollowUp // newest item: supplies who / when / call link
  priority: string
  pending: FollowUp[]
}

function groupByCall(items: FollowUp[]): CallGroup[] {
  const map = new Map<string, FollowUp[]>()
  for (const t of items) {
    const key = followUpRowKey(t)
    const list = map.get(key)
    if (list) list.push(t)
    else map.set(key, [t])
  }
  return [...map.entries()].map(([key, list]) => {
    const priority = list.reduce((best, t) => ((PRIORITY_RANK[t.priority] ?? 2) < (PRIORITY_RANK[best] ?? 2) ? t.priority : best), 'normal')
    return { key, items: list, lead: list[0]!, priority, pending: list.filter((t) => t.status === 'pending') }
  })
}


/** One pill per kind of outcome in a call's follow-ups, with how many there are. */
function outcomeCounts(items: FollowUp[]) {
  const map = new Map<string, { label: string; tone: string; n: number }>()
  for (const i of items) {
    const label = followUpOutcome(i)
    const hit = map.get(label)
    if (hit) hit.n += 1
    else map.set(label, { label, tone: followUpOutcomeTone(i), n: 1 })
  }
  return [...map.values()]
}

/** "3 questions" (or "3 follow-ups" when the kinds are mixed); what to check is described in the details. */
function itemsSummary(items: FollowUp[]) {
  const n = items.length
  const allQuestions = items.every((i) => i.kind === 'unanswered_question')
  return allQuestions ? `${n} questions` : `${n} follow-ups`
}

/** Opened under a row: every follow-up from the call, one per line ("Question not answered : <the question>"). */
function FollowUpDetails({ items }: { items: FollowUp[] }) {
  const allQuestions = items.every((i) => i.kind === 'unanswered_question')
  return (
    <div className="appt-notes p-4">
      <span className="lbl mb-2 block">
        Follow-up details · {items.length} {allQuestions ? (items.length === 1 ? 'question' : 'questions') : items.length === 1 ? 'item' : 'items'} to check
      </span>
      <ol className="divide-y divide-line-soft">
        {items.map((i, idx) => {
          const meta = [
            i.doctor_requested && `Doctor: ${i.doctor_requested}`,
            i.preferred_time && `Preferred: ${plainTime(i.preferred_time)}`,
            i.follow_up_at && `Call back at: ${plainTime(i.follow_up_at)}`,
            i.completed_at && `Completed ${friendlyTime(i.completed_at, true)}`,
          ].filter(Boolean)
          return (
            <li key={i.id} className="flex gap-3 py-2.5 text-[13.5px] leading-snug">
              <span className="w-6 shrink-0 pt-0.5 text-right font-bold text-ink-muted">{idx + 1}.</span>
              <div className="min-w-0 flex-1">
                <div className="break-words">
                  <span className={`pill ${followUpOutcomeTone(i)} !whitespace-normal`}>{followUpOutcome(i)}</span>
                  <b className="mx-1.5 text-ink-muted">:</b>
                  <b className="text-ink">{sentenceCase(i.reason) || '—'}</b>
                </div>
                {meta.length > 0 && <small className="mt-1 block text-ink-muted">{meta.join(' · ')}</small>}
                {i.staff_notes && (
                  <small className="mt-0.5 block text-ink-soft">
                    <b>Remarks:</b> {i.staff_notes}
                  </small>
                )}
              </div>
            </li>
          )
        })}
      </ol>
    </div>
  )
}

export function FollowUpsPage() {
  // Tab, outcome filter and page: kept while a call or patient is open, so coming back shows the list as it was
  const search = useSearch({ from: '/follow-ups' }) as { patient?: number; q?: string; tab?: Tab; from?: From }
  const navigate = useNavigate()
  const { state: view, set, restored } = useListState('/follow-ups', {
    tab: (search.tab || 'pending') as Tab,
    kind: '',
    page: 1,
    // Clicking the red urgent banner shows only the urgent (emergency / distress) follow-ups
    urgentOnly: false,
    // One patient only (from a patient's page); Clear or a refresh shows everyone again
    patientId: (search.patient || null) as number | null,
    // Name, phone or call ID typed in the search box (or given by the Search page)
    q: search.q || '',
    // Opened from another page (Search, a patient): a back button returns there. Kept with the list (the URL
    // is cleaned below), so it is still there after looking at a call and coming back.
    from: search.from as From | undefined,
  })
  const { tab, kind, page, patientId, q, urgentOnly, from: cameFrom } = view
  const setPatientId = (v: number | null) => set('patientId', v)
  const setQ = (v: string) => {
    set('q', v)
    set('page', 1)
  }
  useEffect(() => {
    if (search.from) set('from', search.from)
    if (search.patient) {
      setPatientId(search.patient)
      set('tab', 'pending')
      set('kind', '')
      set('q', '')
    }
    if (search.q) {
      set('q', search.q)
      set('tab', search.tab || 'pending')
      set('kind', '')
      set('patientId', null)
      set('page', 1)
    }
    // Clean the URL so a refresh shows everyone
    if (search.patient || search.q || search.from) navigate({ to: '/follow-ups', search: {}, replace: true })
  }, [search.patient, search.q, search.tab, search.from]) // eslint-disable-line react-hooks/exhaustive-deps
  const setTab = (v: Tab) => set('tab', v)
  const setKind = (v: string) => set('kind', v)
  const setPage = (v: number) => set('page', v)
  const [pageSize, setPageSize] = usePageSize('follow-ups')
  const [closing, setClosing] = useState<FollowUp[] | null>(null)
  const [reopening, setReopening] = useState(false)
  // Rows whose Details are opened (like Appointment details on Appointments)
  const [expanded, setExpanded] = useState<Set<string>>(new Set())
  const toggleExpanded = (key: string) =>
    setExpanded((prev) => {
      const next = new Set(prev)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })
  const { data, isLoading, error, refetch } = useFollowUps()
  const update = useUpdateFollowUp()
  useScrollMemory('/follow-ups', restored, !!data)

  const all = (data || [])
    .filter((t) => (!kind || t.kind === kind) && (!patientId || t.patient_id === patientId) && matchFollowUp(t, q))
    .sort((a, b) => (a.created_at < b.created_at ? 1 : a.created_at > b.created_at ? -1 : 0))
  // One row per call. A call is "to call back" while any of its tasks is open, and "done" once all are finished,
  // so Follow up + Done = All.
  const allGroups = groupByCall(all)
  const pending = groupByCall(all.filter((t) => t.status === 'pending'))
  const finished = allGroups.filter((g) => g.pending.length === 0)
  const urgent = pending.filter((g) => g.priority === 'urgent').length
  const baseShown = tab === 'pending' ? pending : tab === 'done' ? finished : allGroups
  // The urgent filter only applies while there is an urgent banner (not on Done, not when none are left)
  const urgentActive = urgentOnly && urgent > 0 && tab !== 'done'
  const shown = urgentActive ? baseShown.filter((g) => g.priority === 'urgent' && g.pending.length > 0) : baseShown
  const paged = paginate(shown, page, setPage, pageSize)

  const reopen = async (items: FollowUp[]) => {
    setReopening(true)
    try {
      await Promise.all(items.map((t) => update.mutateAsync({ id: t.id, status: 'pending' })))
      toast.info('Moved back to the call-back list')
    } catch (e) {
      toast.error('Could not reopen', errorText(e, 'Please try again.'))
    } finally {
      setReopening(false)
    }
  }

  return (
    <div>
      <PageHeader
        title="Follow-ups"
        back={cameFrom ? backTarget(cameFrom, { to: '/follow-ups', label: 'Follow-ups' }) : undefined}
        subtitle={
          <div className="flex flex-wrap items-center gap-2">
            <div className="tabs">
              {(
                [
                  ['pending', 'Follow up', pending.length],
                  ['done', 'Done', finished.length],
                  ['all', 'All', allGroups.length],
                ] as const
              ).map(([k, l, n]) => (
                <button
                  key={k}
                  className={`tab ${tab === k ? 'on' : ''}`}
                  onClick={() => {
                    setTab(k)
                    setPage(1)
                  }}
                >
                  {l} <span className="c">{n}</span>
                </button>
              ))}
            </div>
            <select
              className="field !h-[34px] !w-auto font-bold"
              value={kind}
              onChange={(e) => {
                setKind(e.target.value)
                setPage(1)
              }}
              aria-label="Follow-up type"
            >
              <option value="">All follow-up types</option>
              {Object.entries(FOLLOW_UP_KIND_LABELS).map(([k, v]) => (
                <option key={k} value={k}>
                  {v}
                </option>
              ))}
            </select>
            <input
              className="field !h-[34px] !w-56"
              placeholder="Name, phone or SS-1125"
              value={q}
              onChange={(e) => setQ(e.target.value)}
              aria-label="Search follow-ups"
            />
          </div>
        }
      />

      {patientId && (
        <div className="mb-2.5">
          <PatientFilterChip
            name={(data || []).filter((t) => t.patient_id === patientId).map((t) => t.patient_saved_name || t.patient_name)[0] || 'this patient'}
            onClear={() => setPatientId(null)}
          />
        </div>
      )}

      {urgent > 0 && tab !== 'done' && (
        <button
          type="button"
          className="alertbox mb-3.5 w-full text-left !text-[13.5px] cursor-pointer"
          aria-pressed={urgentActive}
          title={urgentActive ? 'Show all follow-ups again' : 'Show only the urgent follow-ups'}
          onClick={() => {
            set('urgentOnly', !urgentActive)
            setPage(1)
          }}
        >
          <Icon name="alert" className="h-4 w-4 shrink-0" />
          <span className="flex-1">
            {urgent} urgent follow-up{urgent === 1 ? '' : 's'}: a caller described an emergency or distress. Call them first.
          </span>
          <span className="shrink-0 font-bold underline">{urgentActive ? 'Show all' : 'Show only these'}</span>
        </button>
      )}

      <div className="card">
        {isLoading ? (
          <TableSkeleton rows={7} />
        ) : error ? (
          <div className="p-4">
            <ErrorState text="Could not load follow-ups" onRetry={() => refetch()} />
          </div>
        ) : shown.length === 0 ? (
          <EmptyState icon="checkCircle" text={patientId ? 'No follow-ups for this patient here.' : tab === 'pending' ? 'Nobody is waiting for a call back.' : 'Nothing here yet.'} />
        ) : (
          <div className="scroll">
            <table className="t table-fixed w-full">
              <colgroup>
                <col style={{ width: '9%' }} />
                <col style={{ width: '20%' }} />
                <col style={{ width: '14%' }} />
                <col style={{ width: '27%' }} />
                <col style={{ width: '11%' }} />
                <col style={{ width: '19%' }} />
              </colgroup>
              <thead>
                <tr>
                  <th>Priority</th>
                  <th>Caller name</th>
                  <th>Requested on</th>
                  <th>Details</th>
                  <th>Caller ID</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {paged.pageItems.map((g) => {
                  const t = g.lead
                  const pr = PRIORITY_PILL[g.priority] || PRIORITY_PILL.normal!
                  const isUrgent = g.priority === 'urgent' && g.pending.length > 0
                  // The appointment this follow-up is about (confirm, cancel or a patient's reschedule): the button opens exactly that one
                  // (a finished row still points at its appointment, so Done can open it)
                  const apptItem = (g.pending.length ? g.pending : g.items).find((i) => i.appointment_id || i.kind === 'confirm_appointment' || i.kind === 'cancel_request')
                  const apptSearch = apptItem?.appointment_id
                    ? { open: apptItem.appointment_id, from: 'follow-ups' as const }
                    : apptItem?.call_log_id
                      ? { call: apptItem.call_log_id, from: 'follow-ups' as const }
                      : null
                  const { name, said } = savedAndHeard(t)
                  const label = name || 'Caller'
                  return (
                    <Fragment key={g.key}>
                    <tr className="h-[96px] align-middle" style={isUrgent ? { background: 'var(--bad-bg)' } : undefined}>
                      <td>
                        <span className={`pill ${pr.cls}`} style={{ width: 70, justifyContent: 'center' }}>
                          {pr.label}
                        </span>
                      </td>
                      <td>
                        <div className="who min-w-0 !items-start">
                          <Avatar name={label} size={32} />
                          <div className="min-w-0">
                            <b className={`person-name ${label.length > 22 ? 'long' : ''}`}>
                              {t.patient_id ? (
                                <Link to="/patients/$id" params={{ id: String(t.patient_id) }} search={{ from: 'follow-ups' }} className="text-ink hover:text-brand">
                                  {label}
                                </Link>
                              ) : (
                                label
                              )}
                            </b>
                            {said && <span className="said-as">Name said on the call: {said}</span>}
                            {t.phone_number ? (
                              <a href={`tel:${t.phone_number}`} className="block whitespace-nowrap text-[12.5px] font-bold text-brand">
                                {t.phone_number}
                              </a>
                            ) : (
                              <small>No number</small>
                            )}
                          </div>
                        </div>
                      </td>
                      <td className="text-[13px]">
                        <span className="block font-bold">{friendlyTime(t.created_at, true)}</span>
                      </td>
                      <td className="text-[13px] leading-relaxed text-ink-soft">
                        {g.items.length === 1 ? (
                          // One item: just its heading; the description is in the details below
                          <span className={`pill ${followUpOutcomeTone(g.items[0]!)} !whitespace-normal`}>{followUpOutcome(g.items[0]!)}</span>
                        ) : (
                          // Several: what kinds and how many; the items themselves are in the details below
                          <>
                            <div className="mb-1 flex flex-wrap gap-1">
                              {outcomeCounts(g.items).map(({ label, tone, n }) => (
                                <span key={label} className={`pill ${tone} !whitespace-normal`}>
                                  {label} <b className="ml-1">× {n}</b>
                                </span>
                              ))}
                            </div>
                            <span className="block font-semibold text-ink">{itemsSummary(g.items)}</span>
                          </>
                        )}
                        <button
                          type="button"
                          className="mt-1.5 block text-left text-[12px] font-bold text-brand hover:underline"
                          onClick={() => toggleExpanded(g.key)}
                          aria-expanded={expanded.has(g.key)}
                        >
                          {expanded.has(g.key) ? '▴ Hide follow-up details' : `▾ Follow-up details${g.items.length > 1 ? ` (${g.items.length})` : ''}`}
                        </button>
                      </td>
                      <td>
                        {t.call_ref && t.call_log_id ? (
                          <Link
                            to="/calls/$id"
                            params={{ id: String(t.call_log_id) }}
                            search={{ from: 'follow-ups' }}
                            className="btn sm callref whitespace-nowrap"
                            title="Open the call: transcript and recording"
                          >
                            {t.call_ref} →
                          </Link>
                        ) : g.items.some((i) => i.appointment_source === 'web_chat') ? (
                          <span className="pill info whitespace-nowrap" title="Requested through the chat on the login page, not on a call">Online booking</span>
                        ) : (
                          <small className="text-ink-muted">—</small>
                        )}
                      </td>
                      <td>
                        <div className="row-acts">
                          {apptSearch && g.pending.length > 0 && (
                            <Link to="/appointments" search={apptSearch} className="btn sm p" title="Open this patient's appointment: confirm, reschedule or cancel it there">
                              View appointment
                            </Link>
                          )}
                          {g.pending.length > 0 && (
                            <button
                              className={`btn sm ${apptSearch ? '' : 'p'}`}
                              onClick={() => setClosing(g.pending)}
                              title="You called them back: add a remark and close the follow-up"
                            >
                              <Icon name="check" className="h-3.5 w-3.5" /> Mark as done
                            </button>
                          )}
                          {g.pending.length === 0 && (
                            <>
                              {/* Done opens the details: the appointment when there is one, otherwise the call */}
                              {apptSearch ? (
                                <Link to="/appointments" search={apptSearch} className="pill ok dotted hover:underline" title="Open the appointment details">
                                  {t.status === 'cancelled' ? 'Closed' : 'Done'} →
                                </Link>
                              ) : t.call_log_id ? (
                                <Link
                                  to="/calls/$id"
                                  params={{ id: String(t.call_log_id) }}
                                  search={{ from: 'follow-ups' }}
                                  className="pill ok dotted hover:underline"
                                  title="Open the call details: summary, transcript and recording"
                                >
                                  {t.status === 'cancelled' ? 'Closed' : 'Done'} →
                                </Link>
                              ) : (
                                <span className="pill ok dotted">{t.status === 'cancelled' ? 'Closed' : 'Done'}</span>
                              )}
                              <button className="btn sm" disabled={reopening} onClick={() => reopen(g.items)}>
                                Reopen
                              </button>
                            </>
                          )}
                        </div>
                      </td>
                    </tr>
                    {expanded.has(g.key) && (
                      <tr className="appt-notes-row">
                        <td colSpan={6}>
                          <FollowUpDetails items={g.items} />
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
        {!isLoading && <Pagination paged={paged} noun="follow-ups" pageSize={pageSize} onPageSizeChange={setPageSize} />}
      </div>

      {closing && <CloseModal tasks={closing} onClose={() => setClosing(null)} />}
    </div>
  )
}

function CloseModal({ tasks, onClose }: { tasks: FollowUp[]; onClose: () => void }) {
  const update = useUpdateFollowUp()
  const task = tasks[0]!
  const [notes, setNotes] = useState(tasks.map((t) => t.staff_notes).find(Boolean) || '')
  const [saving, setSaving] = useState(false)
  const reasons = tasks.map((t) => t.reason).filter(Boolean)
  const valid = notes.trim().length >= 3
  const finish = async () => {
    if (!valid) return
    setSaving(true)
    try {
      await Promise.all(tasks.map((t) => update.mutateAsync({ id: t.id, status: 'done', staff_notes: notes.trim() })))
      toast.success('Marked as done', savedAndHeard(task).name || '')
      onClose()
    } catch (e) {
      toast.error('Could not save', errorText(e, 'Please try again.'))
    } finally {
      setSaving(false)
    }
  }
  return (
    <Modal open onClose={onClose} title="Mark as done" subtitle={`${savedAndHeard(task).name || 'Caller'} · ${task.phone_number || 'no number'}`}>
      {reasons.length > 0 && (
        <div className="mb-3 text-[13.5px]">
          <span className="lbl block">They needed</span>
          {reasons.length === 1 ? (
            reasons[0]
          ) : (
            <ul className="list-disc pl-5">
              {reasons.map((r, i) => (
                <li key={i}>{r}</li>
              ))}
            </ul>
          )}
        </div>
      )}
      {tasks.some((t) => t.kind === 'confirm_appointment') && (
        <p className="warnbox mb-3 text-[13px]">This only closes the follow-up. To confirm the visit, use View appointment and press Confirm there (that closes this follow-up too).</p>
      )}
      {tasks.some((t) => t.kind === 'cancel_request') && (
        <p className="warnbox mb-3 text-[13px]">
          This only closes the follow-up: the appointment is not cancelled. To cancel it, use View appointment and press Confirm cancel there (that closes this follow-up too).
        </p>
      )}
      <label className="block">
        <span className="lbl mb-1.5 block">Remarks</span>
        <textarea
          className="field !h-24 py-2"
          value={notes}
          onChange={(e) => setNotes(e.target.value)}
          placeholder="What happened? e.g. Called back, explained the timings. Or: test call, nothing needed."
          autoFocus
          onKeyDown={(e) => {
            if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) void finish()
          }}
        />
        {!valid && <small className="mt-1 block text-ink-muted">Write a short remark so the team knows what was done.</small>}
      </label>
      <div className="mt-4 flex justify-end gap-2">
        <button className="btn" onClick={onClose}>
          Back
        </button>
        <button className="btn p" disabled={saving || !valid} onClick={() => void finish()}>
          {saving && <Spinner />} Mark as done
        </button>
      </div>
    </Modal>
  )
}
