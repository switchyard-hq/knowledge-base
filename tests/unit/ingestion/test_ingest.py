from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import replace
from uuid import UUID, uuid4

import pytest

from knowledge_base.documents.location import Location
from knowledge_base.documents.register import Document, Status
from knowledge_base.documents.text import Passage
from knowledge_base.infra.file_text import FileText
from knowledge_base.ingestion.ingest import LARGEST_FILE_BYTES, FileInfo, Ingest
from knowledge_base.protection.filter import Filter, Finding

KEY = "knowledge/teams/search/leave.md"


class BucketFake:
    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}

    def describe(self, key: str) -> FileInfo | None:
        content = self.files.get(key)
        return None if content is None else FileInfo(str(hash(content)), len(content))

    def read(self, key: str, etag: str) -> bytes:
        assert etag == str(hash(self.files[key]))
        return self.files[key]


class RegisterFake:
    def __init__(self) -> None:
        self.documents: dict[str, Document] = {}
        self.reasons: dict[UUID, str] = {}
        self.locked: set[str] = set()

    @contextmanager
    def lock(self, key: str) -> Iterator[None]:
        self.locked.add(key)
        yield
        self.locked.remove(key)

    def find(self, key: str) -> Document | None:
        assert key in self.locked
        return self.documents.get(key)

    def start(self, key: str, etag: str) -> Document:
        known = self.documents.get(key) or Document(uuid4(), Status.PROCESSING, etag, None)
        self.documents[key] = replace(known, status=Status.PROCESSING, etag=etag)
        return self.documents[key]

    def publish(self, document_id: UUID, version: UUID, passages: int) -> None:
        assert passages > 0
        self._change(document_id, Status.READY, version)

    def refuse(self, document_id: UUID, reason: str) -> None:
        self._change(document_id, Status.REFUSED, None)
        self.reasons[document_id] = reason

    def fail(self, document_id: UUID) -> None:
        self._change(document_id, Status.FAILED, self._by_id(document_id)[1].live_version)

    def delete(self, document_id: UUID) -> None:
        self._change(document_id, Status.DELETED, None)

    def _by_id(self, document_id: UUID) -> tuple[str, Document]:
        return next((key, doc) for key, doc in self.documents.items() if doc.id == document_id)

    def _change(self, document_id: UUID, status: Status, live: UUID | None) -> None:
        key, document = self._by_id(document_id)
        self.documents[key] = replace(document, status=status, live_version=live)


class IndexFake:
    def __init__(self) -> None:
        self.versions: dict[tuple[UUID, UUID], list[str]] = {}
        self.adds = 0
        self.broken_step = ""

    def add(self, document_id: UUID, version: UUID, location: Location, passages: Sequence[Passage]) -> None:
        self._break("add")
        assert location.key.endswith(location.name)
        self.adds += 1
        self.versions[document_id, version] = [passage.text for passage in passages]

    def keep_only(self, document_id: UUID, version: UUID | None) -> None:
        self._break("keep_only")
        self.versions = {k: v for k, v in self.versions.items() if k[0] != document_id or k[1] == version}

    def _break(self, step: str) -> None:
        if step == self.broken_step:
            raise ConnectionError


class DetectorFake:
    broken = False

    def find(self, text: str) -> list[Finding]:
        if self.broken:
            raise RuntimeError
        assert text is not None
        return []


class World:
    def __init__(self) -> None:
        self.bucket, self.register, self.index = BucketFake(), RegisterFake(), IndexFake()
        self.detector = DetectorFake()
        self.ingest = Ingest(
            self.bucket, FileText(), self.register, self.index, Filter(self.detector), lambda text: len(text.split())
        )

    def put(self, text: str, key: str = KEY) -> Status:
        self.bucket.files[key] = text.encode()
        return self.ingest.reconcile(key)

    def live(self, key: str = KEY) -> list[str]:
        document = self.register.documents[key]
        return self.index.versions.get((document.id, document.live_version), []) if document.live_version else []

    def reason(self, key: str = KEY) -> str:
        return self.register.reasons[self.register.documents[key].id]


