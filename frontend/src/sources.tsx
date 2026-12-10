import { useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Upload, Play, BookmarkPlus, Trash2, ExternalLink, FileSpreadsheet } from 'lucide-react'
import { api, json, safeUrl } from './api'
import { Badge, Button, Empty, Loading } from './ui'

export type PreviewRow = {
  row_index: number
  company_name: string
  company_type: string | null
  locations: string[]
  notes: string | null
  careers_url: string | null
  direct_job_url: string | null
  ats_provider: string | null
  ats_board_token: string | null
  recruiter_info: Record<string, string>
  confidence: 'high' | 'medium' | 'low'
  duplicate: boolean
  existing_watchlist_id: number | null
  excluded: boolean
  errors: string[]
  warnings: string[]
  provenance: Record<string, unknown>
}

export type ImportPreview = {
  filename: string
  file_hash: string
  format: 'xlsx' | 'csv'
  sheets_scanned: string[]
  rows: PreviewRow[]
  errors: string[]
  warnings: string[]
}

export type WatchlistItem = {
  id: number
  company_name: string
  company_type: string | null
  locations: string[]
  notes: string | null
  careers_url: string | null
  direct_job_url: string | null
  ats_provider: string | null
  ats_board_token: string | null
  active: boolean
  last_checked_at: string | null
}

export type DiscoveredVacancy = {
  id: string
  watchlist_id: number | null
  company_name: string
  title: string
  location: string | null
  description: string
  application_url: string | null
  source_url: string | null
  source_kind: string
  vacancy_status: string
  evidence: string[]
  eligibility: string
  disposition: string
  score: number | null
  band: string | null
  duplicate_of_job_id: number | null
  already_tracked: boolean
}

export type DiscoveryRun = {
  id: number
  status: string
  progress: { total: number; completed: number; failed: number; current_company: string | null }
  results: { vacancies: DiscoveredVacancy[]; company_statuses: { watchlist_id: number; company_name: string; status: string; found_count: number; notes: string[] }[] }
  error_summary: string | null
}

export type ImportHistoryItem = {
  id: number
  filename: string
  format: string
  row_count: number
  created_at: string
  summary: { inserted?: number; updated?: number }
}

