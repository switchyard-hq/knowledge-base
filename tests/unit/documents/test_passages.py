from knowledge_base.documents.passages import Block, Passage, pack, read_blocks


def words(text: str) -> int:
    return len(text.split())


def test_blocks_keep_the_headings_above_them() -> None:
    blocks = read_blocks("Intro.\n\n# Leave\nAll staff.\n\n## Parental\n90 days.\n\n# Travel\nBook early.\n")
    assert blocks == [
        Block((), "Intro."),
        Block(("Leave",), "All staff."),
        Block(("Leave", "Parental"), "90 days."),
        Block(("Travel",), "Book early."),
    ]


def test_a_code_block_is_one_block_and_its_comments_are_not_headings() -> None:
    fenced = "```sh\n# not a heading\n\nmake up\n```"
    assert read_blocks(f"# Setup\n{fenced}\n\nDone.") == [Block(("Setup",), fenced), Block(("Setup",), "Done.")]


def test_an_unclosed_code_block_keeps_its_text() -> None:
    assert read_blocks("```\nmake up") == [Block((), "```\nmake up")]


def test_an_empty_file_has_no_blocks() -> None:
    assert read_blocks(" \n\n\t\n") == []


def test_small_blocks_of_a_section_share_a_passage() -> None:
    blocks = [Block(("Leave",), "one two"), Block(("Leave",), "three four"), Block(("Travel",), "five")]
    assert pack(blocks, words, target=10, overlap=0) == [
        Passage(0, ("Leave",), "one two\n\nthree four"),
        Passage(1, ("Travel",), "five"),
    ]


def test_a_full_passage_carries_its_end_into_the_next() -> None:
    blocks = [Block((), "a b c."), Block((), "d e."), Block((), "f g h.")]
    assert [passage.text for passage in pack(blocks, words, target=5, overlap=2)] == [
        "a b c.\n\nd e.",
        "d e.\n\nf g h.",
    ]


def test_a_long_block_is_split_between_sentences_and_then_words() -> None:
    long = "One two three. Four five six. " + " ".join(f"w{number}" for number in range(9))
    passages = pack([Block((), long)], words, target=4, overlap=0)
    assert all(words(passage.text) <= 4 for passage in passages)
    assert " ".join(passage.text for passage in passages).split() == long.split()
    assert passages[0].text == "One two three."


def test_closing_marks_are_no_part_of_a_heading() -> None:
    assert read_blocks("## Leave ##\nAll staff.") == [Block(("Leave",), "All staff.")]
