"""Turns HTML into the Markdown that documents.text splits: headings, paragraphs, lists, tables and code."""

import re
from html.parser import HTMLParser

_HEADINGS = {f"h{level}": "#" * level for level in range(1, 7)}
_PARAGRAPHS = frozenset(
    [
        "address",
        "article",
        "aside",
        "blockquote",
        "body",
        "dd",
        "div",
        "dl",
        "dt",
        "fieldset",
        "figcaption",
        "figure",
        "footer",
        "form",
        "header",
        "hr",
        "main",
        "nav",
        "ol",
        "p",
        "section",
        "table",
        "ul",
    ]
)
_CELLS = frozenset({"td", "th"})
# What a reader of the page does not see as text.
_UNSEEN = frozenset({"noscript", "script", "style", "svg", "template", "title"})
_SPACE = re.compile(r"\s+")


def page_to_markdown(html: str) -> str:
    """Return the page's text as Markdown; broken HTML is read as far as it makes sense."""
    page = _Page()
    page.feed(html)
    page.close()
    page.end_row()
    return "".join(page.parts)


class _Page(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._cells: list[str] | None = None  # the open table row
        self._unseen = 0
        self._in_code = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        del attrs
        if tag in _UNSEEN:
            self._unseen += 1
        elif tag == "tr":
            self.end_row()
            self._cells = []
        elif self._cells is not None:
            # Whatever a cell holds stays on its row, so that the table keeps its columns.
            if tag in _CELLS:
                self._cells.append("")
            else:
                self._write(" ")
        elif tag == "pre":
            self._in_code = True
            self._write("\n\n```\n")
        elif tag in _HEADINGS:
            self._write(f"\n\n{_HEADINGS[tag]} ")
        elif tag in _PARAGRAPHS:
            self._write("\n\n")
        elif tag == "li":
            self._write("\n- ")
        elif tag == "br":
            self._write("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in _UNSEEN:
            self._unseen = max(0, self._unseen - 1)
        elif tag in {"tr", "table"}:
            self.end_row()
            if tag == "table":
                self._write("\n\n")
        elif self._cells is not None:
            self._write(" ")
        elif tag == "pre":
            self._in_code = False
            self._write("\n```\n\n")
        elif tag in _HEADINGS or tag in _PARAGRAPHS:
            self._write("\n\n")

    def handle_data(self, data: str) -> None:
        if not self._unseen:
            self._write(data if self._in_code else _SPACE.sub(" ", data))

    def end_row(self) -> None:
        """Write the open table row, if there is one, as a line."""
        cells, self._cells = self._cells, None
        if cells and any(cell.strip() for cell in cells):
            self._write(f"| {' | '.join(_SPACE.sub(' ', cell).strip() for cell in cells)} |\n")

    def _write(self, text: str) -> None:
        if self._cells is None:
            self.parts.append(text)
        elif self._cells:
            self._cells[-1] += text
        elif text.strip():
            self._cells.append(text)
