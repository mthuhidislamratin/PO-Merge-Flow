import React, { useEffect, useMemo, useRef, useState } from 'react'
import ReactDOM from 'react-dom/client'
import coastalDawn from './assets/backgrounds/coastal-dawn.jpg'
import mistyMountains from './assets/backgrounds/misty-mountains.jpg'
import DocumentIntelligenceResults from './DocumentIntelligenceResults'
import SupplierTraining from './SupplierTraining'
import OnboardingTour from './OnboardingTour'
import { hasCompletedOnboarding, persistOnboardingCompletion } from './onboardingPreferences'
import { startInstallationRegistration } from './installationRegistration'
import './styles.css'

const API_URL = `${(import.meta.env.VITE_API_URL || 'http://127.0.0.1:5174').replace(/\/$/, '')}/api`
const APPEARANCE_STORAGE_KEY = 'po-mergeflow-appearance'
const PREBUILT_THEMES = [
  {
    id: 'lavender',
    name: 'Soft lavender',
    description: 'The calm, pastel look from your reference.',
  },
  {
    id: 'glass',
    name: 'Frosted glass',
    description: 'Translucent panels with a soft blur.',
  },
  {
    id: 'ocean',
    name: 'Ocean blue',
    description: 'Cool blue surfaces with a clearer blue accent.',
  },
]
const BACKGROUND_PRESETS = [
  {
    id: 'none',
    name: 'Theme color',
    description: 'Keep the plain background from your selected theme.',
    image: '',
  },
  {
    id: 'mountains',
    name: 'Misty mountains',
    description: 'A quiet mountain landscape.',
    image: mistyMountains,
  },
  {
    id: 'coast',
    name: 'Coastal dawn',
    description: 'A calm shoreline at sunrise.',
    image: coastalDawn,
  },
]

const getAppearancePreferences = () => {
  try {
    const savedPreferences = window.localStorage.getItem(APPEARANCE_STORAGE_KEY)
    if (!savedPreferences) {
      return { mode: 'light', theme: 'lavender', background: 'none', motion: true }
    }

    const parsedPreferences = JSON.parse(savedPreferences)
    return {
      mode: parsedPreferences.mode === 'dark' ? 'dark' : 'light',
      theme: PREBUILT_THEMES.some((theme) => theme.id === parsedPreferences.theme)
        ? parsedPreferences.theme
        : 'lavender',
      background: BACKGROUND_PRESETS.some((background) => background.id === parsedPreferences.background)
        ? parsedPreferences.background
        : 'none',
      motion: parsedPreferences.motion !== false,
    }
  } catch (error) {
    console.warn('Could not load saved appearance preferences.', error)
    return { mode: 'light', theme: 'lavender', background: 'none', motion: true }
  }
}

const getRequestError = (error) => {
  if (error instanceof TypeError && error.message.toLowerCase().includes('fetch')) {
    return 'Could not reach the PO MergeFlow API. Start start-backend.cmd and try again.'
  }

  return error.message || 'Could not process files.'
}

async function apiRequest(path, options = {}) {
  const desktopApiRequest = window.poMergeFlowDesktop?.apiRequest
  const isTauri = Boolean(window.__TAURI_INTERNALS__)
  const bodyText = options.body === undefined
    ? ''
    : typeof options.body === 'string'
      ? options.body
      : JSON.stringify(options.body)
  const bodyBytes = new TextEncoder().encode(bodyText)
  const bodyBase64 = bodyText ? btoa(String.fromCharCode(...bodyBytes)) : ''
  const contentType = bodyText ? 'application/json' : ''
  if (!desktopApiRequest) {
    if (isTauri && /Android/i.test(window.navigator.userAgent)) {
      const { invoke } = await import('@tauri-apps/api/core')
      const files = options.files
        ? await Promise.all(options.files.map(async (file) => ({
          filename: file.name,
          bytes: Array.from(new Uint8Array(await file.arrayBuffer())),
        })))
        : []
      const response = await invoke('android_api_request', {
        method: options.method || 'GET',
        path: `/api${path}`,
        files,
        body: options.body ?? null,
      })
      return new Response(new Uint8Array(response.body), {
        status: response.status,
        headers: response.headers,
      })
    }

    if (window.navigator.userAgent.includes('Electron')) {
      throw new Error('The desktop connection did not initialize. Close and reopen PO Merge Flow.')
    }

    const requestOptions = { ...options }
    if (bodyText) {
      requestOptions.body = bodyText
      requestOptions.headers = {
        ...options.headers,
        'Content-Type': contentType,
      }
    }
    if (options.files) {
      const formData = new FormData()
      options.files.forEach((file) => formData.append('files', file))
      requestOptions.body = formData
      delete requestOptions.files
    }
    return fetch(`${API_URL}${path}`, requestOptions)
  }

  const files = options.files
    ? await Promise.all(options.files.map(async (file) => ({
      filename: file.name,
      uploadToken: await window.poMergeFlowDesktop.registerUpload(file),
    })))
    : []
  const response = await desktopApiRequest({
    method: options.method || 'GET',
    path: `/api${path}`,
    files,
    body_base64: bodyBase64,
    content_type: contentType,
  })
  return new Response(response.body, {
    status: response.status,
    headers: response.headers,
  })
}

