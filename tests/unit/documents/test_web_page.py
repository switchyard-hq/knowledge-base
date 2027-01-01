import pytest

from knowledge_base.documents.passages import Block, read_blocks
from knowledge_base.documents.web_page import page_to_markdown


def blocks(html: str) -> list[Block]:
    return read_blocks(page_to_markdown(html))


def test_headings_and_paragraphs_become_sections_and_blocks() -> None:
    html = (
        "<h1>Leave</h1><p>Read\n  this <b>first</b>.</p>"
        "<h2>Parental</h2><div>You get 90&nbsp;days.<br>All of you.</div>"
    )
    assert blocks(html) == [
        Block(("Leave",), "Read this first."),
        Block(("Leave", "Parental"), "You get 90 days.\nAll of you."),
    ]


def test_a_table_stays_one_block_with_its_columns() -> None:
    html = (
        "<table><thead><tr><th>Name</th><th>Office\n</th></tr></thead>"
        "<tr><td><p>Ali</p><p>Khan</p></td><td>Lahore</td></tr><tr><td></td><td>Berlin</td></tr></table>After."
    )
    assert blocks(html) == [Block((), "| Name | Office |\n| Ali Khan | Lahore |\n|  | Berlin |"), Block((), "After.")]


def test_a_list_and_code_keep_their_lines() -> None:
    html = "<ul><li>One</li><li>Two</li></ul><pre>a = 1\n\nb = 2</pre>"
    assert [block.text for block in blocks(html)] == ["- One\n- Two", "```\na = 1\n\nb = 2\n```"]


@pytest.mark.parametrize("tag", ["script", "style", "template", "title", "svg", "noscript"])
def test_what_nobody_reads_is_left_out(tag: str) -> None:
    assert [block.text for block in blocks(f"<{tag}>zanzibar</{tag}><p>Hello.</p><!-- zanzibar -->")] == ["Hello."]


@pytest.mark.parametrize("html", ["<p>Hello.", "Hello.</p></td></tr>", "<table><tr><td>Hello.", "<table><tr>Hello."])
def test_broken_html_still_gives_its_text(html: str) -> None:
    assert "Hello." in page_to_markdown(html)
