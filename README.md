<div align="center">

# PO Merge Flow

### Turn purchase-order PDFs into one product-level report.

Review, reconcile, and export products consolidated across multiple purchase orders. PDF processing runs locally in the desktop and Android apps.

[![Latest release](https://img.shields.io/github/v/release/mthuhidislamratin/PO-Merge-Flow?label=latest%20release)](https://github.com/mthuhidislamratin/PO-Merge-Flow/releases)
![Platforms](https://img.shields.io/badge/platform-Windows%20%7C%20Android-5267df)
![PDF processing](https://img.shields.io/badge/processing-local-238636)

</div>

---

## What it does

PO Merge Flow extracts product rows from purchase-order PDFs, matches products by article code, and combines matching rows into a report. Use it to compare orders, review totals, and export consolidated data without manually copying rows between documents.

**Supported report formats:** Excel, CSV, JSON, and PDF.

## How it works

```mermaid
flowchart LR
    A[Select purchase-order PDFs] --> B[Validate and stage files]
    B --> C[Identify supplier and parse rows]
    C --> D[Normalize article codes]
    D --> E[Combine matching products]
    E --> F[Review results and source references]
    F --> G[Export report]
```

1. **Add documents.** Select one or more PDF purchase orders. The app validates file and batch limits before processing.
2. **Extract product rows.** A supplier-aware parser reads supported layouts and keeps each row connected to its source file, page, and PO number.
3. **Match products.** Article codes are normalized and used to group matching items. Codes are kept as text, and products appearing only once are retained. Similar descriptions alone are not used to match products.
4. **Review the batch.** Inspect quantities, prices, VAT, amounts, and source references. Missing numeric values are set to zero and flagged for review.
5. **Export.** Download a product-level report in Excel, CSV, JSON, or PDF.

## Supported documents and limits

Parser support includes **ACI, Fresh, Best Buy, Agora, and Shopno-style** purchase orders. Supplier layouts vary, so review extracted rows against their source PDFs before relying on totals.

| Limit | Maximum |
| --- | ---: |
| PDFs per batch | 100 |
| File size | 25 MB per PDF |
| Total batch size | 500 MB |

Scanned/image-only PDFs may need OCR. On Windows, OCR is attempted only if Tesseract and the required language data are installed; OCR is not bundled by default. Android does not support OCR-based extraction. Foodie Mart layouts have not been validated on Android.

## Apps and architecture

| Platform | App and processing |
| --- | --- |
| Windows | Electron desktop app with a locally bundled Python/FastAPI processing backend |
| Android | Tauri app with an on-device Rust PDF parser |

The app does not send PDFs to a hosted processing service. Platform implementations differ: for example, Windows can use optional Tesseract OCR, while Android currently parses supported text-based PDF tables only.

## Get the app

Download the latest available installer from [GitHub Releases](https://github.com/mthuhidislamratin/PO-Merge-Flow/releases).

On Windows, run the setup installer and follow its prompts. To upgrade, run the newer installer and keep the existing installation location; local app data is preserved.

## Run from source on Windows

### Requirements

- Windows 10 or 11
- Node.js and npm
- Python 3.12
- Microsoft Edge WebView2 Runtime

Create the backend environment and install its requirements:

```powershell
cd backend
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
cd ..
```

For browser-based development, run the local API and frontend in separate PowerShell windows:

```powershell
start-backend.cmd
```

```powershell
cd frontend
npm install
npm run dev
```

Open <http://localhost:5173>. The development API is available at <http://127.0.0.1:5174>, with interactive API documentation at <http://127.0.0.1:5174/docs>.

To build and launch the Electron app, install the root dependencies and use the project scripts:

```powershell
npm install
npm start
```

The `start` script runs the build first. Windows normally includes WebView2; if it is missing, install the [Microsoft Edge WebView2 Evergreen Runtime](https://developer.microsoft.com/microsoft-edge/webview2/).

## Build Android

Install the Android SDK, Android NDK, Java 21, and the required Rust Android targets. Initialize the Android project once, then build a debug APK:

```powershell
npm --prefix frontend run android:init
npm run android:apk
```

## Build and publish a release

This is a desktop/mobile application, not an npm library. Keep `"private": true` in `package.json` and do not run `npm publish`; that command publishes a package to the npm registry.

To publish the installable app on GitHub, use the combined release command. It builds the Windows installer and signed Android APK, then creates a GitHub release:

```powershell
npm run release:all
```

The script increments the patch version and requires GitHub CLI (`gh`) to be installed and authenticated with `gh auth login`. Keep the Android signing key safe; future Android updates must use the same key.

## Data and review notes

- Supplier templates and registry data are stored locally.
- Unknown layouts and heuristic confidence results need human review.
- Check extracted rows and totals against the original purchase orders before using reports for financial decisions.
- Exported PDFs are regenerated reports; they do not reproduce the original supplier document's branding or page design.

## Technology

- React and Vite
- Electron and Python/FastAPI for Windows
- Tauri and Rust for Android
- Local supplier registry and parser workflows
