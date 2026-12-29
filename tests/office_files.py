"""Makes the Word and PDF files the tests upload."""

import io
from collections.abc import Sequence
from html import escape
from zipfile import ZipFile

from fpdf import FPDF

_WORD = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_PACKAGE = "http://schemas.openxmlformats.org/package/2006"
_OFFICE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"

type Rows = Sequence[Sequence[str]]


def word(heading: str, paragraphs: Sequence[str], rows: Rows = (), *, extra: str = "") -> bytes:
    """Return a .docx: a heading, paragraphs, a table and extra WordprocessingML."""

    def paragraph(text: str, style: str = "") -> str:
        properties = f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>' if style else ""
        return f"<w:p>{properties}<w:r><w:t>{escape(text)}</w:t></w:r></w:p>"

    table = "".join(f"<w:tr>{''.join(f'<w:tc>{paragraph(cell)}</w:tc>' for cell in row)}</w:tr>" for row in rows)
    body = paragraph(heading, "Heading1") + "".join(map(paragraph, paragraphs)) + extra + f"<w:tbl>{table}</w:tbl>"
    parts = {
        "[Content_Types].xml": f'<Types xmlns="{_PACKAGE}/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/></Types>',
        "_rels/.rels": f'<Relationships xmlns="{_PACKAGE}/relationships">'
        f'<Relationship Id="r1" Type="{_OFFICE}/officeDocument" Target="word/document.xml"/></Relationships>',
        "word/document.xml": f'<w:document xmlns:w="{_WORD}"><w:body>{body}</w:body></w:document>',
    }
    file = io.BytesIO()
    with ZipFile(file, "w") as package:
        for name, content in parts.items():
            package.writestr(name, content)
    return file.getvalue()


def pdf(heading: str, paragraphs: Sequence[str], rows: Rows = (), *, password: str = "") -> bytes:
    """Return a .pdf with the same."""
    file = FPDF()
    if password:
        file.set_encryption(owner_password=password, user_password=password)
    file.add_page()
    file.set_font("Helvetica", "B", 16)
    file.multi_cell(0, 10, heading, new_x="LMARGIN", new_y="NEXT")
    file.set_font("Helvetica", size=11)
    for text in paragraphs:
        file.ln(6)
        file.multi_cell(0, 6, text, new_x="LMARGIN", new_y="NEXT")
    file.ln(6)
    if rows:
        with file.table() as table:
            for row in rows:
                table.row(row)
    return bytes(file.output())
