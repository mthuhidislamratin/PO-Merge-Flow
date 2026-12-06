import React from 'react'
import './DocumentIntelligenceResults.css'

const confidenceFields = [
  ['Supplier match', 'supplierConfidence'],
  ['Table detection', 'tableConfidence'],
  ['Column extraction', 'columnConfidence'],
  ['Totals validation', 'totalConfidence'],
]

function DocumentIntelligenceResults({ documents, onProcessOnce, onTrainSupplier, processedOnce = {} }) {
  if (!documents.length) return null

  return (
    <section className="intelligence-results" aria-labelledby="intelligence-results-title">
      <header className="intelligence-heading">
        <div>
          <h2 id="intelligence-results-title">Document recognition</h2>
          <p>Supplier and extraction diagnostics for this batch.</p>
        </div>
        <p className="intelligence-score-note">Scores are estimates; unmeasured checks are shown as —.</p>
      </header>

      <div className="intelligence-documents">
        {documents.map((document) => {
          const supplier = document.supplier || {}
          const confidence = document.confidence || {}
          const hasError = Boolean(document.error)
          const isUnknown = supplier.status === 'UNKNOWN'
          const detectedColumns = Object.keys(document.detectedColumns || {})
          const learning = document.learning || {}

          return (
            <article className="intelligence-document" key={`${document.filename}-${document.parser?.selected || 'unknown'}`}>
              <div className="intelligence-document-heading">
                <div>
                  <h3>{supplier.supplier || 'Supplier not recognized'}</h3>
                  <p>{document.filename} · {document.documentType || document.document_type || 'Unknown document type'} PDF · {document.pageCount ?? document.page_count ?? '-'} pages</p>
                </div>
                <span className={`intelligence-status${hasError ? ' has-error' : isUnknown ? ' is-unknown' : ''}`}>
                  {hasError ? 'Analysis failed' : isUnknown ? 'Unknown supplier' : learning.status === 'registered_match' ? 'Registered supplier' : 'Supported template'}
                </span>
              </div>

              {hasError && <p className="intelligence-error" role="alert">{document.error}</p>}

              <div className="intelligence-score-grid" aria-label="Confidence scores">
                {confidenceFields.map(([label, field]) => (
                  <div key={field}>
                    <span>{label}</span>
                    <strong>{Number.isFinite(confidence[field]) ? `${Math.round(confidence[field])}%` : '—'}</strong>
                  </div>
                ))}
                <div className="intelligence-overall">
                  <span>Overall</span>
                  <strong>{Number.isFinite(confidence.overallConfidence) ? `${Math.round(confidence.overallConfidence)}%` : '—'}</strong>
                </div>
              </div>

              <p className="intelligence-parser">
                Strategy: {document.parser?.selected || 'Generic discovery'} · {document.parser?.rowsExtracted ?? 0} rows
                {document.parser?.fallbackUsed ? ' · fallback used' : ''}
                {' · '}OCR: {document.ocr?.status || 'not reported'}
              </p>

              {document.parserCandidateReport?.supplierTemplateAppliedToExtraction === false && (
                <p className="intelligence-evidence">
                  The supplier was identified from its registered layout. Android still uses its built-in heuristic for row extraction; saved mappings are not applied to extracted values.
                </p>
              )}

              {document.parserCandidateReport?.activation?.automaticallyActivated && (
                <p className="intelligence-evidence" role="status">
                  {document.parserCandidateReport.activation.status === 'activated'
                    ? 'A parser was activated automatically from this candidate report.'
                    : 'This parser was activated automatically from an earlier candidate report.'}
                  {' '}Verify extracted rows and totals against the source PDF; this template has no human-validated accuracy history.
                </p>
              )}

              {supplier.detectionReasons?.length > 0 && (
                <p className="intelligence-evidence"><strong>Detection evidence:</strong> {supplier.detectionReasons.join(' · ')}</p>
              )}

              {learning.status === 'registered_match' && (
                <p className="intelligence-learning-match">
                  Matched registered supplier {learning.supplier?.supplierName} v{learning.supplier?.parserVersion}
                  {' · '}{Number.isFinite(learning.similarity) ? `${Math.round(learning.similarity)}% column match` : 'column match'}
                  {' · '}{learning.supplier?.totalMatches || 0} prior match(es)
                </p>
              )}
              {learning.status === 'suggested_candidate' && (
                <p className="intelligence-learning-match">
                  Similar to {learning.suggestedSupplier?.supplierName || 'a saved supplier candidate'}
                  {' · '}{learning.similarity}% similarity. Confirm the layout before using it as a parser.
                </p>
              )}

              {isUnknown && (
                <div className="intelligence-unknown-actions">
                  <p>This PDF is unsupported. Keep a one-time extraction or train a reusable template.</p>
                  {document.parserCandidateReport?.activation?.reason && (
                    <p className="intelligence-evidence" role="status">
                      Parser not activated: {document.parserCandidateReport.activation.reason}
                    </p>
                  )}
                  {processedOnce[document.filename] ? (
                    <p className="intelligence-one-time-confirmation" role="status">
                      {document.parser?.rowsExtracted
                        ? `Kept ${document.parser.rowsExtracted} extracted row(s) for this batch only. No supplier template was saved.`
                        : 'One-time extraction was attempted. No supplier template was saved.'}
                    </p>
                  ) : (
                    <div className="intelligence-action-row">
                      <button
                        type="button"
                        className="secondary-btn"
                        onClick={() => onProcessOnce?.(document)}
                      >
                        Process Once
                      </button>
                      <button
                        type="button"
                        className="primary-btn"
                        onClick={() => onTrainSupplier?.(document)}
                      >
                        Train Supplier
                      </button>
                    </div>
                  )}
                  <details className="intelligence-discovery">
                    <summary>View detection details</summary>
                    <p><strong>Recognition strategy:</strong> {document.parserCandidateReport?.parserName || 'Unknown'}</p>
                    <p><strong>Detected columns:</strong> {detectedColumns.length ? detectedColumns.join(', ') : 'None confidently detected'}</p>
                    {document.possibleHeaders?.length > 0 && (
                      <p><strong>Possible headers:</strong> {document.possibleHeaders.join(' · ')}</p>
                    )}
                    {document.sampleRows?.length > 0 && (
                      <ul aria-label="Sample rows found">
                        {document.sampleRows.map((row, index) => <li key={`${index}-${row.text}`}>{row.text}</li>)}
                      </ul>
                    )}
                  </details>
                </div>
              )}
            </article>
          )
        })}
      </div>
    </section>
  )
}

export default DocumentIntelligenceResults