@pytest.fixture
def world() -> World:
    return World()


def test_a_new_file_becomes_searchable(world: World) -> None:
    assert world.put("You get 90 days.") is Status.READY
    assert world.live() == ["You get 90 days."]


def test_a_repeated_message_does_no_work_twice(world: World) -> None:
    world.put("You get 90 days.")
    assert world.ingest.reconcile(KEY) is Status.READY
    assert world.index.adds == 1


def test_an_edit_replaces_the_old_text(world: World) -> None:
    world.put("You get 90 days.")
    world.put("You get 120 days.")
    assert list(world.index.versions.values()) == [["You get 120 days."]]
    assert world.live() == ["You get 120 days."]


def test_a_deleted_file_leaves_nothing_behind(world: World) -> None:
    world.put("You get 90 days.")
    world.bucket.files.clear()
    assert world.ingest.reconcile(KEY) is Status.DELETED
    assert world.index.versions == {}
    assert world.live() == []


def test_a_file_put_back_after_deletion_is_searchable_again(world: World) -> None:
    world.put("You get 90 days.")
    world.bucket.files.clear()
    world.ingest.reconcile(KEY)
    assert world.put("You get 90 days.") is Status.READY
    assert world.live() == ["You get 90 days."]


def test_a_file_deleted_before_it_was_ever_seen_is_no_error(world: World) -> None:
    assert world.ingest.reconcile(KEY) is Status.DELETED


def test_a_refused_edit_takes_the_old_text_out_too(world: World) -> None:
    world.put("You get 90 days.")
    assert world.put("| Name | Salary |\n|---|---|\n| Ali | 200000 |") is Status.REFUSED
    assert world.index.versions == {}
    assert world.live() == []
    assert world.reason() == "holds sensitive data: pay"


def test_pay_is_left_out_of_what_is_saved(world: World) -> None:
    world.put("Search is in Lahore.\n\nSara's salary is $200,000.\n\nIt has five people.")
    assert world.live() == ["Search is in Lahore.\n\nIt has five people."]


@pytest.mark.parametrize(
    ("key", "content", "reason"),
    [
        ("knowledge/other/a.md", b"Hello.", "not in a team's folder or the shared folder"),
        ("knowledge/shared/ali-salary-200k.md", b"Hello.", "holds sensitive data: pay"),
        ("knowledge/shared/a.exe", b"Hello.", "not a kind of file that can be read"),
        ("knowledge/shared/a.txt", b"\xff\xfe\x00", "not UTF-8 text"),
        ("knowledge/shared/a.txt", b" \n", "no text left to search"),
        ("knowledge/shared/a.txt", b"a" * (LARGEST_FILE_BYTES + 1), "larger than 25 MB"),
    ],
    ids=["misplaced", "name", "kind", "encoding", "empty", "size"],
)
def test_an_unusable_file_is_refused_with_a_reason(world: World, key: str, content: bytes, reason: str) -> None:
    world.bucket.files[key] = content
    assert world.ingest.reconcile(key) is Status.REFUSED
    assert world.reason(key) == reason
    assert world.index.versions == {}


def test_a_broken_check_saves_nothing(world: World) -> None:
    world.detector.broken = True
    with pytest.raises(RuntimeError):
        world.put("You get 90 days.")
    assert world.index.versions == {}
    assert world.register.documents[KEY].status is Status.FAILED


@pytest.mark.parametrize("step", ["add", "keep_only"])
def test_a_run_that_stopped_halfway_is_finished_by_the_next(world: World, step: str) -> None:
    world.put("You get 90 days.")
    world.index.broken_step = step
    with pytest.raises(ConnectionError):
        world.put("You get 120 days.")
    assert len(world.live()) == 1
    world.index.broken_step = ""
    assert world.ingest.reconcile(KEY) is Status.READY
    assert list(world.index.versions.values()) == [["You get 120 days."]]
