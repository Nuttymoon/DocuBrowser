#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 James Sparenberg
"""
PDF extractor module for DocuBrowse.
Handles PDF text extraction, metadata parsing, and error handling.
"""

import os
import sys
from pathlib import Path
from typing import Dict, FrozenSet

# Try importing pdfplumber and pypdf independently.
# Both may be installed simultaneously; pdfplumber is preferred for extraction
# but pypdf is used as a lightweight pre-check (lazy-loading trailer /Size)
# to detect bloated-object PDFs that would hang pdfminer at open() time.
# HAS_* flags follow the module-level presence-check convention.
# pylint: disable=invalid-name
HAS_PDFPLUMBER = False
HAS_PYPDF = False
try:
    import pdfplumber
    HAS_PDFPLUMBER = True
except ImportError:
    pass

try:
    import pypdf
    HAS_PYPDF = True
except ImportError:
    try:
        import PyPDF2 as pypdf  # type: ignore[no-redef]
        HAS_PYPDF = True
    except ImportError:
        pass
# pylint: enable=invalid-name


MAX_PAGES = 150   # cap per-PDF to bound memory use and extraction time

# English function words excluded from auto-tags (generate_keywords).
# Enrich via FREQUENT_WORDS_BLACKLIST (comma-separated), e.g. French:
#   FREQUENT_WORDS_BLACKLIST=des,les,par,pour,une,dans,sur,avec
_DEFAULT_FREQUENT_WORDS_BLACKLIST = frozenset({
    "the", "and", "for", "that", "with", "from", "this",
})


def _frequent_words_blacklist() -> FrozenSet[str]:
    """Hardcoded stop words plus any from FREQUENT_WORDS_BLACKLIST."""
    raw = os.environ.get("FREQUENT_WORDS_BLACKLIST", "").strip()
    if not raw:
        return _DEFAULT_FREQUENT_WORDS_BLACKLIST
    extra = {w.strip().lower() for w in raw.split(",") if w.strip()}
    return _DEFAULT_FREQUENT_WORDS_BLACKLIST | extra


# Office applications embed the source filename as the PDF title, e.g.:
#   "Microsoft Word - Contract.docx"
# Strip these artifacts so they don't pollute search.
_OFFICE_PREFIXES = (
    "Microsoft Word - ",
    "Microsoft Excel - ",
    "Microsoft PowerPoint - ",
    "Microsoft Office Word - ",
    "Microsoft Office Excel - ",
    "Microsoft Office PowerPoint - ",
)
_OFFICE_SUFFIXES = frozenset(
    {".docx", ".doc", ".xlsx", ".xls", ".pptx", ".ppt",
     ".odt", ".ods", ".odp", ".rtf"}
)


def _sanitize_title(title: str) -> str:
    """Strip Office-generated prefix/extension artifacts from a PDF title."""
    if not title:
        return title
    t = title.strip()
    for prefix in _OFFICE_PREFIXES:
        if t.startswith(prefix):
            t = t[len(prefix):].strip()
            break
    suffix = Path(t).suffix.lower()
    if suffix in _OFFICE_SUFFIXES:
        t = Path(t).stem.strip()
    return t or title.strip()


