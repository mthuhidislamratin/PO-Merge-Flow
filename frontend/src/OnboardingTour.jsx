import React, { useEffect, useRef, useState } from 'react'
import './onboarding.css'

const STEPS = [
  {
    id: 'welcome',
    eyebrow: 'Welcome',
    title: 'Welcome to PO MergeFlow',
    description: 'Your smarter way to process, organize and consolidate purchase orders.',
  },
  {
    id: 'import',
    eyebrow: 'Import',
    title: 'Start with Your Purchase Orders',
    description: 'Import one or multiple supplier purchase-order PDFs in a single workflow.',
  },
  {
    id: 'intelligence',
    eyebrow: 'Document intelligence',
    title: 'Let PO MergeFlow Do the Heavy Work',
    description: 'Supported documents are analyzed, supplier layouts are recognized, and product rows are extracted.',
  },
  {
    id: 'merge',
    eyebrow: 'Consolidate',
    title: 'Bring Multiple Orders Together',
    description: 'PO MergeFlow consolidates matching normalized article codes while retaining source-document traceability.',
  },
  {
    id: 'review',
    eyebrow: 'Review',
    title: 'Review. Correct. Confirm.',
    description: 'Inspect extracted product details and source information before relying on consolidated results.',
  },
  {
    id: 'export',
    eyebrow: 'Export',
    title: 'Your Data, Ready to Use',
    description: 'Export your processed batch in a format that fits your business workflow.',
  },
  {
    id: 'benefits',
    eyebrow: 'Benefits',
    title: 'Spend Less Time Processing. More Time Managing.',
    description: 'One local workflow helps you handle repeated purchase-order tasks with clearer review and traceability.',
  },
  {
    id: 'ready',
    eyebrow: 'Ready',
    title: "You're Ready to Work Smarter.",
    description: 'Your purchase-order workflow starts here.',
  },
]

