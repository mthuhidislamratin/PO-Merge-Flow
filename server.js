const express = require('express');
const multer = require('multer');
const { PDFParse } = require('pdf-parse');

const app = express();
const upload = multer({ storage: multer.memoryStorage() });

function normalizeArticleCode(value = '') {
  return String(value)
    .trim()
    .replace(/[,\n\r]/g, '')
    .replace(/\u00a0/g, '')
    .replace(/\s+/g, '');
}

function normalizeDescription(value = '') {
  return String(value)
    .replace(/\r/g, ' ')
    .replace(/\n/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();
}

function parseNumber(value) {
  if (value === undefined || value === null || value === '') return 0;
  const normalized = String(value).replace(/,/g, '').replace(/[^0-9.\-]/g, '');
  const parsed = Number(normalized);
  return Number.isFinite(parsed) ? parsed : 0;
}

function extractRowsFromPdfText(pdfText) {
  const rows = [];
  const lines = pdfText.split(/\r?\n/);

  for (const line of lines) {
    const cleaned = line.replace(/\s+/g, ' ').trim();
    if (!cleaned) continue;

    const match = cleaned.match(/^\s*(\d+(?:\.\d+)?)\s+([A-Za-z0-9\-\/\.\(\)\s]+?)\s+(\d+(?:\.\d+)?)\s+(EA|KG|PCS|BOX|PKT|SET|LTR)\s+(\d+(?:\.\d+)?)\s+(\d+(?:\.\d+)?)\s+(\d+(?:\.\d+)?)\s+(\d+(?:\.\d+)?)\s+(\d+(?:\.\d+)?)\s*$/i);

    if (!match) continue;

    const [, serial, description, quantity, uom, purchasePrice, unitVat, netPrice, totalVat, totalAmount] = match;
    const articleMatch = cleaned.match(/\b(\d{5,})\b/);

    if (!articleMatch) continue;

    rows.push({
      row_id: `${articleMatch[1]}-${serial}`,
      article_code: articleMatch[1],
      article_code_normalized: normalizeArticleCode(articleMatch[1]),
      article_description_original: normalizeDescription(description),
      article_description_normalized: normalizeDescription(description),
      quantity: parseNumber(quantity),
      uom,
      purchase_price: parseNumber(purchasePrice),
      unit_vat: parseNumber(unitVat),
      net_price: parseNumber(netPrice),
      total_vat: parseNumber(totalVat),
      total_amount: parseNumber(totalAmount),
      source_file: 'uploaded-pdf',
      source_page: 1,
      po_number: 'N/A',
      confidence: 0.94,
      warnings: [],
    });
  }

  return rows;
}

function consolidateRows(rows) {
  const grouped = new Map();

  for (const row of rows) {
    const key = row.article_code_normalized || row.article_code;
    if (!grouped.has(key)) {
      grouped.set(key, {
        article_code: row.article_code,
        article_code_normalized: key,
        article_description: row.article_description_original,
        total_qty: 0,
        uom: row.uom,
        unit_price: 0,
        unit_vat: 0,
        net_price: 0,
        total_vat: 0,
        total_amount: 0,
        source_count: 0,
        status: 'Single',
        source_files: new Set(),
        source_po_numbers: new Set(),
        warnings: new Set(),
        source_row_ids: [],
      });
    }

    const item = grouped.get(key);
    item.total_qty += Number(row.quantity || 0);
    item.total_vat += Number(row.total_vat || 0);
    item.total_amount += Number(row.total_amount || 0);
    item.unit_price += Number(row.purchase_price || 0);
    item.unit_vat += Number(row.unit_vat || 0);
    item.net_price += Number(row.net_price || 0);
    item.source_files.add(row.source_file);
    item.source_po_numbers.add(row.po_number);
    item.source_row_ids.push(row.row_id);
    item.source_count += 1;
    item.article_description = item.article_description || row.article_description_original;
  }

  const consolidated = [];
  for (const item of grouped.values()) {
    const merged = item.source_count > 1;
    const divisor = merged ? item.source_count : 1;

    const finalItem = {
      article_code: item.article_code,
      article_code_normalized: item.article_code_normalized,
      article_description: item.article_description,
      total_qty: Number(item.total_qty.toFixed(2)),
      uom: item.uom,
      unit_price: Number((item.unit_price / divisor).toFixed(2)),
      unit_vat: Number((item.unit_vat / divisor).toFixed(2)),
      net_price: Number((item.net_price / divisor).toFixed(2)),
      total_vat: Number(item.total_vat.toFixed(2)),
      total_amount: Number(item.total_amount.toFixed(2)),
      source_count: item.source_count,
      status: merged ? 'Merged' : 'Single',
      source_files: [...item.source_files],
      source_po_numbers: [...item.source_po_numbers],
      warnings: [...item.warnings],
      source_row_ids: item.source_row_ids,
    };

    consolidated.push(finalItem);
  }

  return consolidated.sort((a, b) => String(a.article_code).localeCompare(String(b.article_code)));
}

app.use(express.json());

app.post('/api/processing/consolidate', upload.array('files', 20), async (req, res) => {
  try {
    const files = req.files || [];
    const allRows = [];

    for (const file of files) {
      const parser = new PDFParse({ data: file.buffer });
      const pdfData = await parser.getText();
      const extracted = extractRowsFromPdfText(pdfData.text);
      allRows.push(...extracted.map((row) => ({ ...row, source_file: file.originalname })));
    }

    const consolidated = consolidateRows(allRows);

    res.json({
      message: 'PDF extraction and consolidation completed.',
      files_processed: files.map((file) => file.originalname),
      extracted_rows: allRows.length,
      consolidated_rows: consolidated.length,
      result: consolidated,
    });
  } catch (error) {
    res.status(500).json({
      message: 'PDF processing failed.',
      error: error.message,
    });
  }
});

const port = process.env.PORT || 4000;
app.listen(port, () => {
  console.log(`PDF merger service listening on http://localhost:${port}`);
});
