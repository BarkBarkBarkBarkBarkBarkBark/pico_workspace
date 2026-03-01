# PDF ingestion (machine_context)

This folder contains **LLM-friendly** versions of PDFs from `human_context/`.

Each ingested document becomes a self-contained folder with:
- `markdown/document.md` — one per-document Markdown file with `## Page N $$special note$$` markers
- `images/` — extracted embedded images referenced from the Markdown
- `manifest.json` — machine-readable metadata (source path, sha256, page count, per-page stats)

## Typical procedure

1. Ensure your virtualenv is active and dependencies are installed:

```bash
source .venv/bin/activate
python -m pip install -r requirements.txt
```

2. Run the ingestion tool:

```bash
python tools/ingest_pdf_pymupdf.py \
  --pdf human_context/WS2812B_RGBIC_LED_Strip.pdf \
  --out machine_context/ingested/ws2812b_rgbic_led_strip \
  --note '$$special note$$'
```

Optional OCR fallback (for scanned / low-text pages):

```bash
python tools/ingest_pdf_pymupdf.py \
  --pdf human_context/WS2812B_RGBIC_LED_Strip.pdf \
  --out machine_context/ingested/ws2812b_rgbic_led_strip \
  --note '$$special note$$' \
  --ocr
```

Notes on OCR:
- OCR requires `pytesseract` + `Pillow` (Python packages) and `tesseract` installed on your system.
- If OCR deps are missing, the script will still ingest text+images; it will just skip OCR.

## Currently ingested

- WS2812B RGBIC LED strip: `ws2812b_rgbic_led_strip/`
- 37-in-1 sensors & actuators: `37_in_1_sensors_actuators/`
- Pico 2 W pinout: `pico_2_w_pinout/`
