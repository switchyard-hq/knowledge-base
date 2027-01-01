"""How well search finds things, over the made-up files and questions in tests/search."""

from collections.abc import Callable
from functools import partial
from pathlib import Path
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

import pytest
import yaml
from conftest import System
from qdrant_client.models import Distance, PointStruct, VectorParams

from knowledge_base.answering.answer_question import SearchHit
from knowledge_base.documents.location import Audience, locate
from knowledge_base.documents.passages import Passage, pack, read_blocks
from knowledge_base.infra.embedding import DIMENSIONS, Embedder
from knowledge_base.infra.qdrant_index import QdrantIndex

FOLDER = Path("tests/search")
SHOWN = 6  # how many passages the model reads

type Find = Callable[[str], list[SearchHit]]


@pytest.fixture(scope="module")
def embedder() -> Embedder:
    return Embedder()


@pytest.fixture(scope="module")
def find(system: System, embedder: Embedder) -> Find:
    index = QdrantIndex(system.qdrant, "search-quality", embedder, system.config.qdrant.minimum_score)
    index.prepare()
    for file in (FOLDER / "files").iterdir():
        passages = pack(read_blocks(file.read_text(encoding="utf-8")), embedder.count_tokens)
        index.add(uuid5(NAMESPACE_URL, file.name), uuid4(), locate(f"knowledge/shared/{file.name}"), passages)
    return partial(index.find, audiences=[Audience.everyone()], limit=30)


def _ranks(find: Find, kind: str) -> dict[str, int]:
    """Return each question's place of the right passage, from 1; 0 if the model would not see it."""
    questions = yaml.safe_load((FOLDER / "questions.yaml").read_text(encoding="utf-8"))[kind]
    ranks = {}
    for question, place in questions.items():
        found = [f"{hit.document} > {hit.section[-1]}" for hit in find(question)[:SHOWN]]
        ranks[question] = found.index(place) + 1 if place in found else 0
    return ranks


# The numbers are the README's: raise them with every improvement, and never
# lower them without saying why.
def test_a_question_in_other_words_finds_its_passage(find: Find) -> None:
    ranks = _ranks(find, "meaning")
    assert len(ranks) == 25
    assert sum(rank > 0 for rank in ranks.values()) >= 22, ranks
    assert sum(rank == 1 for rank in ranks.values()) >= 14, ranks


def test_a_code_finds_its_passage_first(find: Find) -> None:
    ranks = _ranks(find, "exact")
    assert len(ranks) == 13
    assert {question: rank for question, rank in ranks.items() if rank != 1} == {}


def test_most_questions_no_file_answers_find_nothing(find: Find) -> None:
    questions = yaml.safe_load((FOLDER / "questions.yaml").read_text(encoding="utf-8"))["nothing"]
    assert len(questions) == 8
    found = [question for question in questions if find(question)]
    assert len(found) <= 2, found


def test_codes_are_found_in_passages_saved_before_codes_were_searched(system: System, embedder: Embedder) -> None:
    name = "before-codes"
    system.qdrant.create_collection(name, vectors_config=VectorParams(size=DIMENSIONS, distance=Distance.COSINE))
    texts = [f"Fault E-{number} stops the pump." for number in range(100, 200)]
    points = [
        PointStruct(id=number, vector=vector, payload=_payload(text))
        for number, (text, vector) in enumerate(zip(texts, embedder.embed_passages(texts), strict=True))
    ]
    system.qdrant.upsert(name, points, wait=True)
    index = QdrantIndex(system.qdrant, name, embedder, system.config.qdrant.minimum_score)
    for _ in range(2):  # both processes do this when they start
        index.prepare()
    index.add(uuid4(), uuid4(), locate("knowledge/shared/new.md"), [Passage(0, (), "Fault E-200 stops the pump.")])
    for code in ("E-142", "E-199", "E-200"):
        assert code in index.find(f"What is {code}?", [Audience.everyone()], SHOWN)[0].text


def _payload(text: str) -> dict[str, object]:
    ids = {"document_id": str(UUID(int=1)), "version": str(UUID(int=2))}
    return ids | {"audience": Audience.everyone().tag, "document": "old.md", "section": [], "text": text}


def test_a_code_never_finds_another_teams_passage(system: System, embedder: Embedder) -> None:
    index = QdrantIndex(system.qdrant, "team-codes", embedder, system.config.qdrant.minimum_score)
    index.prepare()
    location = locate("knowledge/teams/ads/plan.md")
    index.add(uuid4(), uuid4(), location, [Passage(0, (), "Project ZX-9000 starts in May.")])
    assert index.find("ZX-9000", Audience.readable_by("ads"), SHOWN)
    assert index.find("ZX-9000", Audience.readable_by("search"), SHOWN) == []