def extract_pdf(pdf_path: str) -> Dict:
    """
    Extract text and metadata from a PDF file.

    Args:
        pdf_path: Path to PDF file

    Returns:
        Dictionary with keys:
        - title: str (from PDF metadata or filename)
        - author: str or None
        - text: str (extracted text, max 5000 chars — doc-level embed/synopsis)
        - snippet: str (first 500 chars)
        - pages: list of {"page": int, "text": str} (up to MAX_PAGES; for chunks)
        - page_count: int
        - success: bool
        - error: str or None (if success=False)
    """
    pdf_path = Path(pdf_path)

    if not pdf_path.exists():
        return {
            'title': pdf_path.stem,
            'author': None,
            'text': '',
            'snippet': '',
            'pages': [],
            'page_count': 0,
            'success': False,
            'error': f'File not found: {pdf_path}'
        }

    result = {
        'title':      pdf_path.stem,
        'author':     None,
        'subject':    None,
        'text':       '',
        'snippet':    '',
        'pages':      [],
        'page_count': 0,
        'doc_type':   'pdf',
        'success':    False,
        'error':      None
    }

    # PDF object count threshold: pdfminer (used by pdfplumber) builds a
    # complete object map on open(). Files with huge object counts — caused
    # by ExifTool or repeated incremental updates that don't garbage-collect
    # old objects — hang pdfminer at open() time. pypdf lazy-loads and is
    # unaffected. Pre-check /Size from the xref via pypdf; route bloated
    # files directly to pypdf to avoid the hang.
    object_count_threshold = 8000

    try:
        if HAS_PDFPLUMBER:
            use_pypdf = False
            if HAS_PYPDF:
                try:
                    # Open via a context manager so the fd is released
                    # immediately instead of waiting on GC during long scans.
                    with open(pdf_path, 'rb') as _fh:
                        obj_count = pypdf.PdfReader(_fh).trailer.get('/Size', 0)
                    if obj_count > object_count_threshold:
                        use_pypdf = True
                except (OSError, ValueError, KeyError):
                    pass  # probe failed — let pdfplumber try
            if use_pypdf:
                return _extract_pypdf(pdf_path, result)
            return _extract_pdfplumber(pdf_path, result)
        if HAS_PYPDF:
            return _extract_pypdf(pdf_path, result)
        result['error'] = 'No PDF library available (install pdfplumber or PyPDF2)'
        return result
    except (OSError, ValueError, KeyError, RuntimeError) as e:
        result['error'] = f'Extraction failed: {str(e)}'
        return result


# pylint: disable-next=too-many-branches
def _extract_pdfplumber(pdf_path: Path, result: Dict) -> Dict:
    """Extract using pdfplumber (preferred method)."""
    try:
        with pdfplumber.open(str(pdf_path)) as pdf:
            result['page_count'] = len(pdf.pages)

            # Extract metadata
            if pdf.metadata:
                result['title']   = _sanitize_title(
                    pdf.metadata.get('Title') or result['title']
                )
                result['author']  = pdf.metadata.get('Author')  or None
                result['subject'] = pdf.metadata.get('Subject') or None

            # Extract text — capped at MAX_PAGES to bound memory and time.
            # First attempt: default layout analysis.
            # If that yields nothing, retry with layout=False (skips spatial
            # analysis — faster, safer for complex/spread-layout PDFs, slightly
            # messier output but fully searchable).
            # NOTE (deferred, tracked in DECISIONS.md — "layout=False fallback
            # root cause"): investigate exact trigger for pathological behavior
            # on files like Security_of_Cloud-based_systems.pdf (439x669 pts,
            # not a spread-layout by dimension but still causes pdfplumber to
            # spin).
            pages = _pdfplumber_pages(pdf.pages[:MAX_PAGES], layout=True)
            if not any(p["text"] for p in pages):
                pages = _pdfplumber_pages(pdf.pages[:MAX_PAGES], layout=False)

            result['pages'] = pages
            full_text = '\n'.join(p['text'] for p in pages if p['text'])
            # Limit to 5000 chars to keep embeddings manageable
            result['text'] = full_text[:5000]
            result['snippet'] = full_text[:500]
            result['success'] = bool(result['text'])
            if not result['success']:
                pages_n = result['page_count']
                # Distinguish scanned (image pages) from truly broken/empty
                try:
                    has_images = bool(pdf.pages[0].images) if pdf.pages else False
                except (IndexError, AttributeError, ValueError, KeyError):
                    has_images = False
                if has_images:
                    result['success']  = True
                    result['doc_type'] = 'scanned'
                    result['text']     = '[scanned PDF — OCR required]'
                    result['snippet']  = '[scanned PDF — OCR required]'
                    result['pages']    = []
                else:
                    result['error'] = (
                        f"no text extracted from {pages_n} page(s) "
                        f"— likely DRM-protected or empty PDF"
                    )

            return result
    except (OSError, ValueError, KeyError, RuntimeError) as e:
        result['error'] = f'pdfplumber error: {str(e)}'
        return result


