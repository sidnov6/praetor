"""Document parsing / layout extraction.

Handles the formats in our sample VDR (markdown, text, CSV, JSON, PDF). CSVs are
rendered to a readable text table so figures survive into chunks. Production
swap for scans and complex tables: Azure Document Intelligence (same output
contract: raw text + metadata)."""
from __future__ import annotations

import csv
import io
from pathlib import Path


def parse_file(path: Path) -> dict:
    suffix = path.suffix.lower()
    try:
        if suffix in (".md", ".txt"):
            text = path.read_text(errors="ignore")
        elif suffix == ".csv":
            text = _csv_to_text(path)
        elif suffix == ".json":
            text = path.read_text(errors="ignore")
        elif suffix == ".pdf":
            text = _pdf_to_text(path)
        elif suffix in (".docx", ".docm"):
            text = _docx_to_text(path)
        else:
            text = path.read_text(errors="ignore")
    except Exception as e:  # pragma: no cover
        text = f"[unpar;able: {e}]"
    return {"text": text, "meta": {"suffix": suffix, "bytes": path.stat().st_size}}


def _csv_to_text(path: Path) -> str:
    rows = list(csv.reader(path.read_text(errors="ignore").splitlines()))
    if not rows:
        return ""
    out = [f"# Table: {path.stem}"]
    header = rows[0]
    out.append(" | ".join(header))
    for r in rows[1:]:
        out.append(" | ".join(r))
    return "\n".join(out)


def _pdf_to_text(path: Path) -> str:
    try:
        from pypdf import PdfReader
        reader = PdfReader(str(path))
        return "\n\n".join((page.extract_text() or "") for page in reader.pages)
    except Exception as e:  # pragma: no cover
        return f"[pdf parse failed: {e}]"


def _docx_to_text(path: Path) -> str:
    """Dependency-free .docx text extraction: unzip and pull text out of
    word/document.xml. Paragraphs (<w:p>) become newlines, tabs from <w:tab/>."""
    import re
    import zipfile
    try:
        with zipfile.ZipFile(path) as zf:
            xml = zf.read("word/document.xml").decode("utf-8", errors="ignore")
    except Exception as e:  # pragma: no cover
        return f"[docx parse failed: {e}]"
    xml = re.sub(r"</w:p>", "\n", xml)
    xml = re.sub(r"<w:tab[^>]*/>", "\t", xml)
    xml = re.sub(r"<w:br[^>]*/>", "\n", xml)
    text = re.sub(r"<[^>]+>", "", xml)
    import html as _html
    text = _html.unescape(text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n\s*\n\s*\n+", "\n\n", text)
    return text.strip()


def csv_rows(path: Path) -> list[dict]:
    """Structured access to a CSV (for FISCUS numeric analysis)."""
    text = path.read_text(errors="ignore")
    return list(csv.DictReader(io.StringIO(text)))
