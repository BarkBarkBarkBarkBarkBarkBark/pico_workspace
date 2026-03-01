#!/usr/bin/env python3
"""Ingest a PDF into an LLM-friendly folder (Markdown + extracted images).

Default behavior:
- Writes ONE per-document Markdown file with page headers.
- Extracts embedded raster images per page and references them from Markdown.
- Writes a machine-readable manifest.json with metadata.

OCR fallback:
- If a page yields little/no text and pytesseract+Pillow are available, renders the
  page and OCRs it.

Usage:
  python tools/ingest_pdf_pymupdf.py \
    --pdf human_context/WS2812B_RGBIC_LED_Strip.pdf \
    --out machine_context/ingested/ws2812b_rgbic_led_strip \
    --note "$$special note$$"
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import fitz  # PyMuPDF


@dataclass(frozen=True)
class ExtractedImage:
    page: int
    index: int
    xref: int
    ext: str
    filename: str
    width: Optional[int] = None
    height: Optional[int] = None


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def safe_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)


def extract_page_text_blocks(page: fitz.Page) -> str:
    # Layout-aware reading order: sort blocks top-to-bottom, left-to-right.
    blocks = page.get_text("blocks")  # (x0, y0, x1, y1, text, block_no, block_type)
    # Some PDFs have floating blocks; this heuristic is still usually better
    # than naive page.get_text("text").
    blocks_sorted = sorted(blocks, key=lambda b: (round(b[1], 1), round(b[0], 1)))
    parts: list[str] = []
    for b in blocks_sorted:
        text = (b[4] or "").strip()
        if not text:
            continue
        parts.append(text)
    return "\n\n".join(parts).strip()


def try_ocr_page(page: fitz.Page, dpi: int = 200) -> Optional[str]:
    try:
        import pytesseract  # type: ignore
        from PIL import Image  # type: ignore
    except Exception:
        return None

    # Render to RGB image for OCR.
    matrix = fitz.Matrix(dpi / 72.0, dpi / 72.0)
    pix = page.get_pixmap(matrix=matrix, alpha=False)

    # Convert pixmap bytes to PIL Image.
    mode = "RGB" if pix.n < 4 else "RGBA"
    img = Image.frombytes(mode, [pix.width, pix.height], pix.samples)

    try:
        text = pytesseract.image_to_string(img)
    except Exception:
        return None

    text = (text or "").strip()
    return text if text else None


def extract_images_from_page(
    doc: fitz.Document,
    page: fitz.Page,
    page_number_1based: int,
    images_dir: Path,
) -> list[ExtractedImage]:
    extracted: list[ExtractedImage] = []
    images = page.get_images(full=True)

    for idx, img in enumerate(images, start=1):
        xref = int(img[0])
        try:
            payload = doc.extract_image(xref)
        except Exception:
            continue

        ext = (payload.get("ext") or "bin").lower()
        img_bytes = payload.get("image")
        if not isinstance(img_bytes, (bytes, bytearray)):
            continue

        width = payload.get("width")
        height = payload.get("height")
        filename = f"page_{page_number_1based:03d}_img_{idx:03d}_xref_{xref}.{ext}"
        out_path = images_dir / filename
        safe_write_bytes(out_path, bytes(img_bytes))

        extracted.append(
            ExtractedImage(
                page=page_number_1based,
                index=idx,
                xref=xref,
                ext=ext,
                filename=filename,
                width=int(width) if isinstance(width, int) else None,
                height=int(height) if isinstance(height, int) else None,
            )
        )

    return extracted


def ocr_available() -> bool:
    try:
        import pytesseract  # noqa: F401 # type: ignore
        from PIL import Image  # noqa: F401 # type: ignore
    except Exception:
        return False

    # pytesseract also requires the external `tesseract` binary.
    return shutil.which("tesseract") is not None


def main() -> int:
    parser = argparse.ArgumentParser(description="Ingest a PDF into machine_context")
    parser.add_argument("--pdf", required=True, help="Path to PDF")
    parser.add_argument("--out", required=True, help="Output folder")
    parser.add_argument(
        "--note",
        default="$$special note$$",
        help="Literal note appended to each page header",
    )
    parser.add_argument(
        "--ocr",
        action="store_true",
        help="Enable OCR fallback (requires pytesseract + Pillow + tesseract installed)",
    )
    parser.add_argument(
        "--ocr-dpi",
        type=int,
        default=200,
        help="DPI for page render when OCRing",
    )
    parser.add_argument(
        "--min-text-chars",
        type=int,
        default=40,
        help="If extracted text is shorter, optionally OCR",
    )

    args = parser.parse_args()

    if args.ocr and not ocr_available():
        print(
            "WARNING: --ocr was requested but OCR dependencies are missing "
            "(requires pytesseract + Pillow and the 'tesseract' executable). "
            "Continuing with OCR disabled.",
            file=sys.stderr,
        )
        args.ocr = False

    pdf_path = Path(args.pdf).expanduser().resolve()
    out_dir = Path(args.out).expanduser().resolve()
    markdown_dir = out_dir / "markdown"
    images_dir = out_dir / "images"
    markdown_dir.mkdir(parents=True, exist_ok=True)
    images_dir.mkdir(parents=True, exist_ok=True)

    if not pdf_path.exists():
        raise FileNotFoundError(str(pdf_path))

    # For reproducibility.
    pdf_sha256 = sha256_file(pdf_path)
    extracted_at = datetime.now(timezone.utc).isoformat()

    doc = fitz.open(pdf_path)

    # Build per-document Markdown.
    md_lines: list[str] = []
    md_lines.append(f"# {pdf_path.stem}")
    md_lines.append("")
    md_lines.append(f"Source: {os.path.relpath(pdf_path, out_dir)}")
    md_lines.append(f"SHA256: {pdf_sha256}")
    md_lines.append("")

    manifest: dict[str, Any] = {
        "source": {
            "path": str(pdf_path),
            "sha256": pdf_sha256,
            "extracted_at": extracted_at,
        },
        "output": {
            "root": str(out_dir),
            "markdown": str(markdown_dir),
            "images": str(images_dir),
        },
        "pdf_metadata": doc.metadata or {},
        "page_count": doc.page_count,
        "pages": [],
    }

    for page_index in range(doc.page_count):
        page_num = page_index + 1
        page = doc.load_page(page_index)

        md_lines.append(f"## Page {page_num} {args.note}")
        md_lines.append("")

        text = extract_page_text_blocks(page)
        used_ocr = False

        if args.ocr and len(text) < int(args.min_text_chars):
            ocr_text = try_ocr_page(page, dpi=int(args.ocr_dpi))
            if ocr_text:
                text = ocr_text
                used_ocr = True

        if text:
            md_lines.append(text)
            md_lines.append("")
        else:
            md_lines.append("(No text extracted)")
            md_lines.append("")

        extracted_images = extract_images_from_page(doc, page, page_num, images_dir)
        if extracted_images:
            md_lines.append("### Images")
            md_lines.append("")
            for img in extracted_images:
                rel = os.path.relpath(images_dir / img.filename, markdown_dir)
                dims = (
                    f" ({img.width}x{img.height})"
                    if img.width and img.height
                    else ""
                )
                md_lines.append(
                    f"![Page {img.page} image {img.index} xref {img.xref}{dims}]({rel})"
                )
            md_lines.append("")

        manifest["pages"].append(
            {
                "page": page_num,
                "text_chars": len(text),
                "used_ocr": used_ocr,
                "images": [
                    {
                        "page": img.page,
                        "index": img.index,
                        "xref": img.xref,
                        "ext": img.ext,
                        "filename": img.filename,
                        "width": img.width,
                        "height": img.height,
                    }
                    for img in extracted_images
                ],
            }
        )

        md_lines.append("---")
        md_lines.append("")

    # Write outputs.
    doc_md_path = markdown_dir / "document.md"
    doc_md_path.write_text("\n".join(md_lines).rstrip() + "\n", encoding="utf-8")

    manifest_path = out_dir / "manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