function Illustration({ step }) {
  if (step === 0) {
    return (
      <div className="onboarding-illustration welcome-illustration" aria-label="PO MergeFlow purchase-order workflow illustration">
        <div className="welcome-orbit welcome-orbit-one" />
        <div className="welcome-orbit welcome-orbit-two" />
        <div className="welcome-document">
          <span className="welcome-document-brand">PO</span>
          <span className="welcome-document-rule" />
          <span className="welcome-document-line" />
          <span className="welcome-document-line short" />
          <span className="welcome-document-grid" />
        </div>
        <div className="welcome-chip chip-pdf">PDF</div>
        <div className="welcome-chip chip-match">Article match</div>
      </div>
    )
  }

  if (step === 1) {
    return (
      <div className="onboarding-illustration import-illustration" aria-label="Multiple PDF import demo">
        <span className="demo-label">DEMO</span>
        <div className="demo-dropzone">
          <span className="demo-add">+</span>
          <div><strong>Add purchase orders</strong><span>100 PDFs · 25 MB each · 500 MB batch</span></div>
        </div>
        <div className="demo-file-stack">
          <div><span className="pdf-mark">PDF</span><span>PO-48349.pdf</span><b>Ready</b></div>
          <div><span className="pdf-mark">PDF</span><span>PO-48384.pdf</span><b>Ready</b></div>
          <div><span className="pdf-mark">PDF</span><span>PO-48736.pdf</span><b>Ready</b></div>
        </div>
      </div>
    )
  }

  if (step === 2) {
    return (
      <div className="onboarding-illustration pipeline-illustration" aria-label="Document analysis pipeline demo">
        {['PDF', 'Analysis', 'Supplier recognition', 'Data extraction'].map((item, index) => (
          <React.Fragment key={item}>
            {index > 0 && <span className="pipeline-arrow" aria-hidden="true">→</span>}
            <div className={`pipeline-node pipeline-node-${index}`}><span>{index + 1}</span><strong>{item}</strong></div>
          </React.Fragment>
        ))}
        <p>Supplier-specific mappings are used when available. OCR support depends on local configuration.</p>
      </div>
    )
  }

  if (step === 3) {
    return (
      <div className="onboarding-illustration merge-illustration" aria-label="Article code consolidation demo">
        <div className="merge-source">
          <span className="demo-label">DEMO BEFORE</span>
          <div><span>2603983</span><b>24</b></div>
          <div><span>2603983</span><b>18</b></div>
          <div><span>4101275</span><b>6</b></div>
        </div>
        <span className="merge-arrow" aria-hidden="true">→</span>
        <div className="merge-result">
          <span className="demo-label">DEMO AFTER</span>
          <div><span>2603983</span><b>42</b></div>
          <div><span>4101275</span><b>6</b></div>
        </div>
      </div>
    )
  }

  if (step === 4) {
    return (
      <div className="onboarding-illustration review-illustration" aria-label="Consolidated product review demo">
        <div className="review-toolbar"><span>Consolidated products</span><b>DEMO</b></div>
        <div className="review-table">
          <div className="review-table-head"><span>Article</span><span>Description</span><span>Qty</span><span>Status</span></div>
          <div><span>2603983</span><span>Sample product A</span><strong>42</strong><b>Review</b></div>
          <div><span>4101275</span><span>Sample product B</span><strong>6</strong><b>Ready</b></div>
        </div>
      </div>
    )
  }

  if (step === 5) {
    return (
      <div className="onboarding-illustration export-illustration" aria-label="Available export formats demo">
        {[
          ['XLSX', 'Workbook'],
          ['CSV', 'Table'],
          ['JSON', 'Data'],
          ['PDF', 'Report'],
        ].map(([format, label]) => (
          <div className="export-format" key={format}>
            <span>{format}</span>
            <strong>{label}</strong>
          </div>
        ))}
      </div>
    )
  }

  if (step === 6) {
    return (
      <div className="onboarding-illustration benefit-illustration" aria-label="PO MergeFlow business benefits">
        {[
          ['01', 'Less repetitive entry'],
          ['02', 'One batch workflow'],
          ['03', 'Clear traceability'],
          ['04', 'Works locally'],
        ].map(([number, benefit]) => (
          <div className="benefit-card" key={number}><span>{number}</span><strong>{benefit}</strong></div>
        ))}
      </div>
    )
  }

  return (
    <div className="onboarding-illustration ready-illustration" aria-label="Ready to open Purchase Orders">
      <div className="ready-ring">
        <span>✓</span>
      </div>
      <div className="ready-copy">
        <span>First step</span>
        <strong>Purchase Orders</strong>
      </div>
    </div>
  )
}

function getStepDetails(step) {
  if (step === 0) {
    return ['Import purchase-order PDFs', 'Extract product information', 'Recognize supplier layouts', 'Consolidate matching products', 'Review and export results']
  }
  if (step === 1) {
    return ['Select PDF files or drop them into the workspace', 'Add multiple files to one batch', 'Validate file size and PDF format', 'Process the batch without separate upload steps']
  }
  if (step === 2) {
    return ['Analyze PDF documents and page structure', 'Identify suppliers and known layouts', 'Extract purchase-order fields and product rows', 'Review extraction confidence and unsupported layouts']
  }
  if (step === 3) {
    return ['Normalize and match article codes', 'Consolidate matching product rows', 'Aggregate quantities and supported monetary values', 'Keep source POs and files for traceability']
  }
  if (step === 4) {
    return ['Inspect article codes and descriptions', 'Compare details against source documents', 'Correct inaccurate fields where supported', 'Check records that need manual review']
  }
  if (step === 5) {
    return ['Excel workbook (XLSX)', 'Comma-separated values (CSV)', 'Structured JSON data', 'Regenerated PDF report']
  }
  if (step === 6) {
    return ['Reduce repetitive manual data entry', 'Process multiple orders in one workflow', 'Organize matching products and source details', 'Continue working locally without a continuous cloud connection']
  }
  return ['Open Purchase Orders', 'Choose your PDF files', 'Process and review', 'Export a structured report']
}