export function SourcesPage() {
  const qc = useQueryClient()
  const [preview, setPreview] = useState<ImportPreview | null>(null)
  const [uploadError, setUploadError] = useState<string | null>(null)
  const [runId, setRunId] = useState<number | null>(null)
  const [includeFreehire, setIncludeFreehire] = useState(false)
  const [eligFilter, setEligFilter] = useState<string>('ALL')
  const [statusFilter, setStatusFilter] = useState<string>('ALL')
  const [queryFilter, setQueryFilter] = useState('')
  const [trackedIds, setTrackedIds] = useState<Record<string, boolean>>({})
  const [message, setMessage] = useState<string | null>(null)

  const watchlist = useQuery({
    queryKey: ['sources-watchlist'],
    queryFn: ({ signal }) => api<WatchlistItem[]>('/sources/watchlist', { signal }),
  })
  const history = useQuery({
    queryKey: ['sources-history'],
    queryFn: ({ signal }) => api<ImportHistoryItem[]>('/sources/history', { signal }),
  })
  const activeRun = useQuery({
    queryKey: ['sources-run', runId],
    queryFn: ({ signal }) => api<DiscoveryRun>(`/sources/discover/${runId}`, { signal }),
    enabled: runId !== null,
    refetchInterval: (q) => (q.state.data?.status === 'running' ? 1500 : false),
  })

  useEffect(() => {
    if (activeRun.data && activeRun.data.status !== 'running') {
      void qc.invalidateQueries({ queryKey: ['sources-watchlist'] })
    }
  }, [activeRun.data, qc])

  const previewMutation = useMutation({
    mutationFn: async (file: File) => {
      const form = new FormData()
      form.append('file', file)
      return api<ImportPreview>('/sources/preview', { method: 'POST', body: form })
    },
    onSuccess: (data) => {
      setUploadError(null)
      setPreview(data)
    },
    onError: (err: Error) => setUploadError(err.message),
  })

  const commitMutation = useMutation({
    mutationFn: (payload: ImportPreview) =>
      api<{ import_id: number; inserted: number; updated: number }>('/sources/import', json('POST', {
        filename: payload.filename,
        file_hash: payload.file_hash,
        format: payload.format,
        rows: payload.rows,
      })),
    onSuccess: (res) => {
      setMessage(`Imported ${res.inserted} new and updated ${res.updated} existing companies.`)
      setPreview(null)
      void qc.invalidateQueries({ queryKey: ['sources-watchlist'] })
      void qc.invalidateQueries({ queryKey: ['sources-history'] })
    },
  })

  const toggleMutation = useMutation({
    mutationFn: ({ id, active }: { id: number; active: boolean }) =>
      api<WatchlistItem>(`/sources/watchlist/${id}`, json('PATCH', { active })),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['sources-watchlist'] }),
  })

  const deleteMutation = useMutation({
    mutationFn: (id: number) => api(`/sources/watchlist/${id}`, json('DELETE')),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['sources-watchlist'] }),
  })

  const discoverMutation = useMutation({
    mutationFn: () => api<DiscoveryRun>('/sources/discover', json('POST', { include_freehire: includeFreehire })),
    onSuccess: (run) => {
      setRunId(run.id)
      setMessage(null)
    },
  })

  const trackMutation = useMutation({
    mutationFn: (v: DiscoveredVacancy) =>
      api<{ job_id: number }>('/sources/track', json('POST', {
        company_name: v.company_name,
        title: v.title,
        location: v.location,
        description: v.description,
        application_url: v.application_url,
        source_url: v.source_url,
        source_kind: v.source_kind,
        vacancy_status: v.vacancy_status,
      })),
    onSuccess: (_res, v) => {
      setTrackedIds((prev) => ({ ...prev, [v.id]: true }))
      setMessage(`Saved "${v.title}" at ${v.company_name} to Application Tracker.`)
      void qc.invalidateQueries({ queryKey: ['tracker'] })
    },
  })

  const updatePreviewRow = (idx: number, patch: Partial<PreviewRow>) => {
    if (!preview) return
    setPreview({
      ...preview,
      rows: preview.rows.map((r, i) => (i === idx ? { ...r, ...patch } : r)),
    })
  }

  const vacancies = (activeRun.data?.results?.vacancies || []).filter((v) => {
    if (eligFilter !== 'ALL' && v.eligibility !== eligFilter) return false
    if (statusFilter !== 'ALL' && v.vacancy_status !== statusFilter) return false
    if (queryFilter.trim()) {
      const q = queryFilter.trim().toLowerCase()
      if (!v.title.toLowerCase().includes(q) && !v.company_name.toLowerCase().includes(q)) return false
    }
    return true
  })

  return (
    <div className="stack">
      <section className="panel">
        <div className="panel-head">
          <div>
            <h2>Smart Job Source Importer</h2>
            <p className="muted">Upload .xlsx or .csv company lists, review extracted careers links, and discover verified openings.</p>
          </div>
          <label className="btn primary" style={{ cursor: 'pointer' }}>
            <Upload size={16} /> Upload XLSX / CSV
            <input
              type="file"
              accept=".xlsx,.csv"
              hidden
              onChange={(e) => {
                const f = e.target.files?.[0]
                if (f) previewMutation.mutate(f)
                e.currentTarget.value = ''
              }}
            />
          </label>
        </div>
        {uploadError && <p className="error-text">{uploadError}</p>}
        {message && <p className="muted">{message}</p>}
        {previewMutation.isPending && <Loading />}

        {preview && (
          <div className="stack" style={{ marginTop: 12 }}>
            <div className="panel-head">
              <strong>
                <FileSpreadsheet size={16} /> Preview: {preview.filename} ({preview.rows.length} rows)
              </strong>
              <div className="row-actions">
                <Button kind="ghost" onClick={() => setPreview(null)}>Cancel</Button>
                <Button kind="primary" disabled={commitMutation.isPending} onClick={() => commitMutation.mutate(preview)}>
                  Import Selected ({preview.rows.filter((r) => !r.excluded).length})
                </Button>
              </div>
            </div>
            {preview.warnings.length > 0 && <p className="muted">{preview.warnings.join(' · ')}</p>}
            <div style={{ overflowX: 'auto' }}>
              <table className="table">
                <thead>
                  <tr>
                    <th>Include</th>
                    <th>Company</th>
                    <th>Official Careers URL</th>
                    <th>ATS</th>
                    <th>Confidence</th>
                    <th>Status</th>
                  </tr>
                </thead>
                <tbody>
                  {preview.rows.map((row, idx) => (
                    <tr key={row.row_index}>
                      <td>
                        <input
                          type="checkbox"
                          aria-label={`Include ${row.company_name}`}
                          checked={!row.excluded}
                          onChange={(e) => updatePreviewRow(idx, { excluded: !e.target.checked })}
                        />
                      </td>
                      <td>
                        <input
                          aria-label={`Company ${row.row_index}`}
                          value={row.company_name}
                          onChange={(e) => updatePreviewRow(idx, { company_name: e.target.value })}
                        />
                      </td>
                      <td>
                        <input
                          aria-label={`Careers URL ${row.row_index}`}
                          value={row.careers_url || ''}
                          onChange={(e) => updatePreviewRow(idx, { careers_url: e.target.value || null })}
                        />
                      </td>
                      <td>{row.ats_provider || '—'}</td>
                      <td><Badge value={row.confidence} /></td>
                      <td>
                        {row.duplicate && <Badge value="duplicate" />}
                        {row.errors.length > 0 && <span className="error-text">{row.errors.join(', ')}</span>}
                        {row.warnings.length > 0 && <span className="muted">{row.warnings.join(', ')}</span>}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}
      </section>

      <section className="panel">
        <div className="panel-head">
          <div>
            <h3>Company Watchlist ({watchlist.data?.length || 0})</h3>
            <p className="muted">HiringAnt remains manual-only and excluded from watchlist discovery.</p>
          </div>
          <div className="row-actions">
            <label style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              <input type="checkbox" checked={includeFreehire} onChange={(e) => setIncludeFreehire(e.target.checked)} />
              Include Freehire MCP
            </label>
            <Button
              kind="primary"
              disabled={discoverMutation.isPending || !watchlist.data?.some((w) => w.active)}
              onClick={() => discoverMutation.mutate()}
            >
              <Play size={15} /> Discover Active Jobs
            </Button>
          </div>
        </div>
        {watchlist.isLoading ? <Loading /> : !watchlist.data?.length ? (
          <Empty title="No companies in watchlist">Upload an XLSX or CSV file above to build your watchlist.</Empty>
        ) : (
          <div style={{ overflowX: 'auto' }}>
            <table className="table">
              <thead>
                <tr>
                  <th>Active</th>
                  <th>Company</th>
                  <th>Locations</th>
                  <th>ATS / Portal</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {watchlist.data.map((item) => {
                  const href = safeUrl(item.careers_url)
                  return (
                    <tr key={item.id}>
                      <td>
                        <input
                          type="checkbox"
                          aria-label={`Toggle ${item.company_name}`}
                          checked={item.active}
                          onChange={(e) => toggleMutation.mutate({ id: item.id, active: e.target.checked })}
                        />
                      </td>
                      <td><strong>{item.company_name}</strong>{item.company_type ? <div className="muted">{item.company_type}</div> : null}</td>
                      <td>{item.locations.join(', ') || '—'}</td>
                      <td>
                        {item.ats_provider ? <Badge value={item.ats_provider} /> : null}{' '}
                        {href ? <a href={href} target="_blank" rel="noreferrer">Careers <ExternalLink size={12} /></a> : 'No URL'}
                      </td>
                      <td>
                        <Button kind="ghost" aria-label={`Delete ${item.company_name}`} onClick={() => deleteMutation.mutate(item.id)}>
                          <Trash2 size={15} />
                        </Button>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {activeRun.data && (
        <section className="panel">
          <div className="panel-head">
            <div>
              <h3>Discovery Results <Badge value={activeRun.data.status} /></h3>
              <p className="muted">
                Progress: {activeRun.data.progress.completed}/{activeRun.data.progress.total} completed
                {activeRun.data.progress.failed > 0 ? ` · ${activeRun.data.progress.failed} failed` : ''}
              </p>
            </div>
            <div className="row-actions">
              <input placeholder="Filter title or company" value={queryFilter} onChange={(e) => setQueryFilter(e.target.value)} />
              <select aria-label="Eligibility filter" value={eligFilter} onChange={(e) => setEligFilter(e.target.value)}>
                <option value="ALL">All eligibility</option>
                <option value="ELIGIBLE">ELIGIBLE</option>
                <option value="NEEDS_REVIEW">NEEDS_REVIEW</option>
                <option value="INELIGIBLE">INELIGIBLE</option>
              </select>
              <select aria-label="Vacancy filter" value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)}>
                <option value="ALL">All vacancy states</option>
                <option value="verified_active">Verified active</option>
                <option value="unverified">Unverified</option>
                <option value="closed">Closed</option>
                <option value="inaccessible">Inaccessible</option>
              </select>
            </div>
          </div>

          {vacancies.length === 0 ? (
            <Empty title="No matching vacancies found">Adjust filters or check company portal statuses.</Empty>
          ) : (
            <div className="stack">
              {vacancies.map((v) => {
                const url = safeUrl(v.application_url || v.source_url)
                const isTracked = v.already_tracked || trackedIds[v.id]
                return (
                  <div key={v.id} className="panel" style={{ padding: 12 }}>
                    <div className="panel-head">
                      <div>
                        <strong>{v.title}</strong> · {v.company_name}
                        <div className="muted">{v.location || 'Location unspecified'} · {v.source_kind}</div>
                      </div>
                      <div className="row-actions">
                        <Badge value={v.eligibility} />
                        <Badge value={v.vacancy_status} />
                        {v.score !== null && <Badge value={`${v.score}%`} />}
                        {v.duplicate_of_job_id && <Badge value="in_catalog" />}
                        {url && <a className="btn ghost" href={url} target="_blank" rel="noreferrer">Open <ExternalLink size={14} /></a>}
                        <Button
                          kind="primary"
                          disabled={isTracked || trackMutation.isPending}
                          onClick={() => trackMutation.mutate(v)}
                        >
                          <BookmarkPlus size={14} /> {isTracked ? 'Tracked' : 'Save to Tracker'}
                        </Button>
                      </div>
                    </div>
                  </div>
                )
              })}
            </div>
          )}
        </section>
      )}

      {history.data && history.data.length > 0 && (
        <section className="panel">
          <h3>Import History</h3>
          <table className="table">
            <thead>
              <tr><th>File</th><th>Format</th><th>Rows</th><th>Inserted / Updated</th><th>Imported At</th></tr>
            </thead>
            <tbody>
              {history.data.map((h) => (
                <tr key={h.id}>
                  <td>{h.filename}</td>
                  <td>{h.format}</td>
                  <td>{h.row_count}</td>
                  <td>{h.summary.inserted ?? 0} / {h.summary.updated ?? 0}</td>
                  <td>{h.created_at}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}
    </div>
  )
}
