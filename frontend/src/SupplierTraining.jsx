import React, { useEffect, useMemo, useState } from 'react'
import './SupplierTraining.css'

const MAX_FILE_BYTES = 25 * 1024 * 1024
const FIELD_DEFINITIONS = [
  { field: 'article_description', label: 'Product description', required: true, aliases: ['articledescription', 'description', 'itemname', 'productdescription', 'productname', 'particulars'] },
  { field: 'quantity', label: 'Quantity', required: true, aliases: ['orderquantity', 'quantity', 'qty', 'ordqty', 'orderqty', 'poqty'] },
  { field: 'article_code', label: 'Item code', aliases: ['articlecode', 'itemcode', 'productcode', 'sku', 'barcode', 'ean'] },
  { field: 'uom', label: 'Unit of measure', aliases: ['uom', 'unitofmeasure', 'unit'] },
  { field: 'purchase_price', label: 'Purchase price', aliases: ['purchaseprice', 'tradeprice', 'unitprice', 'rate', 'tp'] },
  { field: 'unit_vat', label: 'Unit VAT', aliases: ['unitvat', 'vatperunit'] },
  { field: 'net_price', label: 'Net price', aliases: ['netprice'] },
  { field: 'mrp', label: 'MRP', aliases: ['mrp', 'retailprice'] },
  { field: 'total_vat', label: 'Total VAT', aliases: ['totalvat', 'vatvalue'] },
  { field: 'total_amount', label: 'Line total', aliases: ['netamount', 'totalamount', 'linetotal', 'amount'] },
]

const normalizeColumn = (value) => value.toLowerCase().replace(/[^a-z0-9]/g, '')

const suggestedMappings = (columns) => Object.fromEntries(
  FIELD_DEFINITIONS.map(({ field, aliases }) => [
    field,
    columns.find((column) => aliases.includes(normalizeColumn(column))) || '',
  ]),
)

const formatDate = (value) => {
  if (!value) return '—'
  const date = new Date(value)
  return Number.isNaN(date.getTime())
    ? '—'
    : new Intl.DateTimeFormat(undefined, { dateStyle: 'medium' }).format(date)
}