export default function OnboardingTour({ onComplete, onSkip, initialStep = 0 }) {
  const [step, setStep] = useState(initialStep)
  const dialogRef = useRef(null)
  const headingRef = useRef(null)
  const current = STEPS[step]
  const isFirst = step === 0
  const isLast = step === STEPS.length - 1

  useEffect(() => {
    headingRef.current?.focus()
  }, [step])

  useEffect(() => {
    const previouslyFocused = document.activeElement
    const onKeyDown = (event) => {
      if (event.key === 'Escape') {
        event.preventDefault()
        onSkip()
        return
      }
      if (event.key === 'ArrowRight' && step < STEPS.length - 1) setStep((value) => value + 1)
      if (event.key === 'ArrowLeft' && step > 0) setStep((value) => value - 1)
      if (event.key === 'Tab') {
        const focusable = dialogRef.current?.querySelectorAll('button:not(:disabled), [href], [tabindex]:not([tabindex="-1"])')
        if (!focusable?.length) return
        const first = focusable[0]
        const last = focusable[focusable.length - 1]
        if (event.shiftKey && document.activeElement === first) {
          event.preventDefault()
          last.focus()
        } else if (!event.shiftKey && document.activeElement === last) {
          event.preventDefault()
          first.focus()
        }
      }
    }
    document.addEventListener('keydown', onKeyDown)
    return () => {
      document.removeEventListener('keydown', onKeyDown)
      if (previouslyFocused instanceof HTMLElement) previouslyFocused.focus()
    }
  }, [onSkip, step])

  return (
    <div className="onboarding-backdrop" role="presentation">
      <section
        ref={dialogRef}
        className="onboarding-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="onboarding-title"
        aria-describedby="onboarding-description"
      >
        <header className="onboarding-header">
          <div className="onboarding-brand">
            <img src="./po-mergeflow-logo.png" alt="" aria-hidden="true" />
            <span>PO MergeFlow</span>
          </div>
          <button className="onboarding-skip" type="button" onClick={onSkip}>Skip introduction</button>
        </header>

        <div className="onboarding-progress" aria-label={`Step ${step + 1} of ${STEPS.length}`}>
          {STEPS.map((item, index) => (
            <button
              key={item.id}
              type="button"
              className={index === step ? 'active' : index < step ? 'complete' : ''}
              aria-label={`Go to step ${index + 1}: ${item.title}`}
              aria-current={index === step ? 'step' : undefined}
              onClick={() => setStep(index)}
            >
              <span>{index + 1}</span>
            </button>
          ))}
        </div>

        <div className="onboarding-body" key={current.id}>
          <div className="onboarding-copy">
            <span className="onboarding-eyebrow">{current.eyebrow}</span>
            <h1 id="onboarding-title" ref={headingRef} tabIndex="-1">{current.title}</h1>
            <p id="onboarding-description">{current.description}</p>
            <ul className="onboarding-details">
              {getStepDetails(step).map((detail) => <li key={detail}>{detail}</li>)}
            </ul>
          </div>
          <Illustration step={step} />
        </div>

        <footer className="onboarding-footer">
          <button
            className="onboarding-secondary"
            type="button"
            onClick={() => setStep((value) => Math.max(0, value - 1))}
            disabled={isFirst}
          >
            Previous
          </button>
          <span className="onboarding-step-count">{String(step + 1).padStart(2, '0')} / {String(STEPS.length).padStart(2, '0')}</span>
          {isLast ? (
            <div className="onboarding-final-actions">
              <button className="onboarding-secondary" type="button" onClick={() => setStep(0)}>Replay introduction</button>
              <button className="onboarding-primary" type="button" onClick={onComplete}>Start Using PO MergeFlow</button>
            </div>
          ) : (
            <button
              className="onboarding-primary"
              type="button"
              onClick={() => setStep((value) => Math.min(STEPS.length - 1, value + 1))}
            >
              {isFirst ? 'Get Started' : 'Next'}
            </button>
          )}
        </footer>
      </section>
    </div>
  )
}
