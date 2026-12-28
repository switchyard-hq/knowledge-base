"""The searchable passages, in one Qdrant collection.

What crosses the boundary: a passage becomes a point whose payload names its
document, version and audience. Every search carries the audience filter.
"""

from collections.abc import Collection, Sequence
from itertools import batched
from uuid import UUID, uuid5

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
    PayloadSchemaType,
    PointStruct,
    VectorParams,
)

from knowledge_base.answering.answer import Hit
from knowledge_base.documents.location import Audience, Location
from knowledge_base.documents.text import Passage
from knowledge_base.infra.embedding import DIMENSIONS, Embedder
from knowledge_base.unavailable import UnavailableError

_BATCH = 64


class QdrantIndex:
    """Implements ingestion.ingest.Index and answering.answer.Search."""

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

    def add(self, document_id: UUID, version: UUID, location: Location, passages: Sequence[Passage]) -> None:
        """Save a version's passages."""
        for batch in batched(passages, _BATCH):
            vectors = self._embedder.embed_passages("\n".join([*p.section, p.text]) for p in batch)
            points = [
                PointStruct(
                    id=str(uuid5(version, str(passage.position))),
                    vector=vector,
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

    def find(self, question: str, audiences: Collection[Audience], limit: int) -> list[Hit]:
        """Return the closest passages open to any of these audiences, best first."""
        readable = FieldCondition(key="audience", match=MatchAny(any=[audience.tag for audience in audiences]))
        try:
            found = self._client.query_points(
                self._collection,
                query=self._embedder.embed_question(question),
                query_filter=Filter(must=[readable]),
                limit=limit,
                score_threshold=self._minimum_score,
            )
        except ApiException as err:
            raise UnavailableError from err
        payloads = [point.payload for point in found.points if point.payload]
        return [
            Hit(UUID(p["document_id"]), UUID(p["version"]), p["document"], tuple(p["section"]), p["text"])
            for p in payloads
        ]

    def ping(self) -> None:
        """Raise UnavailableError unless the collection can be searched."""
        try:
            self._client.get_collection(self._collection)
        except ApiException as err:
            raise UnavailableError from err
