"""The searchable passages, in one Qdrant collection.

What crosses the boundary: a passage becomes a point whose payload names its
document, version and audience. Every search carries the audience filter.
A point has a vector for its meaning and, if its text holds codes, one for those.
"""

from collections.abc import Collection, Iterable, Sequence
from itertools import batched
from uuid import UUID, uuid5
from zlib import crc32

from qdrant_client import QdrantClient
from qdrant_client.http.exceptions import ApiException
from qdrant_client.models import (
    Distance,
    FieldCondition,
    Filter,
    FilterSelector,
    KeywordIndexParams,
    KeywordIndexType,
    MatchAny,
    MatchValue,
    Modifier,
    PayloadSchemaType,
    PointStruct,
    PointVectors,
    Prefetch,
    Rrf,
    RrfQuery,
    SparseVector,
    SparseVectorConfig,
    SparseVectorNameConfig,
    VectorParams,
    VectorStruct,
)

from knowledge_base.answering.answer_question import SearchHit
from knowledge_base.documents.location import Audience, Location
from knowledge_base.documents.passages import Passage
from knowledge_base.documents.reference_codes import find_codes
from knowledge_base.errors import UnavailableError
from knowledge_base.infra.embedding import DIMENSIONS, Embedder

_BATCH_SIZE = 64
_MEANING_VECTOR = ""  # Qdrant's name for the vector without one
_CODES_VECTOR = "codes"
# A passage holding the question's code beats one that only looks like it.
_CODES_WEIGHT = 2.0


class QdrantIndex:
    """Implements ingestion.ingest_files.Index and answering.answer_question.Search."""

    def __init__(self, client: QdrantClient, collection: str, embedder: Embedder, minimum_score: float) -> None:
        self._client = client
        self._collection = collection
        self._embedder = embedder
        self._minimum_score = minimum_score

    def prepare(self) -> None:
        """Create the collection and its filter indexes; safe to repeat."""
        if not self._client.collection_exists(self._collection):
            try:
                self._client.create_collection(
                    self._collection, vectors_config=VectorParams(size=DIMENSIONS, distance=Distance.COSINE)
                )
            except ApiException:
                # Another process starting now may have been first.
                if not self._client.collection_exists(self._collection):
                    raise
        audience = KeywordIndexParams(type=KeywordIndexType.KEYWORD, is_tenant=True)
        self._client.create_payload_index(self._collection, "audience", audience)
        self._client.create_payload_index(self._collection, "document_id", PayloadSchemaType.KEYWORD)
        self._prepare_codes()

    def _prepare_codes(self) -> None:
        """Make codes searchable, also in the passages saved before they were."""
        if (self._client.get_collection(self._collection).config.metadata or {}).get(_CODES_VECTOR):
            return
        # IDF: the fewer passages hold a code, the more it counts.
        codes = SparseVectorNameConfig(sparse=SparseVectorConfig(modifier=Modifier.IDF))
        self._client.create_vector_name(self._collection, _CODES_VECTOR, codes)
        offset = None
        while True:
            points, offset = self._client.scroll(self._collection, limit=_BATCH_SIZE, offset=offset)
            payloads = [(point.id, point.payload) for point in points if point.payload]
            vectors = [(id_, _codes_vector([*p["section"], p["text"]])) for id_, p in payloads]
            if updates := [PointVectors(id=id_, vector={_CODES_VECTOR: v}) for id_, v in vectors if v]:
                self._client.update_vectors(self._collection, updates, wait=True)
            if offset is None:
                break
        # Only now, so that an upgrade cut short is done again.
        self._client.update_collection(self._collection, metadata={_CODES_VECTOR: True})

    def add(self, document_id: UUID, version: UUID, location: Location, passages: Sequence[Passage]) -> None:
        """Save a version's passages."""
        for batch in batched(passages, _BATCH_SIZE):
            vectors = self._embedder.embed_passages("\n".join([*passage.section, passage.text]) for passage in batch)
            points = [
                PointStruct(
                    id=str(uuid5(version, str(passage.position))),
                    vector=_vectors(vector, passage),
                    payload={
                        "document_id": str(document_id),
                        "version": str(version),
                        "audience": location.audience.tag,
                        "document": location.name,
                        "section": list(passage.section),
                        "text": passage.text,
                    },
                )
                for passage, vector in zip(batch, vectors, strict=True)
            ]
            self._client.upsert(self._collection, points, wait=True)

    def keep_only(self, document_id: UUID, version: UUID | None) -> None:
        """Remove every passage of the document but this version's; None removes them all."""
        others = Filter(
            must=[FieldCondition(key="document_id", match=MatchValue(value=str(document_id)))],
            must_not=[FieldCondition(key="version", match=MatchValue(value=str(version)))] if version else None,
        )
        self._client.delete(self._collection, FilterSelector(filter=others), wait=True)

    def find(self, question: str, audiences: Collection[Audience], limit: int) -> list[SearchHit]:
        """Return the passages closest in meaning or holding the question's codes, best first."""
        readable = FieldCondition(key="audience", match=MatchAny(any=[audience.tag for audience in audiences]))
        allowed = Filter(must=[readable])
        searches = [
            Prefetch(
                query=self._embedder.embed_question(question),
                filter=allowed,
                limit=limit,
                score_threshold=self._minimum_score,
            )
        ]
        if codes := _codes_vector([question]):
            searches.append(Prefetch(query=codes, using=_CODES_VECTOR, filter=allowed, limit=limit))
        weights = [1.0, _CODES_WEIGHT][: len(searches)]
        try:
            found = self._client.query_points(
                self._collection, prefetch=searches, query=RrfQuery(rrf=Rrf(weights=weights)), limit=limit
            )
        except ApiException as err:
            raise UnavailableError from err
        payloads = [point.payload for point in found.points if point.payload]
        return [
            SearchHit(
                UUID(passage["document_id"]),
                UUID(passage["version"]),
                passage["document"],
                tuple(passage["section"]),
                passage["text"],
            )
            for passage in payloads
        ]

    def ping(self) -> None:
        """Raise UnavailableError unless the collection can be searched."""
        try:
            self._client.get_collection(self._collection)
        except ApiException as err:
            raise UnavailableError from err


def _vectors(meaning: list[float], passage: Passage) -> VectorStruct:
    codes = _codes_vector([*passage.section, passage.text])
    return {_MEANING_VECTOR: meaning, _CODES_VECTOR: codes} if codes else {_MEANING_VECTOR: meaning}


def _codes_vector(texts: Iterable[str]) -> SparseVector | None:
    """Return a vector with a dimension per code, None without codes, as Qdrant takes no empty one."""
    dimensions = sorted({crc32(code.encode()) for code in find_codes("\n".join(texts))})
    return SparseVector(indices=dimensions, values=[1.0] * len(dimensions)) if dimensions else None
