"""Reads the text of every kind of file the knowledge base takes, as Markdown."""

import io
import logging
import re
from collections.abc import Callable
from pathlib import PurePosixPath
from zipfile import BadZipFile, ZipFile

import mammoth
from pypdf import PdfReader

from knowledge_base.documents.web_page import page_to_markdown
from knowledge_base.ingestion.ingest_files import UnreadableFileError

# It logs what it finds wrong in a file, which could repeat its text.
logging.getLogger("pypdf").setLevel(logging.CRITICAL)

# A small file can unpack to one that fills the memory.
_LARGEST_UNPACKED_BYTES = 100 * 1024 * 1024
_MOST_PAGES = 2000

_COLUMN_GAP = re.compile(r" {2,}")
_COLUMN_SEPARATOR = " | "


class FileText:
    """Implements ingestion.ingest_files.TextReader."""

    def can_read(self, name: str) -> bool:
        """Report whether files named like this can be read."""
        return _suffix(name) in _READERS

    def read(self, name: str, content: bytes) -> str:
        """Return the file's text, or raise UnreadableFileError with the reason."""
        try:
            return _READERS[_suffix(name)](content)
        except UnreadableFileError:
            raise
        except Exception as err:
            # The libraries fail in many ways on a damaged file. Its text must not get into the logs.
            message = "damaged, or not the kind of file its name says"
            raise UnreadableFileError(message) from err


def _suffix(name: str) -> str:
    return PurePosixPath(name).suffix.lower()


def _read_plain(content: bytes) -> str:
    try:
        return content.decode("utf-8-sig")
    except UnicodeDecodeError as err:
        message = "not UTF-8 text"
        raise UnreadableFileError(message) from err


def _read_html(content: bytes) -> str:
    return page_to_markdown(_read_plain(content))


def _read_word(content: bytes) -> str:
    try:
        with ZipFile(io.BytesIO(content)) as parts:
            unpacked = sum(part.file_size for part in parts.infolist())
    except BadZipFile as err:
        message = "not a Word file, or one with a password"
        raise UnreadableFileError(message) from err
    if unpacked > _LARGEST_UNPACKED_BYTES:
        message = "too large once unpacked"
        raise UnreadableFileError(message)
    # Comments and deleted text are left out, pictures are dropped.
    page = mammoth.convert_to_html(io.BytesIO(content), convert_image=mammoth.images.img_element(lambda _: {}))
    return page_to_markdown(page.value)


def _read_pdf(content: bytes) -> str:
    pdf = PdfReader(io.BytesIO(content))
    if pdf.is_encrypted and not pdf.decrypt(""):
        message = "protected with a password"
        raise UnreadableFileError(message)
    if len(pdf.pages) > _MOST_PAGES:
        message = f"longer than {_MOST_PAGES} pages"
        raise UnreadableFileError(message)
    lines = [line for page in pdf.pages for line in [*page.extract_text(extraction_mode="layout").splitlines(), ""]]
    if not any(line.strip() for line in lines):
        message = "a PDF of pictures, such as a scan, without text"
        raise UnreadableFileError(message)
    return "\n".join(_mark_columns(lines))


def _mark_columns(lines: list[str]) -> list[str]:
    """Write the wide gaps between a table's columns as separators, and keep its rows together.

    A PDF knows no tables, only words at places on a page. The pay rules need
    to see a table as one, or a row could be kept without its "Salary" column.
    """
    marked: list[str] = []
    gap = False
    for line in lines:
        text = _COLUMN_GAP.sub(_COLUMN_SEPARATOR, line.strip())
        if not text:
            gap = True
            continue
        if gap and marked and not (_COLUMN_SEPARATOR in text and _COLUMN_SEPARATOR in marked[-1]):
            marked.append("")
        marked.append(text)
        gap = False
    return marked


_READERS: dict[str, Callable[[bytes], str]] = {
    ".md": _read_plain,
    ".txt": _read_plain,
    ".html": _read_html,
    ".htm": _read_html,
    ".docx": _read_word,
    ".pdf": _read_pdf,
}