async function installationRequest(url, options) {
  if (window.__TAURI_INTERNALS__ && /Android/i.test(window.navigator.userAgent)) {
    const { invoke } = await import('@tauri-apps/api/core')
    const response = await invoke('android_installation_request', {
      url,
      body: JSON.parse(options.body),
    })
    return new Response(new Uint8Array(response.body), {
      status: response.status,
      headers: response.headers,
    })
  }
  if (window.poMergeFlowDesktop?.installationRequest) {
    const response = await window.poMergeFlowDesktop.installationRequest({
      url,
      body: JSON.parse(options.body),
    })
    return new Response(JSON.stringify(response.body), {
      status: response.status,
      headers: { 'Content-Type': 'application/json' },
    })
  }
  return fetch(url, options)
}

function App() {
  const [showOnboarding, setShowOnboarding] = useState(
    () => !hasCompletedOnboarding(window.localStorage),
  )
  const [showAppDetails, setShowAppDetails] = useState(false)
  const [showThemeEditor, setShowThemeEditor] = useState(false)
  const [activeView, setActiveView] = useState('workspace')
  const [trainingInitialFile, setTrainingInitialFile] = useState(null)
  const [processedOnce, setProcessedOnce] = useState({})
  const [appearance, setAppearance] = useState(getAppearancePreferences)
  const [selectedFiles, setSelectedFiles] = useState([])
  const [showAllFiles, setShowAllFiles] = useState(false)
  const [rows, setRows] = useState([])
  const [filteredRows, setFilteredRows] = useState(null)
  const [productSearch, setProductSearch] = useState('')
  const [includedPoSources, setIncludedPoSources] = useState([])
  const [isPoSourceFilterActive, setIsPoSourceFilterActive] = useState(false)
  const [isFilteringSources, setIsFilteringSources] = useState(false)
  const [intelligenceResults, setIntelligenceResults] = useState([])
  const [summary, setSummary] = useState(null)
  const [status, setStatus] = useState('Idle')
  const [error, setError] = useState('')
  const [isLoading, setIsLoading] = useState(false)
  const [isClearing, setIsClearing] = useState(false)
  const [batchId, setBatchId] = useState('')
  const [progress, setProgress] = useState(null)
  const [isDraggingFiles, setIsDraggingFiles] = useState(false)
  const [updateStatus, setUpdateStatus] = useState(null)
  const themeEditorDialogRef = useRef(null)
  const sourceFilterRequestIdRef = useRef(0)

  useEffect(() => {
    let stopRegistration = () => {}
    let cancelled = false
    const start = async () => {
      let baseUrl = import.meta.env.VITE_CONTROL_CENTER_URL || ''
      const desktop = window.poMergeFlowDesktop
      let identity = null
      if (desktop?.getInstallationConfig) {
        const runtimeConfig = await desktop.getInstallationConfig()
        baseUrl = runtimeConfig.controlCenterUrl || baseUrl
        identity = runtimeConfig.identity
      }
      if (cancelled) return
      stopRegistration = startInstallationRegistration({
        baseUrl,
        identity,
        appVersion: __APP_VERSION__,
        fetchRequest: installationRequest,
        onStatus: (registrationStatus) => {
          if (registrationStatus.status === 'not-configured') {
            console.info('Control Center registration is disabled because no server URL is configured.')
          } else if (registrationStatus.status === 'offline' || registrationStatus.status === 'error') {
            console.warn('Control Center installation registration status:', registrationStatus)
          }
        },
      })
    }
    start().catch((registrationError) => {
      console.warn('Could not initialize Control Center installation registration.', registrationError)
    })
    return () => {
      cancelled = true
      stopRegistration()
    }
  }, [])

  useEffect(() => {
    const desktop = window.poMergeFlowDesktop
    if (!desktop?.onUpdateStatus) return undefined

    return desktop.onUpdateStatus(setUpdateStatus)
  }, [])

  useEffect(() => {
    document.documentElement.dataset.mode = appearance.mode
    try {
      window.localStorage.setItem(APPEARANCE_STORAGE_KEY, JSON.stringify(appearance))
    } catch (error) {
      console.warn('Could not save appearance preferences on this device.', error)
    }
  }, [appearance])

  useEffect(() => {
    if (!showThemeEditor) return undefined

    const previouslyFocused = document.activeElement
    const focusTimer = window.setTimeout(() => {
      themeEditorDialogRef.current
        ?.querySelector('input:checked')
        ?.focus()
    }, 0)
    const closeOnEscape = (event) => {
      if (event.key === 'Escape') setShowThemeEditor(false)
    }
    document.addEventListener('keydown', closeOnEscape)

    return () => {
      window.clearTimeout(focusTimer)
      document.removeEventListener('keydown', closeOnEscape)
      if (previouslyFocused instanceof HTMLElement) previouslyFocused.focus()
    }
  }, [showThemeEditor])

  const updateAppearance = (changes) => {
    setAppearance((current) => ({ ...current, ...changes }))
  }

  const handleUpdateCheck = async () => {
    try {
      await window.poMergeFlowDesktop.checkForUpdates()
    } catch (updateError) {
      setUpdateStatus({
        state: 'error',
        message: updateError.message || 'Could not check for updates.',
      })
    }
  }

  const addSelectedFiles = (files) => {
    setSelectedFiles((currentFiles) => [
      ...currentFiles.filter((currentFile) => !files.some((file) => file.name === currentFile.name)),
      ...files,
    ])
  }

  const handleFileSelection = (event) => {
    addSelectedFiles(Array.from(event.target.files || []))
    event.target.value = ''
  }

  const handleFileDrop = (event) => {
    event.preventDefault()
    setIsDraggingFiles(false)
    const files = Array.from(event.dataTransfer.files || [])
      .filter((file) => file.name.toLowerCase().endsWith('.pdf'))
    if (files.length !== event.dataTransfer.files.length) {
      setError('Only PDF files can be added.')
    } else {
      setError('')
    }
    addSelectedFiles(files)
  }

  const removeFile = (fileToRemove) => {
    setSelectedFiles((currentFiles) =>
      currentFiles.filter(
        (file) => !(file.name === fileToRemove.name && file.size === fileToRemove.size)
      )
    )
  }

  const handleProcessOnce = (document) => {
    setProcessedOnce((current) => ({ ...current, [document.filename]: true }))
  }

  const handleTrainSupplier = (document) => {
    const trainingFile = selectedFiles.find((file) => file.name === document.filename) || null
    setTrainingInitialFile(trainingFile)
    setActiveView('supplier-training')
  }

  const clearWorkspace = async () => {
    setIsClearing(true)
    setError('')
    try {
      const response = await apiRequest('/reset', { method: 'POST' })
      const payload = await response.json()
      if (!response.ok) {
        throw new Error(payload.detail || 'Could not clear the backend workspace.')
      }

      setSelectedFiles([])
      setShowAllFiles(false)
      setRows([])
      setFilteredRows(null)
      setProductSearch('')
      setIncludedPoSources([])
      setIsPoSourceFilterActive(false)
      sourceFilterRequestIdRef.current += 1
      setIsFilteringSources(false)
      setIntelligenceResults([])
      setProcessedOnce({})
      setSummary(null)
      setBatchId('')
      setProgress(null)
      setStatus('Workspace cleared')
      const uploadInput = document.getElementById('pdf-upload')
      if (uploadInput) uploadInput.value = ''
    } catch (err) {
      setError(getRequestError(err))
      setStatus('Could not clear workspace')
    } finally {
      setIsClearing(false)
    }
  }

  const visibleRows = filteredRows ?? rows
  const matchingRows = useMemo(() => {
    const query = productSearch.trim().toLowerCase()
    if (!query) return visibleRows

    return visibleRows.filter((row) => [
      row.article_code,
      row.article_description,
      row.quantity,
      row.uom,
      row.purchase_price,
      row.unit_vat,
      row.net_price,
      row.mrp,
      row.total_vat,
      row.total_amount,
      ...(row.source_po_numbers || []),
    ].some((value) => String(value ?? '').toLowerCase().includes(query)))
  }, [productSearch, visibleRows])
  const poSources = useMemo(
    () => [...new Set(rows.flatMap((row) => row.source_po_numbers || [])
      .map((source) => String(source).trim())
      .filter(Boolean))].sort((left, right) => left.localeCompare(right)),
    [rows],
  )

  const metrics = useMemo(() => {
    const totalQty = rows.reduce((sum, row) => sum + Number(row.quantity || 0), 0)
    const rowTotalVat = rows.reduce((sum, row) => sum + Number(row.total_vat || 0), 0)
    const rowTotalAmount = rows.reduce((sum, row) => sum + Number(row.total_amount || 0), 0)

    return {
      uniqueProducts: rows.length,
      totalQty,
      totalVat: Number(summary?.total_vat ?? rowTotalVat),
      totalAmount: Number(summary?.total_amount ?? rowTotalAmount),
    }
  }, [rows, summary])

  const applyIncludedPoSources = async (nextIncluded) => {
    const previousIncluded = includedPoSources
    const previousFilterActive = isPoSourceFilterActive
    setIncludedPoSources(nextIncluded)
    setIsPoSourceFilterActive(true)

    const requestId = ++sourceFilterRequestIdRef.current
    const query = new URLSearchParams()
    if (nextIncluded.length) {
      nextIncluded.forEach((poSource) => query.append('include_source_po', poSource))
    } else {
      query.append('include_source_po', '')
    }
    setIsFilteringSources(true)
    setError('')
    try {
      const response = await apiRequest(`/batches/${batchId}/consolidated?${query}`)
      const payload = await response.json()
      if (!response.ok) throw new Error(payload.detail || 'Could not filter consolidated products.')
      if (requestId !== sourceFilterRequestIdRef.current) return
      setFilteredRows(payload.rows || [])
    } catch (filterError) {
      if (requestId === sourceFilterRequestIdRef.current) {
        setIncludedPoSources(previousIncluded)
        setIsPoSourceFilterActive(previousFilterActive)
        setError(`Could not filter PO sources: ${getRequestError(filterError)}`)
      }
    } finally {
      if (requestId === sourceFilterRequestIdRef.current) setIsFilteringSources(false)
    }
  }

  const updateIncludedPoSources = (source, shouldInclude) => {
    const currentIncluded = isPoSourceFilterActive ? includedPoSources : poSources
    const nextIncluded = shouldInclude
      ? [...new Set([...currentIncluded, source])]
      : currentIncluded.filter((item) => item !== source)
    void applyIncludedPoSources(nextIncluded)
  }

  const clearPoSourceFilter = () => {
    sourceFilterRequestIdRef.current += 1
    setIncludedPoSources([])
    setIsPoSourceFilterActive(false)
    setFilteredRows(null)
    setIsFilteringSources(false)
    setError('')
  }
  const appPlatform = /Android/i.test(window.navigator.userAgent)
    ? 'Android'
    : window.navigator.userAgent.includes('Electron')
      ? 'Windows desktop'
      : 'Web'

  const completeOnboarding = () => {
    persistOnboardingCompletion(window.localStorage, 'completed')
    setShowOnboarding(false)
    setShowAppDetails(false)
    setActiveView('workspace')
  }

  const skipOnboarding = () => {
    persistOnboardingCompletion(window.localStorage, 'skipped')
    setShowOnboarding(false)
  }

  const replayOnboarding = () => {
    setShowAppDetails(false)
    setShowOnboarding(true)
  }

  const handleProcess = async () => {
    if (!selectedFiles.length) {
      setError('Please select at least one PDF file.')
      return
    }

    setIsLoading(true)
    setError('')
    setSummary(null)
    setFilteredRows(null)
    setProductSearch('')
    setIncludedPoSources([])
    setIsPoSourceFilterActive(false)
    sourceFilterRequestIdRef.current += 1
    setIsFilteringSources(false)
    setIntelligenceResults([])
    setProcessedOnce({})
    setProgress(null)
    setStatus('Uploading PDFs...')

    try {
      const uploadResponse = await apiRequest('/batches', {
        method: 'POST',
        files: selectedFiles,
      })

      const uploadPayload = await uploadResponse.json()
      if (!uploadResponse.ok) {
        throw new Error(uploadPayload.detail || 'Upload failed.')
      }

      setBatchId(uploadPayload.batch_id)
      const processResponse = await apiRequest(`/batches/${uploadPayload.batch_id}/process`, { method: 'POST' })
      if (!processResponse.ok) {
        throw new Error('Could not start PDF processing.')
      }

      setProgress(0)
      setStatus('Processing PDFs...')
      let statusPayload
      const processingDeadline = Date.now() + 10 * 60 * 1000
      while (Date.now() < processingDeadline) {
        await new Promise((resolve) => setTimeout(resolve, 250))
        const statusResponse = await apiRequest(`/batches/${uploadPayload.batch_id}/status`)
        statusPayload = await statusResponse.json()
        const backendProgress = Number(statusPayload.progress)
        setProgress(Number.isFinite(backendProgress)
          ? Math.min(100, Math.max(0, Math.round(backendProgress)))
          : 0)
        if (statusPayload.status === 'completed') break
        if (statusPayload.status === 'failed') throw new Error(statusPayload.message || 'PDF processing failed.')
      }

      if (statusPayload?.status !== 'completed') {
        throw new Error('PDF processing is taking longer than expected. Please try again or process fewer files at once.')
      }

      const rowsResponse = await apiRequest(`/batches/${uploadPayload.batch_id}/consolidated`)
      const rowsPayload = await rowsResponse.json()
      setRows(rowsPayload.rows || [])
      setSummary(statusPayload.summary || null)
      try {
        const intelligenceResponse = await apiRequest(`/batches/${uploadPayload.batch_id}/intelligence`)
        const intelligencePayload = await intelligenceResponse.json()
        if (!intelligenceResponse.ok) {
          throw new Error(intelligencePayload.detail || 'Document diagnostics are unavailable.')
        }
        setIntelligenceResults(intelligencePayload.documents || [])
      } catch (diagnosticsError) {
        setError(`PDF processing completed, but recognition details could not be loaded: ${getRequestError(diagnosticsError)}`)
      }
      setStatus(`Processed ${statusPayload.source_rows || 0} source row(s) from ${statusPayload.files_processed} PDF(s)`)
      if (statusPayload.files_without_rows?.length) {
        setError(`No product rows were extracted from: ${statusPayload.files_without_rows.join(', ')}. Review supplier detection and OCR availability before relying on these files.`)
      }
    } catch (err) {
      setError(getRequestError(err))
      setStatus('Processing failed')
    } finally {
      setIsLoading(false)
    }
  }

  const downloadExport = async (format) => {
    if (!batchId) {
      setError('Process a batch before exporting.')
      return
    }

    const exportNames = {
      xlsx: 'PO-MergeFlow-All-Merged-Products.xlsx',
      csv: 'consolidated.csv',
      json: 'consolidated.json',
      pdf: 'consolidated.pdf',
    }
    const fileName = exportNames[format]

    try {
      setError('')
      setStatus(`Preparing ${format.toUpperCase()} export...`)
      const response = await apiRequest(`/batches/${batchId}/export/${format}`)
      if (!response.ok) {
        throw new Error(`Could not create the ${format.toUpperCase()} export.`)
      }

      const bytes = new Uint8Array(await response.arrayBuffer())
      const desktop = window.poMergeFlowDesktop
      const isTauri = Boolean(window.__TAURI_INTERNALS__)

      if (desktop?.saveExport) {
        const result = await desktop.saveExport({ format, bytes })
        if (!result.saved) {
          setStatus('Export cancelled')
          return
        }
      } else if (isTauri) {
        const [{ save }, { writeFile }] = await Promise.all([
          import('@tauri-apps/plugin-dialog'),
          import('@tauri-apps/plugin-fs'),
        ])
        const destination = await save({
          defaultPath: fileName,
          filters: [{ name: format === 'xlsx' ? 'Excel workbook' : `${format.toUpperCase()} file`, extensions: [format] }],
        })

        if (!destination) {
          setStatus('Export cancelled')
          return
        }
        await writeFile(destination, bytes)
      } else {
        const blob = new Blob([bytes])
        const url = URL.createObjectURL(blob)
        const link = document.createElement('a')
        link.href = url
        link.download = fileName
        link.click()
        URL.revokeObjectURL(url)
      }

      setStatus(`${format.toUpperCase()} export saved`)
    } catch (err) {
      setError(getRequestError(err) || `Could not save the ${format.toUpperCase()} export.`)
      setStatus('Export failed')
    }
  }

  return (
    <div
      className="app-shell"
      data-mode={appearance.mode}
      data-theme={appearance.theme}
      data-background={appearance.background}
      data-motion={appearance.motion ? 'on' : 'off'}
      style={{
        '--workspace-background-image': appearance.background === 'none'
          ? 'none'
          : `url("${BACKGROUND_PRESETS.find((background) => background.id === appearance.background)?.image}")`,
      }}
    >
      {showOnboarding && (
        <OnboardingTour
          onComplete={completeOnboarding}
          onSkip={skipOnboarding}
        />
      )}
      <header className="topbar">
        <div className="brand-lockup">
          <img className="brand-logo" src="./po-mergeflow-logo.png" alt="" aria-hidden="true" />
          <span className="brand-name">PO MergeFlow</span>
        </div>
        <nav className="top-level-nav" aria-label="Main navigation">
          <button
            type="button"
            className="top-nav-item"
            aria-current={activeView === 'workspace' ? 'page' : undefined}
            onClick={() => setActiveView('workspace')}
          >
            Purchase orders
          </button>
          <button
            type="button"
            className="top-nav-item"
            aria-current={activeView === 'supplier-training' ? 'page' : undefined}
            onClick={() => setActiveView('supplier-training')}
          >
            Supplier Training
          </button>
        </nav>
        <div className="header-actions">
          {window.poMergeFlowDesktop?.checkForUpdates && (
            <button
              className="secondary-btn"
              type="button"
              onClick={handleUpdateCheck}
              disabled={['checking', 'downloading', 'installing'].includes(updateStatus?.state)}
              aria-label={updateStatus?.message || 'Check for updates'}
              title={updateStatus?.message || 'Check for updates'}
            >
              {updateStatus?.state === 'checking'
                ? 'Checking...'
                : updateStatus?.state === 'downloading'
                  ? updateStatus.message
                  : updateStatus?.state === 'installing'
                    ? 'Restarting...'
                    : updateStatus?.state === 'current'
                      ? 'Up to date'
                      : updateStatus?.state === 'error'
                        ? 'Retry update'
                        : 'Check updates'}
            </button>
          )}
          <button
            className="secondary-btn theme-editor-btn"
            type="button"
            aria-haspopup="dialog"
            onClick={() => setShowThemeEditor(true)}
          >
            <svg viewBox="0 0 20 20" aria-hidden="true">
              <path d="M10 2.5a7.5 7.5 0 1 0 0 15h1.2a1.8 1.8 0 0 0 1.2-3.1 1.1 1.1 0 0 1 .8-1.9h1.2a3.1 3.1 0 0 0 3.1-3.1A6.9 6.9 0 0 0 10 2.5Z" />
              <circle cx="6.5" cy="8" r="0.8" />
              <circle cx="9.5" cy="5.8" r="0.8" />
              <circle cx="13" cy="7" r="0.8" />
            </svg>
            <span>Themes</span>
          </button>
          <button
            className="secondary-btn mode-toggle"
            type="button"
            role="switch"
            aria-label="Dark mode"
            aria-checked={appearance.mode === 'dark'}
            onClick={() => updateAppearance({ mode: appearance.mode === 'dark' ? 'light' : 'dark' })}
          >
            <svg viewBox="0 0 20 20" aria-hidden="true">
              {appearance.mode === 'dark'
                ? <path d="M16.8 12.2A7.2 7.2 0 0 1 7.8 3.2a7.3 7.3 0 1 0 9 9Z" />
                : <><circle cx="10" cy="10" r="3.3" /><path d="M10 1.8v1.5m0 13.4v1.5M18.2 10h-1.5M3.3 10H1.8m14-5.8-1.1 1.1M5.3 14.7l-1.1 1.1m11.6 0-1.1-1.1M5.3 5.3 4.2 4.2" /></>}
            </svg>
            <span>Dark mode</span>
            <span className="mode-switch-track" aria-hidden="true">
              <span />
            </span>
          </button>
          {activeView === 'workspace' && (
            <button className="primary-btn" type="button" onClick={() => downloadExport('pdf')} disabled={!batchId || isLoading || isClearing}>Export report</button>
          )}
        </div>
      </header>

      {activeView === 'supplier-training' ? (
        <main className="content training-content">
          <SupplierTraining
            apiRequest={apiRequest}
            initialFile={trainingInitialFile}
            onInitialFileConsumed={() => setTrainingInitialFile(null)}
            isAndroid={/Android/i.test(window.navigator.userAgent)}
          />
        </main>
      ) : (
      <main className="content">
        <section className="workspace-heading" aria-labelledby="workspace-title">
          <div>
            <h1 id="workspace-title">Purchase orders</h1>
            <p>Combine PDFs by article code, review the totals, and export one report.</p>
          </div>
        </section>

        <section className="panel upload-panel">
          <div className="panel-header">
            <h2>Add purchase orders</h2>
          </div>

          <label
            className={`upload-dropzone${isDraggingFiles ? ' is-dragging' : ''}`}
            htmlFor="pdf-upload"
            onDragOver={(event) => event.preventDefault()}
            onDragEnter={(event) => {
              event.preventDefault()
              setIsDraggingFiles(true)
            }}
            onDragLeave={(event) => {
              const { relatedTarget } = event
              if (!(relatedTarget instanceof Node) || !event.currentTarget.contains(relatedTarget)) {
                setIsDraggingFiles(false)
              }
            }}
            onDrop={handleFileDrop}
          >
            <span className="upload-icon" aria-hidden="true">+</span>
            <span className="upload-copy">
              <strong>Choose PDF files</strong>
              <span>Drop them here or browse your computer</span>
            </span>
            <input id="pdf-upload" type="file" multiple accept="application/pdf" onChange={handleFileSelection} />
          </label>

          <div className="upload-actions">
            <button type="button" className="primary-btn" onClick={handleProcess} disabled={isLoading || isClearing}>
              {isLoading ? 'Processing...' : 'Process PDFs'}
            </button>
            <button type="button" className="secondary-btn" onClick={clearWorkspace} disabled={isLoading || isClearing}>
              {isClearing ? 'Clearing...' : 'Clear'}
            </button>
          </div>

          {status !== 'Idle' && <div className="status-line" role="status">{status}</div>}
          {isLoading && progress !== null && (
            <div className="progress-block">
              <div className="progress-heading">
                <span>Processing purchase orders</span>
                <output className="progress-value" aria-hidden="true">{progress}%</output>
              </div>
              <div
                className="progress-wrap"
                role="progressbar"
                aria-label="PDF processing"
                aria-valuemin={0}
                aria-valuemax={100}
                aria-valuenow={progress}
                aria-valuetext={`${progress}% complete`}
              >
                <div className="progress-bar" style={{ width: `${progress}%` }} />
              </div>
            </div>
          )}
          {error && <div className="error-line" role="alert">{error}</div>}
        </section>

        <section className="panel files-panel">
          <div className="file-list-header">
            <h2>Selected PDFs <span className="file-count">{selectedFiles.length}</span></h2>
            {selectedFiles.length > 4 && (
              <button
                type="button"
                className="text-btn"
                aria-expanded={showAllFiles}
                onClick={() => setShowAllFiles((shown) => !shown)}
              >
                {showAllFiles ? 'Show less' : `See all ${selectedFiles.length}`}
              </button>
            )}
          </div>

          <div className="file-list" aria-live="polite">
            {selectedFiles.length ? (
              selectedFiles.slice(0, showAllFiles ? selectedFiles.length : 4).map((file) => (
                <div key={`${file.name}-${file.size}-${file.lastModified}`} className="file-item">
                  <span className="pdf-mark" aria-hidden="true">PDF</span>
                  <div className="file-name-wrap">
                    <span>{file.name}</span>
                    <span className="file-meta">{Math.max(1, Math.ceil(file.size / 1024))} KB</span>
                  </div>
                  <button
                    type="button"
                    className="remove-file-btn"
                    aria-label={`Remove ${file.name}`}
                    disabled={isLoading || isClearing}
                    onClick={() => removeFile(file)}
                  >
                    ×
                  </button>
                </div>
              ))
            ) : (
              <div className="files-empty">
                <span className="files-empty-icon" aria-hidden="true">PDF</span>
                <strong>No purchase orders added</strong>
                <span>Added PDFs will appear here.</span>
              </div>
            )}
          </div>
          <p className="file-hint">PDF files only · up to 25 MB per file</p>
        </section>

        {rows.length > 0 && (
          <section className="summary-grid" aria-label="Batch totals">
            <div className="metric-card">
              <span className="metric-label">Unique products</span>
              <strong>{visibleRows.length}</strong>
            </div>
            <div className="metric-card">
              <span className="metric-label">Total qty</span>
              <strong>{metrics.totalQty.toFixed(2)}</strong>
            </div>
            <div className="metric-card">
              <span className="metric-label">Total VAT</span>
              <strong>৳ {metrics.totalVat.toFixed(2)}</strong>
            </div>
            <div className="metric-card">
              <span className="metric-label">Total amount</span>
              <strong>৳ {metrics.totalAmount.toFixed(2)}</strong>
            </div>
          </section>
        )}

        <DocumentIntelligenceResults
          documents={intelligenceResults}
          onProcessOnce={handleProcessOnce}
          onTrainSupplier={handleTrainSupplier}
          processedOnce={processedOnce}
        />

        <section className="panel review-panel">
          <div className="panel-header">
            <div>
              <h2>Consolidated products</h2>
              <p className="panel-note">
                {rows.length
                  ? isPoSourceFilterActive
                    ? `Showing ${visibleRows.length} of ${rows.length} products from ${includedPoSources.length} selected PO source(s).`
                    : 'Matching article codes are grouped, including single-source products.'
                  : 'Your grouped product rows will appear here after processing PDFs.'}
              </p>
            </div>
          </div>

          {rows.length > 0 && (
            <div className="po-source-filter-row product-table-toolbar">
              <label className="product-search">
                <input
                  type="search"
                  value={productSearch}
                  onChange={(event) => setProductSearch(event.target.value)}
                  placeholder="Search article, description, PO source..."
                  aria-label="Search consolidated products"
                />
              </label>
              {poSources.length > 0 && (
                <details className="po-source-filter">
                  <summary className="secondary-btn">
                    Filter PO sources{isPoSourceFilterActive ? ` · ${includedPoSources.length} included` : ''}
                  </summary>
                  <div className="po-source-filter-menu">
                    <div className="po-source-filter-heading">
                      <strong>Include PO sources</strong>
                      <div className="po-source-filter-actions">
                        <button
                          type="button"
                          className="text-btn"
                          onClick={() => void applyIncludedPoSources(poSources)}
                        >
                          Select all
                        </button>
                        <button
                          type="button"
                          className="text-btn"
                          onClick={() => void applyIncludedPoSources([])}
                        >
                          Select none
                        </button>
                        {isPoSourceFilterActive && (
                          <button type="button" className="text-btn" onClick={clearPoSourceFilter}>
                            Clear filters
                          </button>
                        )}
                      </div>
                    </div>
                    <fieldset className="po-source-options" disabled={isLoading || isClearing}>
                      <legend>Checked sources are included. No selections show no products.</legend>
                      {poSources.map((source) => (
                        <label className="po-source-option" key={source}>
                          <input
                            type="checkbox"
                            checked={!isPoSourceFilterActive || includedPoSources.includes(source)}
                            onChange={(event) => updateIncludedPoSources(source, event.target.checked)}
                          />
                          <span>{source}</span>
                        </label>
                      ))}
                    </fieldset>
                  </div>
                </details>
              )}
              {productSearch.trim() && (
                <span className="po-source-filter-status" role="status" aria-live="polite">
                  {matchingRows.length} matching product{matchingRows.length === 1 ? '' : 's'}
                </span>
              )}
              {isFilteringSources && <span className="po-source-filter-status" role="status">Updating products…</span>}
              {isPoSourceFilterActive && (
                <span className="po-source-filter-status">Filters affect this table only; batch totals and exports stay unchanged.</span>
              )}
            </div>
          )}

          {rows.length && matchingRows.length ? (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Article</th>
                    <th>Description</th>
                    <th>Total Qty</th>
                    <th>UOM</th>
                    <th>Unit Price</th>
                    <th>Unit VAT</th>
                    <th>Net Price</th>
                    <th>MRP</th>
                    <th>Total VAT</th>
                    <th>Total Amount</th>
                    <th>Source POs</th>
                  </tr>
                </thead>
                <tbody>
                  {matchingRows.map((row) => (
                    <tr key={row.article_code_normalized || row.article_code}>
                      <td>{row.article_code}</td>
                      <td>{row.article_description}</td>
                      <td>{Number(row.quantity || 0).toFixed(2)}</td>
                      <td>{row.uom}</td>
                      <td>{Number(row.purchase_price || 0).toFixed(2)}</td>
                      <td>{Number(row.unit_vat || 0).toFixed(2)}</td>
                      <td>{Number(row.net_price || 0).toFixed(2)}</td>
                      <td>{Number(row.mrp || 0).toFixed(2)}</td>
                      <td>{Number(row.total_vat || 0).toFixed(2)}</td>
                      <td>{Number(row.total_amount || 0).toFixed(2)}</td>
                      <td>{(row.source_po_numbers || []).join(', ') || 'N/A'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : rows.length && visibleRows.length && productSearch.trim() ? (
            <div className="table-empty-state">
              <strong>No products match “{productSearch.trim()}”</strong>
              <span>Try a different search, or clear the search to show all matching products.</span>
              <button type="button" className="text-btn" onClick={() => setProductSearch('')}>
                Clear search
              </button>
            </div>
          ) : rows.length ? (
            <div className="table-empty-state">
              <strong>No products match the selected PO sources</strong>
              <span>Select one or more PO sources, or clear filters to show the full consolidated list.</span>
            </div>
          ) : (
            <div className="table-empty-state">
              <strong>No consolidated products yet</strong>
              <span>Process your purchase orders to see matching article codes and totals here.</span>
            </div>
          )}
        </section>

        <section className="panel export-panel">
          <div className="panel-header">
            <h2>Export report</h2>
            <p className="panel-note">
              {batchId
                ? 'Your processed purchase orders are ready to export.'
                : 'Process purchase orders to enable downloads.'}
            </p>
          </div>

          <div className="export-actions">
            <button type="button" className="primary-btn" onClick={() => downloadExport('xlsx')} disabled={!batchId || isLoading || isClearing}>Excel</button>
            <button type="button" className="secondary-btn" onClick={() => downloadExport('csv')} disabled={!batchId || isLoading || isClearing}>CSV</button>
            <button type="button" className="secondary-btn" onClick={() => downloadExport('json')} disabled={!batchId || isLoading || isClearing}>JSON</button>
            <button type="button" className="secondary-btn" onClick={() => downloadExport('pdf')} disabled={!batchId || isLoading || isClearing}>PDF Report</button>
          </div>
        </section>
      </main>
      )}
      <footer className="app-footer">
        <button className="text-btn app-details-link" type="button" onClick={() => setShowAppDetails(true)}>App details</button>
        <a href="https://github.com/mthuhidislamratin" target="_blank" rel="noreferrer">Created by mthuhidislamratin</a>
      </footer>
      {showAppDetails && (
        <div
          className="app-details-backdrop"
          onClick={(event) => {
            if (event.target === event.currentTarget) setShowAppDetails(false)
          }}
        >
          <section className="app-details-dialog" role="dialog" aria-modal="true" aria-labelledby="app-details-title">
            <div className="app-details-heading">
              <div>
                <h2 id="app-details-title">PO MergeFlow</h2>
              </div>
              <button
                className="app-details-close"
                type="button"
                aria-label="Close app details"
                onClick={() => setShowAppDetails(false)}
              >
                ×
              </button>
            </div>
            <dl className="app-details-list">
              <div><dt>Version</dt><dd>{__APP_VERSION__}</dd></div>
              <div><dt>Platform</dt><dd>{appPlatform}</dd></div>
              <div><dt>Publisher</dt><dd>mthuhidislamratin</dd></div>
              <div><dt>Purpose</dt><dd>Consolidate purchase-order PDFs into product-level reports.</dd></div>
              <div><dt>Privacy</dt><dd>PDF files are processed locally on this device.</dd></div>
            </dl>
            <div className="app-details-actions">
              <button className="secondary-btn" type="button" onClick={replayOnboarding}>Replay introduction</button>
            </div>
          </section>
        </div>
      )}
      {showThemeEditor && (
        <div
          className="app-details-backdrop theme-editor-backdrop"
          onClick={(event) => {
            if (event.target === event.currentTarget) setShowThemeEditor(false)
          }}
        >
          <section
            ref={themeEditorDialogRef}
            className="app-details-dialog theme-editor-dialog"
            role="dialog"
            aria-modal="true"
            aria-labelledby="theme-editor-title"
            aria-describedby="theme-editor-description"
            onKeyDown={(event) => {
              if (event.key !== 'Tab') return

              const focusable = event.currentTarget.querySelectorAll('button:not(:disabled), input:not(:disabled)')
              const first = focusable[0]
              const last = focusable[focusable.length - 1]
              if (event.shiftKey && document.activeElement === first) {
                event.preventDefault()
                last?.focus()
              } else if (!event.shiftKey && document.activeElement === last) {
                event.preventDefault()
                first?.focus()
              }
            }}
          >
            <div className="app-details-heading">
              <div>
                <h2 id="theme-editor-title">Customize your workspace</h2>
                <p id="theme-editor-description">Choose a look that feels right. Your preferences stay on this device.</p>
              </div>
              <button
                className="app-details-close"
                type="button"
                aria-label="Close theme editor"
                onClick={() => setShowThemeEditor(false)}
              >
                ×
              </button>
            </div>

            <fieldset className="theme-options">
              <legend>Prebuilt themes</legend>
              {PREBUILT_THEMES.map((theme) => (
                <label className="theme-option" key={theme.id}>
                  <input
                    type="radio"
                    name="appearance-theme"
                    value={theme.id}
                    checked={appearance.theme === theme.id}
                    onChange={() => updateAppearance({ theme: theme.id })}
                  />
                  <span className={`theme-option-card theme-option-${theme.id}`}>
                    <span className="theme-swatches" aria-hidden="true">
                      <span />
                      <span />
                      <span />
                    </span>
                    <span className="theme-option-copy">
                      <strong>{theme.name}</strong>
                      <span>{theme.description}</span>
                    </span>
                    <span className="theme-option-check" aria-hidden="true" />
                  </span>
                </label>
              ))}
            </fieldset>

            <fieldset className="background-options">
              <legend>Background image</legend>
              <div className="background-option-list">
                {BACKGROUND_PRESETS.map((background) => (
                  <label className="background-option" key={background.id}>
                    <input
                      type="radio"
                      name="appearance-background"
                      value={background.id}
                      checked={appearance.background === background.id}
                      onChange={() => updateAppearance({ background: background.id })}
                    />
                    <span className="background-option-preview" aria-hidden="true">
                      {background.image
                        ? <img src={background.image} alt="" />
                        : (
                          <span className="background-preview-solid">
                            <span />
                            <span />
                            <span />
                          </span>
                        )}
                    </span>
                    <span className="background-option-copy">
                      <strong>{background.name}</strong>
                      <span>{background.description}</span>
                    </span>
                    <span className="background-option-check" aria-hidden="true" />
                  </label>
                ))}
              </div>
              <p className="background-attribution">
                Photos: <a href="https://commons.wikimedia.org/wiki/File:Misty_trees_and_mountains_on_the_south_island_of_New_Zealand.jpg" target="_blank" rel="noreferrer">Matt Clarke</a>
                {' · '}
                <a href="https://creativecommons.org/licenses/by/2.0" target="_blank" rel="noreferrer">CC BY 2.0</a>
                {'; '}
                <a href="https://commons.wikimedia.org/wiki/File:Sunrise_In_Bull_Island_Dublin_Ireland_Landscape_Photography_(196665097).jpeg" target="_blank" rel="noreferrer">Giuseppe Milo</a>
                {' · '}
                <a href="https://creativecommons.org/licenses/by/3.0" target="_blank" rel="noreferrer">CC BY 3.0</a>
              </p>
            </fieldset>

            <label className="motion-setting">
              <span className="motion-setting-copy">
                <strong>Subtle motion</strong>
                <span>Animate button feedback, theme changes, and progress.</span>
              </span>
              <input
                type="checkbox"
                checked={appearance.motion}
                onChange={(event) => updateAppearance({ motion: event.target.checked })}
              />
              <span className="motion-switch" aria-hidden="true"><span /></span>
            </label>

            <div className="theme-editor-footer">
              <span>Dark mode is controlled from the header.</span>
              <button className="primary-btn" type="button" onClick={() => setShowThemeEditor(false)}>Done</button>
            </div>
          </section>
        </div>
      )}
    </div>
  )
}

ReactDOM.createRoot(document.getElementById('root')).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
)