function SupplierTraining({ apiRequest, initialFile, onInitialFileConsumed, isAndroid = false }) {
  const [page, setPage] = useState('register')
  const [queueStatus, setQueueStatus] = useState('pending')
  const [trainingFile, setTrainingFile] = useState(null)
  const [isDragging, setIsDragging] = useState(false)
  const [isTraining, setIsTraining] = useState(false)
  const [isLoadingRegistry, setIsLoadingRegistry] = useState(false)
  const [registry, setRegistry] = useState(null)
  const [error, setError] = useState('')
  const [success, setSuccess] = useState('')
  const [retrainingSupplier, setRetrainingSupplier] = useState(null)
  const [editingSupplier, setEditingSupplier] = useState(null)
  const [editingName, setEditingName] = useState('')
  const [editingMappings, setEditingMappings] = useState({})
  const [cloningSupplier, setCloningSupplier] = useState(null)
  const [cloningName, setCloningName] = useState('')

  const selectFile = (file) => {
    setError('')
    setSuccess('')
    if (!file) return
    if (!file.name.toLowerCase().endsWith('.pdf') || (file.type && file.type !== 'application/pdf')) {
      setTrainingFile(null)
      setError('Choose a PDF file for supplier training.')
      return
    }
    if (file.size > MAX_FILE_BYTES) {
      setTrainingFile(null)
      setError('Supplier training accepts PDFs up to 25 MB.')
      return
    }
    setTrainingFile(file)
  }

  useEffect(() => {
    if (!initialFile) return
    selectFile(initialFile)
    onInitialFileConsumed?.()
  }, [initialFile, onInitialFileConsumed])

  const loadRegistry = async () => {
    setIsLoadingRegistry(true)
    setError('')
    try {
      const response = await apiRequest('/intelligence/registry')
      const payload = await response.json()
      if (!response.ok) throw new Error(payload.detail || 'Could not load the supplier registry.')
      setRegistry(payload)
    } catch (loadError) {
      setError(loadError.message || 'Could not load the supplier registry.')
    } finally {
      setIsLoadingRegistry(false)
    }
  }

  useEffect(() => {
    void loadRegistry()
  }, [])

  const changeTrainingPage = (nextPage) => {
    setPage(nextPage)
    setError('')
  }

  useEffect(() => {
    if (page !== 'register') void loadRegistry()
  }, [page])

  useEffect(() => {
    if (page === 'register') return undefined
    const refresh = window.setInterval(() => void loadRegistry(), 15000)
    return () => window.clearInterval(refresh)
  }, [page])

  const trainSupplierFromFile = async () => {
    if (!trainingFile) {
      setError('Choose a PDF before starting automatic supplier training.')
      return
    }
    setIsTraining(true)
    setError('')
    setSuccess('')
    try {
      const trainingPath = retrainingSupplier
        ? `/intelligence/training/analyze?supplier_id=${encodeURIComponent(retrainingSupplier.id)}`
        : '/intelligence/training/analyze'
      const response = await apiRequest(trainingPath, {
        method: 'POST',
        files: [trainingFile],
      })
      const analysis = await response.json()
      if (!response.ok) throw new Error(analysis.detail || 'Could not analyze this training PDF.')
      if (!analysis.learning?.fingerprintId) {
        throw new Error('Analysis completed without a trainable supplier fingerprint. Try another PDF sample.')
      }
      const columnMappings = suggestedMappings(analysis.fingerprint?.columnNames || [])
      const missingFields = FIELD_DEFINITIONS
        .filter(({ field, required }) => required && !columnMappings[field])
        .map(({ label }) => label.toLowerCase())
      if (missingFields.length) {
        throw new Error(
          `Could not identify ${missingFields.join(' and ')} headers automatically. No template was activated. Upload a text-readable purchase order with clear product-table headers.`,
        )
      }

      const matchedSupplier = analysis.learning.status === 'registered_match'
        ? analysis.learning.supplier
        : null
      const supplierName = retrainingSupplier?.supplierName
        || matchedSupplier?.supplierName
        || analysis.fingerprint?.suggestedName
        || analysis.supplier?.supplier
        || trainingFile.name.replace(/\.pdf$/i, '').replace(/[_-]+/g, ' ').trim()
      const supplierId = retrainingSupplier?.id || matchedSupplier?.id
      const registrationResponse = await apiRequest('/intelligence/registry/register', {
        method: 'POST',
        body: {
          candidateFingerprintId: analysis.learning.fingerprintId,
          supplierName,
          supplierId,
          columnMappings: Object.fromEntries(
            Object.entries(columnMappings).filter(([, column]) => Boolean(column)),
          ),
        },
      })
      const payload = await registrationResponse.json()
      if (!registrationResponse.ok) throw new Error(payload.detail || 'Could not register this supplier template.')
      setSuccess(payload.enabled
        ? `${payload.supplierName} is active for matching as version ${payload.parserVersion}.`
        : `${payload.supplierName} was updated as version ${payload.parserVersion} and remains disabled.`)
      setRetrainingSupplier(null)
      setTrainingFile(null)
      await loadRegistry()
      setPage('registry')
    } catch (trainingError) {
      setError(trainingError.message || 'Could not automatically register this supplier.')
    } finally {
      setIsTraining(false)
    }
  }

  const suppliers = useMemo(() => registry?.suppliers || [], [registry])
  const candidates = useMemo(() => registry?.candidates || [], [registry])
  const trainingQueue = useMemo(() => registry?.trainingQueue || [], [registry])
  const visibleQueue = useMemo(
    () => trainingQueue.filter((item) => item.status === queueStatus),
    [trainingQueue, queueStatus],
  )
  const registryHealthStatus = registry?.health?.status

  const updateSupplier = async (supplierId, path, options = {}) => {
    setError('')
    try {
      const response = await apiRequest(`/intelligence/registry/suppliers/${supplierId}${path}`, options)
      const payload = response.status === 204 ? {} : await response.json()
      if (!response.ok) throw new Error(payload.detail || 'Could not update the supplier registry.')
      await loadRegistry()
      return payload
    } catch (actionError) {
      setError(actionError.message || 'Could not update the supplier registry.')
      return null
    }
  }

  const startEditingSupplier = (supplier) => {
    setEditingSupplier(supplier)
    setEditingName(supplier.supplierName)
    setEditingMappings(supplier.columnMappings)
    setError('')
  }

  const saveSupplierEdits = async (event) => {
    event.preventDefault()
    if (!editingSupplier) return
    const updated = await updateSupplier(editingSupplier.id, '', {
      method: 'PUT',
      body: { supplierName: editingName, columnMappings: editingMappings },
    })
    if (updated) setEditingSupplier(null)
  }

  const startRetrainingSupplier = (supplier) => {
    setRetrainingSupplier(supplier)
    setTrainingFile(null)
    setPage('register')
  }

  const deleteSupplier = async (supplier) => {
    if (!window.confirm(`Delete ${supplier.supplierName} and its version history? This cannot be undone.`)) return
    await updateSupplier(supplier.id, '', { method: 'DELETE' })
  }

  const archiveSupplier = async (supplier) => {
    if (!window.confirm(`Archive ${supplier.supplierName}? It will stop matching but keep its history.`)) return
    await updateSupplier(supplier.id, '/archive', { method: 'POST' })
  }

  const rollbackSupplier = async (supplier, version) => {
    if (!window.confirm(`Restore ${supplier.supplierName} from version ${version.version}? This creates a new version.`)) return
    await updateSupplier(supplier.id, '/rollback', {
      method: 'POST',
      body: { version: version.version },
    })
  }

  const rejectQueueItem = async (item) => {
    setError('')
    try {
      const response = await apiRequest(
        `/intelligence/registry/training-queue/${encodeURIComponent(item.id)}/reject`,
        { method: 'POST', body: {} },
      )
      const payload = await response.json()
      if (!response.ok) throw new Error(payload.detail || 'Could not reject this training candidate.')
      await loadRegistry()
    } catch (actionError) {
      setError(actionError.message || 'Could not reject this training candidate.')
    }
  }

  const cloneSupplier = async (event) => {
    event.preventDefault()
    if (!cloningSupplier) return
    const clone = await updateSupplier(cloningSupplier.id, '/clone', {
      method: 'POST',
      body: { supplierName: cloningName },
    })
    if (clone) setCloningSupplier(null)
  }

  return (
    <section className="supplier-training-page" aria-labelledby="supplier-training-title">
      <header className="training-page-heading">
        <div>
          <h1 id="supplier-training-title">{page === 'register' ? 'Train a supplier' : page === 'queue' ? 'Unknown layouts' : 'Supplier templates'}</h1>
          <p>
            {page === 'register'
              ? isAndroid
                ? 'Upload a purchase order to learn a device-local supplier profile automatically.'
                : 'Upload a purchase order to learn its layout and activate the supplier automatically.'
              : page === 'queue'
                ? 'Add supplier details to unknown layouts without retaining source PDFs.'
                : 'Manage active supplier templates, versions, and recognition results.'}
          </p>
        </div>
        <nav className="training-subnav" aria-label="Supplier Training pages">
          <button
            type="button"
            className={page === 'register' ? 'is-current' : ''}
            aria-current={page === 'register' ? 'page' : undefined}
            onClick={() => changeTrainingPage('register')}
          >
            Train supplier
          </button>
          <button
            type="button"
            className={page === 'registry' ? 'is-current' : ''}
            aria-current={page === 'registry' ? 'page' : undefined}
            onClick={() => changeTrainingPage('registry')}
          >
            Supplier templates
          </button>
          <button
            type="button"
            className={page === 'queue' ? 'is-current' : ''}
            aria-current={page === 'queue' ? 'page' : undefined}
            onClick={() => changeTrainingPage('queue')}
          >
            Unknown layouts ({trainingQueue.filter((item) => item.status === 'pending').length})
          </button>
        </nav>
      </header>

      {page === 'register' ? (
        <div className="training-register-layout">
          <section className="training-attention" aria-label="Unknown supplier layouts">
            <div>
              <strong>
                {registry
                  ? `${trainingQueue.filter((item) => item.status === 'pending').length} layouts need supplier details`
                  : isLoadingRegistry
                    ? 'Checking unknown layouts'
                    : 'Unknown layouts unavailable'}
              </strong>
              <span>
                {registry
                  ? 'Re-upload a readable PDF to learn and activate an unknown supplier automatically.'
                  : error || 'Refresh the registry to load unknown layouts.'}
              </span>
            </div>
            <button type="button" className="secondary-btn" onClick={() => changeTrainingPage('queue')}>
              View unknown layouts
            </button>
          </section>

          <section className="training-panel training-upload-panel" aria-labelledby="training-register-title">
            <header className="training-panel-heading">
              <h2 id="training-register-title">
                {retrainingSupplier ? `Upload a new ${retrainingSupplier.supplierName} sample` : 'Upload a supplier purchase order'}
              </h2>
              <p>
                The app detects the supplier and recognized column headers, then activates the template automatically.
                The source PDF is not kept in the supplier registry.
              </p>
            </header>
            <label
              className={`training-upload-dropzone${isDragging ? ' is-dragging' : ''}`}
              htmlFor="supplier-training-pdf"
              onDragOver={(event) => event.preventDefault()}
              onDragEnter={(event) => {
                event.preventDefault()
                setIsDragging(true)
              }}
              onDragLeave={(event) => {
                if (!event.currentTarget.contains(event.relatedTarget)) setIsDragging(false)
              }}
              onDrop={(event) => {
                event.preventDefault()
                setIsDragging(false)
                selectFile(event.dataTransfer.files[0])
              }}
            >
              <span className="training-file-mark" aria-hidden="true">PDF</span>
              <span className="training-upload-copy">
                <strong>{trainingFile ? trainingFile.name : 'Choose a supplier PDF'}</strong>
                <span>{trainingFile ? `${Math.max(1, Math.ceil(trainingFile.size / 1024))} KB · ready to learn` : 'Drop one PDF here or browse your computer'}</span>
              </span>
              <input
                id="supplier-training-pdf"
                type="file"
                accept="application/pdf,.pdf"
                onChange={(event) => selectFile(event.target.files?.[0])}
              />
            </label>
            <p className="training-file-limit">PDF only · up to 25 MB · clear product description and quantity headers required</p>
            {isAndroid && (
              <p className="training-notice" role="note">
                Android saves the supplier profile locally. Its row extractor still uses heuristics and does not apply saved column mappings.
              </p>
            )}
            <div className="training-workflow-actions">
              <button
                type="button"
                className="primary-btn"
                onClick={trainSupplierFromFile}
                disabled={!trainingFile || isTraining}
              >
                {isTraining ? 'Learning and activating…' : 'Learn and activate supplier'}
              </button>
              {error && <p className="training-feedback is-error" role="alert">{error}</p>}
            </div>
          </section>
        </div>
      ) : page === 'registry' ? (
        <div className="training-registry-layout">
          <section className="training-panel training-registry-panel" aria-labelledby="supplier-registry-title">
            <header className="training-panel-heading training-registry-heading">
              <div>
              <h2 id="supplier-registry-title">Supplier Registry</h2>
              <p>{isLoadingRegistry ? 'Loading saved templates…' : `${registry?.health?.activeSuppliers || 0} active of ${suppliers.length} registered supplier(s)`}</p>
              </div>
              <button type="button" className="secondary-btn" onClick={() => void loadRegistry()} disabled={isLoadingRegistry}>
                {isLoadingRegistry ? 'Refreshing…' : 'Refresh'}
              </button>
            </header>
            {success && <p className="training-feedback is-success" role="status">{success}</p>}
            {error && <p className="training-feedback is-error" role="alert">{error}</p>}
            <section className="training-health" aria-labelledby="training-health-title">
              <div className="training-health-heading">
                <div>
                  <h3 id="training-health-title">Registry health</h3>
                  <p>
                    {registryHealthStatus === 'healthy'
                      ? 'Registry is active and ready for matching.'
                      : registryHealthStatus === 'needs_review'
                        ? 'Unregistered layouts are waiting for supplier details.'
                        : registryHealthStatus === 'empty'
                          ? 'No supplier has been registered on this device.'
                          : registryHealthStatus === 'inactive'
                            ? 'No active supplier is currently enabled for matching.'
                        : isLoadingRegistry
                          ? 'Checking registry health.'
                          : 'Registry health is unavailable.'}
                  </p>
                </div>
                <span className={`training-health-state${registryHealthStatus === 'healthy' ? ' is-healthy' : registryHealthStatus === 'needs_review' ? ' is-review' : ''}`}>
                  {registryHealthStatus === 'healthy'
                    ? 'Healthy'
                    : registryHealthStatus === 'needs_review'
                      ? 'Training needed'
                      : registryHealthStatus === 'empty'
                        ? 'Empty'
                        : registryHealthStatus === 'inactive'
                          ? 'Inactive'
                      : 'Unavailable'}
                </span>
              </div>
              <div className="training-health-facts">
                <span>{registry?.health?.activeSuppliers || 0} enabled</span>
                <span>{registry?.health?.disabledSuppliers || 0} disabled</span>
                <span>{registry?.health?.pendingFingerprints || 0} pending fingerprints</span>
              </div>
            </section>
            <section className="training-learning-stats" aria-label="Registry health counts">
              <div><span>Known suppliers</span><strong>{registry?.health?.totalSuppliers ?? 0}</strong></div>
              <div><span>Active suppliers</span><strong>{registry?.health?.approvedSuppliers ?? 0}</strong></div>
              <div><span>Disabled suppliers</span><strong>{registry?.health?.disabledSuppliers ?? 0}</strong></div>
              <div><span>Unknown PDFs</span><strong>{registry?.analytics?.unknownUploads ?? registry?.statistics?.unknownPdfsEncountered ?? 0}</strong></div>
            </section>
            <section className="training-learning-stats training-recognition-stats" aria-label="Recognition quality">
              <div><span>Recognition success rate</span><strong>{Number.isFinite(registry?.health?.recognitionSuccessRate) ? `${registry.health.recognitionSuccessRate.toFixed(1)}%` : '—'}</strong></div>
              <div><span>Failed matches</span><strong>{registry?.health?.failedMatches ?? 0}</strong></div>
              <div><span>Average confidence</span><strong>{Number.isFinite(registry?.health?.averageConfidence) ? `${registry.health.averageConfidence.toFixed(1)}%` : '—'}</strong></div>
            </section>
            <section className="training-learning-stats" aria-label="Upload and extraction metrics">
              <div><span>Total uploads</span><strong>{registry?.analytics?.totalUploads ?? 0}</strong></div>
              <div><span>Recognized uploads</span><strong>{registry?.analytics?.recognizedUploads ?? 0}</strong></div>
              <div><span>Successful extractions</span><strong>{registry?.analytics?.successfulExtractions ?? 0}</strong></div>
              <div><span>Failed extractions</span><strong>{registry?.analytics?.failedExtractions ?? 0}</strong></div>
            </section>
            {editingSupplier && (
              <form className="training-panel training-edit-panel" onSubmit={saveSupplierEdits}>
                <header className="training-panel-heading">
                  <h3>Edit {editingSupplier.supplierName}</h3>
                  <p>Changes create a new parser version. Source columns must exist in the saved fingerprint.</p>
                </header>
                <label className="training-field">
                  Supplier name
                  <input required maxLength={120} value={editingName} onChange={(event) => setEditingName(event.target.value)} />
                </label>
                <div className="training-mapping-grid">
                  {FIELD_DEFINITIONS.map(({ field, label, required }) => (
                    <label className="training-field" key={`edit-${field}`}>
                      {label}{required ? ' *' : ''}
                      <select
                        required={required}
                        value={editingMappings[field] || ''}
                        onChange={(event) => setEditingMappings((current) => ({ ...current, [field]: event.target.value }))}
                      >
                        <option value="">Not mapped</option>
                        {(editingSupplier.fingerprint?.columnNames || []).map((column) => (
                          <option key={`edit-${field}-${column}`} value={column}>{column}</option>
                        ))}
                      </select>
                    </label>
                  ))}
                </div>
                <div className="training-inline-actions">
                  <button type="submit" className="primary-btn">Save supplier version</button>
                  <button type="button" className="secondary-btn" onClick={() => setEditingSupplier(null)}>Cancel</button>
                </div>
              </form>
            )}
            {cloningSupplier && (
              <form className="training-clone-panel" onSubmit={cloneSupplier}>
                <label className="training-field">
                  New supplier name
                  <input required maxLength={120} value={cloningName} onChange={(event) => setCloningName(event.target.value)} />
                </label>
                <div className="training-inline-actions">
                  <button type="submit" className="primary-btn">Clone supplier</button>
                  <button type="button" className="secondary-btn" onClick={() => setCloningSupplier(null)}>Cancel</button>
                </div>
              </form>
            )}
            {suppliers.length ? (
              <div className="training-table-wrap">
                <table className="training-registry-table">
                  <thead>
                    <tr>
                      <th scope="col">Supplier name</th>
                      <th scope="col">Version</th>
                      <th scope="col">Lifecycle</th>
                      <th scope="col" className="training-number">Match count</th>
                      <th scope="col" className="training-number">Success rate</th>
                      <th scope="col" className="training-number">Total PDFs processed</th>
                      <th scope="col" className="training-number">Success / failed</th>
                      <th scope="col">Last seen</th>
                      <th scope="col">Management</th>
                    </tr>
                  </thead>
                  <tbody>
                    {suppliers.map((supplier) => (
                      <tr key={supplier.id}>
                        <th scope="row">
                          {supplier.supplierName}
                          {supplier.generalizationWarning && (
                            <span className="training-generalization-warning" title={supplier.generalizationWarning}>
                              {supplier.generalizationWarning}
                            </span>
                          )}
                        </th>
                        <td>{supplier.parserVersion}</td>
                        <td>{supplier.lifecycleStatus === 'Approved' ? 'Active' : supplier.lifecycleStatus || (supplier.enabled ? 'Active' : 'Disabled')}</td>
                        <td className="training-number">{supplier.totalMatches}</td>
                        <td className="training-number">{supplier.successRate === null ? '—' : `${Number(supplier.successRate).toFixed(1)}%`}</td>
                        <td className="training-number">{supplier.totalPdfsProcessed}</td>
                        <td className="training-number">
                          {supplier.learningMetrics
                            ? `${supplier.learningMetrics.successfulExtractions} / ${supplier.learningMetrics.failedExtractions}`
                            : '—'}
                        </td>
                        <td>{formatDate(supplier.lastSeen)}</td>
                        <td>
                          <details className="training-management-menu">
                            <summary>Manage</summary>
                            <div className="training-management-actions">
                              <button type="button" onClick={() => startEditingSupplier(supplier)}>Edit Supplier</button>
                              <button type="button" onClick={() => startRetrainingSupplier(supplier)}>Retrain Supplier</button>
                              <button
                                type="button"
                                onClick={() => {
                                  setCloningSupplier(supplier)
                                  setCloningName(`${supplier.supplierName} Copy`)
                                }}
                              >
                                Clone Supplier
                              </button>
                              <button
                                type="button"
                                onClick={() => void updateSupplier(supplier.id, '/enabled', {
                                  method: 'PATCH',
                                  body: { enabled: !supplier.enabled },
                                })}
                                disabled={supplier.lifecycleStatus === 'Archived'}
                              >
                                {supplier.enabled ? 'Disable Supplier' : 'Enable Supplier'}
                              </button>
                              {supplier.lifecycleStatus !== 'Archived' && (
                                <button type="button" onClick={() => void archiveSupplier(supplier)}>Archive Supplier</button>
                              )}
                              <button type="button" className="is-destructive" onClick={() => void deleteSupplier(supplier)}>Delete Supplier</button>
                              <details className="training-version-history">
                                <summary>View Versions ({supplier.versionHistory?.length || 0})</summary>
                                <ol>
                                  {(supplier.versionHistory || []).slice().reverse().map((version) => (
                                    <li key={`${version.version}-${version.createdAt}`}>
                                      <strong>v{version.version}</strong>
                                      <span>{version.action} · {formatDate(version.createdAt)}</span>
                                      <span>
                                        {supplier.versionMetrics?.[version.version]?.matchCount ?? 0} matches
                                        {' · '}
                                        {supplier.versionMetrics?.[version.version]?.successRate == null
                                          ? '—'
                                          : `${supplier.versionMetrics[version.version].successRate}% success`}
                                      </span>
                                      <span>Status: {version.status || 'Superseded'}</span>
                                      <span>Last seen: {formatDate(version.lastSeen)}</span>
                                      {version.version !== supplier.parserVersion && supplier.lifecycleStatus !== 'Archived' && (
                                        <button type="button" onClick={() => void rollbackSupplier(supplier, version)}>
                                          Roll back to this version
                                        </button>
                                      )}
                                    </li>
                                  ))}
                                </ol>
                              </details>
                            </div>
                          </details>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : !isLoadingRegistry && (
              <p className="training-empty-registry">No supplier templates have been registered on this device.</p>
            )}
          </section>

          <section className="training-panel training-candidates-panel" aria-labelledby="pending-fingerprints-title">
            <header className="training-panel-heading">
              <h2 id="pending-fingerprints-title">Unregistered fingerprints</h2>
              <p>Production batches queue fingerprint metadata for future training; source PDF bytes are not retained.</p>
            </header>
            {candidates.length ? (
              <ul className="training-candidate-list">
                {candidates.map((candidate) => (
                  <li key={candidate.id}>
                    <strong>{candidate.supplierName || 'Unidentified supplier'}</strong>
                    <span>{candidate.fingerprint?.columnNames?.join(' · ') || 'No column names detected'}</span>
                    <span>Candidate · {candidate.observations} observation(s) · last seen {formatDate(candidate.lastSeen)}</span>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="training-empty-registry">No pending supplier fingerprints.</p>
            )}
          </section>
          <section className="training-panel training-analytics-panel" aria-labelledby="recognition-analytics-title">
            <header className="training-panel-heading">
              <h2 id="recognition-analytics-title">Recent match analytics</h2>
              <p>Each PDF records its match result and timestamp; version and score are shown when available.</p>
            </header>
            {registry?.recognitionEvents?.length ? (
              <div className="training-table-wrap">
                <table className="training-registry-table">
                  <thead>
                    <tr>
                      <th scope="col">Supplier</th>
                      <th scope="col">Version</th>
                      <th scope="col" className="training-number">Confidence</th>
                      <th scope="col">Result</th>
                      <th scope="col">Timestamp</th>
                    </tr>
                  </thead>
                  <tbody>
                    {registry.recognitionEvents.slice(0, 20).map((event, index) => (
                      <tr key={`${event.timestamp}-${event.supplierId || 'unknown'}-${index}`}>
                        <th scope="row">{event.supplier || 'Unknown supplier'}</th>
                        <td>{event.matchedVersion || '—'}</td>
                        <td className="training-number">{Number.isFinite(event.confidence) ? `${event.confidence.toFixed(1)}%` : '—'}</td>
                        <td>{event.result.replaceAll('_', ' ')}</td>
                        <td>{new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' }).format(new Date(event.timestamp))}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : <p className="training-empty-registry">Recognition events will appear after the next upload.</p>}
          </section>
        </div>
      ) : (
        <section className="training-panel training-queue-panel" aria-labelledby="training-queue-title">
          <header className="training-panel-heading training-registry-heading">
            <div>
              <h2 id="training-queue-title">Unknown supplier layouts</h2>
              <p>These layouts are not suppliers yet. Re-upload a PDF to add a supplier directly; source PDFs are never saved here.</p>
            </div>
            <button type="button" className="secondary-btn" onClick={() => void loadRegistry()} disabled={isLoadingRegistry}>
              {isLoadingRegistry ? 'Refreshing…' : 'Refresh'}
            </button>
          </header>
          {error && <p className="training-feedback is-error" role="alert">{error}</p>}
          <nav className="training-queue-tabs" aria-label="Unknown layout status">
            {['pending', 'approved', 'rejected'].map((status) => (
              <button
                type="button"
                key={status}
                className={queueStatus === status ? 'is-current' : ''}
                aria-pressed={queueStatus === status}
                onClick={() => setQueueStatus(status)}
              >
                {status === 'pending' ? 'Not registered' : status === 'approved' ? 'Added as supplier' : 'Dismissed'}
                {' '}
                ({trainingQueue.filter((item) => item.status === status).length})
              </button>
            ))}
          </nav>
          {visibleQueue.length ? (
            <ul className="training-queue-list">
              {visibleQueue.map((item) => (
                <li key={item.id}>
                  <div>
                    <strong>{item.supplierName || 'Unidentified supplier'}</strong>
                    <span>{item.fingerprint?.columnNames?.join(' · ') || 'No table headers detected'}</span>
                    <span>{item.fingerprint?.tableLayout?.columnCount || 0} detected columns · submitted {formatDate(item.submittedAt)}</span>
                    {item.reviewNote && <span>Training note: {item.reviewNote}</span>}
                  </div>
                  {item.status === 'pending' && (
                    <div className="training-inline-actions">
                      <button type="button" className="secondary-btn" onClick={() => {
                        setTrainingFile(null)
                        setRetrainingSupplier(null)
                        setPage('register')
                      }}>
                        Add supplier from PDF
                      </button>
                      <button type="button" className="text-btn" onClick={() => void rejectQueueItem(item)}>
                        Dismiss
                      </button>
                    </div>
                  )}
                </li>
              ))}
            </ul>
          ) : <p className="training-empty-registry">No {queueStatus === 'pending' ? 'layouts are' : `${queueStatus} layouts are`} in this queue.</p>}
        </section>
      )}
    </section>
  )
}

export default SupplierTraining