def _pdfplumber_pages(pages, layout: bool = True) -> list:
    """Extract per-page text dicts from a pdfplumber page sequence."""
    out = []
    for i, page in enumerate(pages, start=1):
        try:
            if layout:
                text = page.extract_text() or ''
            else:
                text = page.extract_text(layout=False) or ''
        except (ValueError, KeyError, IndexError, TypeError):
            text = ''
        out.append({"page": i, "text": text})
    return out


def _extract_pypdf(pdf_path: Path, result: Dict) -> Dict:
    """Fallback extraction using PyPDF2."""
    try:
        with open(pdf_path, 'rb') as f:
            reader = pypdf.PdfReader(f)
            result['page_count'] = len(reader.pages)

            # Extract metadata
            if reader.metadata:
                result['title']   = _sanitize_title(
                    reader.metadata.get('/Title') or result['title']
                )
                result['author']  = reader.metadata.get('/Author')  or None
                result['subject'] = reader.metadata.get('/Subject') or None

            # Extract text — capped at MAX_PAGES; keep page boundaries.
            pages = []
            for i, page in enumerate(reader.pages[:MAX_PAGES], start=1):
                try:
                    text = page.extract_text() or ''
                except (ValueError, KeyError, IndexError, TypeError):
                    text = ''
                pages.append({"page": i, "text": text})

            result['pages'] = pages
            full_text = '\n'.join(p['text'] for p in pages if p['text'])
            result['text'] = full_text[:5000]
            result['snippet'] = full_text[:500]
            result['success'] = bool(result['text'])
            if not result['success']:
                pages_n = result['page_count']
                result['error'] = (
                    f"no text extracted from {pages_n} page(s) "
                    f"— likely scanned/image-only or DRM-protected PDF"
                )

            return result
    except (OSError, ValueError, KeyError, RuntimeError) as e:
        result['error'] = f'pypdf error: {str(e)}'
        return result


def generate_keywords(text: str, title: str = '', max_keywords: int = 10) -> list:
    """
    Generate keywords from PDF text (simple heuristic).

    Args:
        text: Extracted text
        title: Document title
        max_keywords: Maximum keywords to return

    Returns:
        List of keywords (lowercase)
    """
    keywords = set()
    blacklist = _frequent_words_blacklist()
    # Strip common punctuation and PDF/template residue (e.g. "max.)").
    _punct = '.,;:()[]{}<>"\'`«»“”‘’'

    # Extract title words
    if title:
        for word in title.lower().split():
            clean = word.strip(_punct)
            if len(clean) > 3 and clean.isalpha() and clean not in blacklist:
                keywords.add(clean)

    # Extract common noun-like words (simple heuristic: frequent alphabetic tokens)
    if text:
        words = text.lower().split()
        word_freq = {}
        for word in words:
            clean = word.strip(_punct)
            if 3 <= len(clean) <= 20 and clean.isalpha():
                word_freq[clean] = word_freq.get(clean, 0) + 1

        # Get top frequent words
        for word, freq in sorted(word_freq.items(), key=lambda x: x[1], reverse=True):
            if freq >= 3 and word not in blacklist:
                keywords.add(word)
                if len(keywords) >= max_keywords:
                    break

    return sorted(list(keywords))


def _selftest() -> None:
    """Extract from a PDF given on argv[1], or print load status."""
    if len(sys.argv) > 1:
        pdf_file = sys.argv[1]
        print(f"Extracting from: {pdf_file}")
        result = extract_pdf(pdf_file)
        print(f"  Title:   {result['title']}")
        print(f"  Author:  {result['author']}")
        print(f"  Subject: {result['subject']}")
        print(f"  Pages: {result['page_count']}")
        print(f"  Doc type: {result['doc_type']}")
        print(f"  Success: {result['success']}")
        if result['error']:
            print(f"  Error: {result['error']}")
        print(f"  Text length: {len(result['text'])} chars")
        print("  Snippet (first 200 chars):")
        print(f"    {result['snippet'][:200]}...")
    else:
        print("PDF Extractor module loaded successfully")
        print(f"pdfplumber available: {HAS_PDFPLUMBER}")
        print(f"PyPDF2 available: {HAS_PYPDF}")
        print("\nUsage: python3 pdf_extractor.py <pdf_file>")
