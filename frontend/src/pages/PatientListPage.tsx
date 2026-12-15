import { useEffect, useRef, useState } from 'react'
import { Link, useNavigate, useSearch } from '@tanstack/react-router'
import { usePatients } from '../hooks/usePatients'
import { INTENT_LABELS, LANGUAGE_LABELS } from '../hooks/useCalls'
import { PageHeader, EmptyState, ErrorState, TableSkeleton, Pagination, paginate, friendlyTime, usePageSize } from '../components/ui'
import { PatientFormModal } from '../components/PatientForm'
import { Icon } from '../components/Icon'
import { backTarget, useListState, useScrollMemory, type From } from '../lib/backNav'

export function PatientListPage() {
  const navigate = useNavigate()
  const search = useSearch({ strict: false }) as { q?: string; from?: From }
  // Search and page: kept while a patient is open, so "All patients" brings the list back as it was.
  // from: opened from another page (Search); a back button returns there, also after opening a patient.
  const { state: view, set, restored } = useListState('/patients', { q: search.q || '', page: 1, from: search.from as From | undefined })
  const { q, page, from: cameFrom } = view
  useEffect(() => {
    if (search.q) set('q', search.q)
    if (search.from) set('from', search.from)
    // Clean the URL so a refresh shows everyone
    if (search.q || search.from) navigate({ to: '/patients', search: {}, replace: true })
  }, [search.q, search.from]) // eslint-disable-line react-hooks/exhaustive-deps
  const setQ = (v: string) => set('q', v)
  const setPage = (v: number) => set('page', v)
  const [pageSize, setPageSize] = usePageSize('patients')
  const [term, setTerm] = useState(q.trim())
  const lastQ = useRef(q)
  const [adding, setAdding] = useState(false)

  useEffect(() => {
    if (lastQ.current === q) return
    lastQ.current = q
    const t = window.setTimeout(() => {
      setTerm(q.trim())
      setPage(1)
    }, 300)
    return () => window.clearTimeout(t)
  }, [q])

  const { data, isLoading, error, refetch } = usePatients(term)
  useScrollMemory('/patients', restored, !!data)
  const list = data || []
  const paged = paginate(list, page, setPage, pageSize)

  return (
    <div>
      <PageHeader
        title="Patients"
        back={cameFrom ? backTarget(cameFrom, { to: '/patients', label: 'All patients' }) : undefined}
        subtitle={cameFrom ? undefined : 'Everyone who has called the clinic and given their name, plus anyone staff added'}
        actions={
          <>
            <input className="field !h-[34px] !w-60" placeholder="Name, phone or MRN-1001" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search patients" />
            <button className="btn p" onClick={() => setAdding(true)}>
              <Icon name="plus" className="h-4 w-4" /> Add patient
            </button>
          </>
        }
      />

      <div className="card">
        {isLoading ? (
          <TableSkeleton rows={8} />
        ) : error ? (
          <div className="p-4">
            <ErrorState text="Could not load patients" onRetry={() => refetch()} />
          </div>
        ) : list.length === 0 ? (
          <EmptyState icon="users" text={term ? `No patient matches “${term}”.` : 'No patients yet. Callers appear here after their first call.'} />
        ) : (
          <div className="scroll">
            <table className="t patients-table">
              <thead>
                <tr>
                  <th>MRN</th>
                  <th>Name</th>
                  <th>Mobile</th>
                  <th>Gender</th>
                  <th>Age</th>
                  <th title="Saved language">Lang</th>
                  <th>Calls</th>
                  <th>Last call</th>
                  <th title="Pending or confirmed appointments">Open appointments</th>
                  <th>More details</th>
                </tr>
              </thead>
              <tbody>
                {paged.pageItems.map((p) => (
                  <tr key={p.id}>
                    <td>{p.patient_code ? <span className="mrn-chip">{p.patient_code}</span> : '—'}</td>
                    <td>
                      <Link to="/patients/$id" params={{ id: String(p.id) }} search={{ from: 'patients' }} className="patient-name" title={`Open ${p.name}`}>
                        {p.name}
                      </Link>
                    </td>
                    <td>
                      {p.phone_number ? (
                        <a href={`tel:${p.phone_number}`} className="patient-phone" title={`Call ${p.phone_number}`}>
                          {p.phone_number}
                        </a>
                      ) : (
                        '—'
                      )}
                    </td>
                    <td>{p.gender === 'male' ? 'Male' : p.gender === 'female' ? 'Female' : '—'}</td>
                    <td>{p.age != null ? p.age : '—'}</td>
                    <td>
                      <LanguageTag code={p.preferred_language} />
                    </td>
                    <td className="font-bold">{p.call_count}</td>
                    <td className="whitespace-nowrap">
                      {p.last_call_at ? friendlyTime(p.last_call_at, true) : '—'}
                      {p.last_call_intent && <small className="block text-ink-muted">{INTENT_LABELS[p.last_call_intent] || p.last_call_intent}</small>}
                    </td>
                    <td>
                      {p.open_appointments ? (
                        // Opens the patient with the timeline showing only their open appointments
                        <Link
                          to="/patients/$id"
                          params={{ id: String(p.id) }}
                          search={{ from: 'patients', show: 'open-appointments' }}
                          className="appt-count"
                          title={`Show ${p.name}'s ${p.open_appointments} open appointment${p.open_appointments === 1 ? '' : 's'}`}
                        >
                          {p.open_appointments}
                        </Link>
                      ) : (
                        '—'
                      )}
                    </td>
                    <td>
                      <Link to="/patients/$id" params={{ id: String(p.id) }} search={{ from: 'patients' }} className="btn !px-5">
                        View
                        <Icon name="chevronRight" className="h-4 w-4" />
                      </Link>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {!isLoading && <Pagination paged={paged} noun="patients" pageSize={pageSize} onPageSizeChange={setPageSize} />}
      </div>

      {adding && <PatientFormModal open onClose={() => setAdding(false)} onSaved={(p) => navigate({ to: '/patients/$id', params: { id: String(p.id) } })} />}
    </div>
  )
}

/** The language as one short letter in its own script (తె, हि, EN); the full name shows on hover. */
const LANGUAGE_SHORT: Record<string, string> = { te: 'తె', hi: 'हि', en: 'EN' }

function LanguageTag({ code }: { code: string | null | undefined }) {
  if (!code) return <span className="text-ink-muted">—</span>
  const name = LANGUAGE_LABELS[code] || code
  return (
    <span className={`lang-tag ${code}`} title={name} aria-label={name}>
      {LANGUAGE_SHORT[code] || code.toUpperCase()}
    </span>
  )
}
