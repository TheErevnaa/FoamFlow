#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""WP-29 / D-5: writers for the case report document.

Three outputs from one ``ReportDocument`` (see services/case_report_data.py):

* PDF  -- QTextDocument printed through QPrinter (Qt's own printer);
* DOCX -- python-docx (requirements line: ``python-docx``);
* Markdown -- ONE ``.md`` file, every image embedded as a ``data:image/png``
  URI.  No HTML output and no separate image folder are offered (D-5).

Images are always re-encoded to PNG bytes in memory, so a JPEG source still
embeds as a valid PNG and a missing/corrupt image is a loud ``ValueError``
rather than a silently empty figure.
"""
from __future__ import annotations

import base64
import html
import io
import os

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QMarginsF, QUrl
from PySide6.QtGui import QFontDatabase, QImage, QPageLayout, QPageSize, QTextDocument
from PySide6.QtPrintSupport import QPrinter

FORMATS = ('pdf', 'docx', 'md')
PAPERS = {'A4': QPageSize.PageSizeId.A4, 'Letter': QPageSize.PageSizeId.Letter}


def pngBytes(path):
    """Load an image file and return it as PNG bytes (ValueError if unreadable)."""
    image = QImage(str(path))
    if image.isNull():
        raise ValueError(f'cannot read image: {path}')
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buf, 'PNG')
    buf.close()
    return bytes(ba)


def _numbered(doc):
    for i, sec in enumerate(doc.sections, 1):
        yield i, sec


# ------------------------------------------------------------------- Markdown

def _md_cell(text):
    return str(text).replace('|', '\\|').replace('\n', ' ')


def writeMarkdown(doc, path):
    out = [f'# {doc.title}', '', doc.subtitle, '']
    if doc.notes:
        out += [doc.notes, '']
    for n, sec in _numbered(doc):
        out += [f'## {n}. {sec.title}', '']
        for b in sec.blocks:
            if b.kind == 'p':
                out += [b.text, '']
            elif b.kind == 'pre':
                out += ['```', b.text, '```', '']
            elif b.kind == 'table':
                t = b.table
                out.append('| ' + ' | '.join(_md_cell(h) for h in t.headers) + ' |')
                out.append('|' + '---|' * len(t.headers))
                for r in t.rows:
                    out.append('| ' + ' | '.join(_md_cell(c) for c in r) + ' |')
                out.append('')
            elif b.kind == 'image':
                data = base64.b64encode(_pngOf(b.image)).decode('ascii')
                out += [f'![{_md_cell(b.image.caption)}](data:image/png;base64,{data})', '',
                        f'*{b.image.caption}*', '']
    from foamflow.core_utils.atomic_io import atomic_path
    with atomic_path(path) as _tmp, open(_tmp, 'w', encoding='utf-8', newline='\n') as fh:
        fh.write('\n'.join(out))
    return path


# ----------------------------------------------------------------------- DOCX

def writeDocx(doc, path):
    import docx
    from docx.shared import Inches

    d = docx.Document()
    d.add_heading(doc.title, 0)
    d.add_paragraph(doc.subtitle)
    if doc.notes:
        d.add_paragraph(doc.notes)
    for n, sec in _numbered(doc):
        d.add_heading(f'{n}. {sec.title}', 1)
        for b in sec.blocks:
            if b.kind == 'p':
                d.add_paragraph(b.text)
            elif b.kind == 'pre':
                p = d.add_paragraph()
                run = p.add_run(b.text)
                run.font.name = 'Courier New'
            elif b.kind == 'table':
                t = b.table
                ncol = max(1, len(t.headers))
                table = d.add_table(rows=1, cols=ncol)
                table.style = 'Table Grid'
                for i, h in enumerate(t.headers):
                    table.rows[0].cells[i].text = str(h)
                for r in t.rows:
                    cells = table.add_row().cells
                    for i in range(ncol):
                        cells[i].text = str(r[i]) if i < len(r) else ''
            elif b.kind == 'image':
                d.add_picture(io.BytesIO(_pngOf(b.image)), width=Inches(5.5))
                d.add_paragraph(b.image.caption)
    d.save(str(path))
    return path


# ------------------------------------------------------------------------ PDF

def _html(doc, qdoc):
    e = html.escape
    h = ['<html><body style="font-family:Arial;font-size:10pt">',
         f'<h1>{e(doc.title)}</h1><p>{e(doc.subtitle)}</p>']
    if doc.notes:
        h.append(f'<p>{e(doc.notes)}</p>')
    nimg = 0
    for n, sec in _numbered(doc):
        h.append(f'<h2>{n}. {e(sec.title)}</h2>')
        for b in sec.blocks:
            if b.kind == 'p':
                h.append(f'<p>{e(b.text)}</p>')
            elif b.kind == 'pre':
                h.append(f'<pre>{e(b.text)}</pre>')
            elif b.kind == 'table':
                t = b.table
                h.append('<table border="1" cellspacing="0" cellpadding="3" width="100%"><tr>'
                         + ''.join(f'<th align="left">{e(str(x))}</th>' for x in t.headers) + '</tr>')
                for r in t.rows:
                    h.append('<tr>' + ''.join(f'<td>{e(str(x))}</td>' for x in r) + '</tr>')
                h.append('</table>')
            elif b.kind == 'image':
                nimg += 1
                image = QImage()
                image.loadFromData(_pngOf(b.image), 'PNG')
                name = f'foamflow-report-image-{nimg}'
                qdoc.addResource(QTextDocument.ResourceType.ImageResource, QUrl(name), image)
                width = min(450, image.width())
                h.append(f'<p><img src="{name}" width="{width}"><br><i>{e(b.image.caption)}</i></p>')
    h.append('</body></html>')
    return ''.join(h)


_FALLBACK_FONTS = (
    'C:/Windows/Fonts/arial.ttf', 'C:/Windows/Fonts/segoeui.ttf',
    '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf', '/Library/Fonts/Arial.ttf')


def _ensureFonts():
    """The Qt 'offscreen' platform on Windows has no fonts, and a PDF made
    without any font has no text at all.  Register a system font file then."""
    if QFontDatabase.families():
        return
    for f in _FALLBACK_FONTS:
        if os.path.isfile(f) and QFontDatabase.addApplicationFont(f) >= 0:
            return


def writePdf(doc, path, paper='A4'):
    _ensureFonts()
    printer = QPrinter(QPrinter.PrinterMode.HighResolution)
    printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
    printer.setOutputFileName(str(path))
    printer.setPageLayout(QPageLayout(QPageSize(PAPERS.get(paper, PAPERS['A4'])),
                                      QPageLayout.Orientation.Portrait, QMarginsF(15, 15, 15, 15),
                                      QPageLayout.Unit.Millimeter))
    qdoc = QTextDocument()
    qdoc.setHtml(_html(doc, qdoc))
    qdoc.print_(printer)
    return path


def writeReport(doc, fmt, path, paper='A4'):
    """Write ``doc`` as ``fmt`` ('pdf' | 'docx' | 'md') to ``path``."""
    fmt = fmt.lower()
    if fmt == 'pdf':
        return writePdf(doc, path, paper)
    if fmt == 'docx':
        return writeDocx(doc, path)
    if fmt in ('md', 'markdown'):
        return writeMarkdown(doc, path)
    raise ValueError(f'unsupported report format: {fmt}')


def previewHtml(doc, qdoc):
    """The same rich text the PDF prints, for the Preview dialog.  Images are
    registered as resources of ``qdoc`` (a QTextDocument, e.g. a QTextBrowser's)."""
    return _html(doc, qdoc)


def _pngOf(image):
    """The picture's PNG bytes: drawn for the report (``data``) or read from its file."""
    return image.data or pngBytes(image.path)
