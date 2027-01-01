import io
from collections.abc import Callable
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from office_files import pdf, word

from knowledge_base.documents.passages import Block, read_blocks
from knowledge_base.infra.file_text import FileText
from knowledge_base.ingestion.ingest_files import UnreadableFileError
from knowledge_base.protection.sensitive_data_filter import RefusedFileError, SensitiveDataFilter

READER = FileText()
LEAVE = "Every employee gets 90 days of paid parental leave."
OFFICES: list[tuple[str, ...]] = [
    ("Name", "Office", "Floor"),
    ("Ali", "Lahore", "second"),
    ("Sara Khan", "Berlin", "first"),
]
PAYROLL: list[tuple[str, ...]] = [
    ("Name", "Office", "Salary"),
    ("Ali", "Lahore", "212346"),
    ("Sara Khan", "Berlin", "220000"),
]


def html(heading: str, paragraphs: list[str], rows: list[tuple[str, ...]]) -> bytes:
    table = "".join(f"<tr>{''.join(f'<td>{cell}</td>' for cell in row)}</tr>" for row in rows)
    body = "".join(f"<p>{paragraph}</p>" for paragraph in paragraphs)
    return f"<h1>{heading}</h1>{body}<table>{table}</table>".encode()


FORMATS = pytest.mark.parametrize(("name", "make"), [("a.docx", word), ("a.PDF", pdf), ("a.html", html)])
type Make = Callable[[str, list[str], list[tuple[str, ...]]], bytes]


class NothingFound:
    def find(self, text: str) -> list[object]:
        assert text
        return []


@FORMATS
def test_text_and_tables_are_read(name: str, make: Make) -> None:
    blocks = read_blocks(READER.read(name, make("Leave", [LEAVE, "Ask your manager."], OFFICES)))
    texts = [block.text for block in blocks]
    assert LEAVE in texts
    assert "Ask your manager." in texts
    assert texts[-1].replace("| ", "").replace(" |", "").splitlines() == [" ".join(row) for row in OFFICES]


def test_word_headings_become_sections() -> None:
    assert read_blocks(READER.read("a.docx", word("Leave", [LEAVE]))) == [Block(("Leave",), LEAVE)]


@FORMATS
@pytest.mark.parametrize("title", [[], [("Staff 2026", "", "")]], ids=["header first", "title row first"])
def test_a_payroll_table_is_refused_in_every_format(name: str, make: Make, title: list[tuple[str, ...]]) -> None:
    blocks = read_blocks(READER.read(name, make("Staff", ["Our people."], title + PAYROLL)))
    with pytest.raises(RefusedFileError):
        SensitiveDataFilter(NothingFound()).clean_blocks(blocks)  # type: ignore[arg-type]


def test_a_payroll_table_over_two_pdf_pages_is_refused() -> None:
    rows = [*PAYROLL, *[(f"Person {number}", "Lahore", str(200000 + number)) for number in range(60)]]
    with pytest.raises(RefusedFileError):
        SensitiveDataFilter(NothingFound()).clean_blocks(read_blocks(READER.read("a.pdf", pdf("Staff", [], rows))))  # type: ignore[arg-type]


def test_text_deleted_in_word_stays_deleted() -> None:
    deleted = '<w:p><w:del w:id="1" w:author="a"><w:r><w:delText>zanzibar</w:delText></w:r></w:del></w:p>'
    assert "zanzibar" not in READER.read("a.docx", word("Leave", [LEAVE], extra=deleted))


def zip_bomb() -> bytes:
    file = io.BytesIO()
    with ZipFile(file, "w", ZIP_DEFLATED) as package:
        package.writestr("word/document.xml", b" " * (101 * 1024 * 1024))
    return file.getvalue()


@pytest.mark.parametrize(
    ("name", "content", "reason"),
    [
        ("a.txt", b"\xff\xfe\x00", "not UTF-8 text"),
        ("a.html", b"\xff\xfe\x00", "not UTF-8 text"),
        ("a.docx", b"zanzibar", "not a Word file, or one with a password"),
        ("a.docx", zip_bomb(), "too large once unpacked"),
        ("a.pdf", b"zanzibar", "damaged, or not the kind of file its name says"),
        ("a.pdf", pdf("Leave", [LEAVE], password="secret"), "protected with a password"),  # noqa: S106
        ("a.pdf", pdf("", []), "a PDF of pictures, such as a scan, without text"),
    ],
    ids=["text", "html", "word", "bomb", "pdf", "password", "scan"],
)
def test_a_file_that_cannot_be_read_says_why(name: str, content: bytes, reason: str) -> None:
    with pytest.raises(UnreadableFileError) as error:
        READER.read(name, content)
    assert str(error.value) == reason


def test_only_known_kinds_can_be_read() -> None:
    names = ["a.md", "a.TXT", "a.html", "a.htm", "a.docx", "a.pdf", "a.doc", "a.xlsx", "a"]
    assert [name for name in names if not READER.can_read(name)] == ["a.doc", "a.xlsx", "a"]
