"""Turns text into vectors with a small model run on this machine."""

from collections.abc import Iterable, Iterator

from fastembed import TextEmbedding

MODEL = "BAAI/bge-small-en-v1.5"
DIMENSIONS = 384


class Embedder:
    """Building it loads the model, so build one and share it."""

    def __init__(self, cache_dir: str | None = None) -> None:
        self._model = TextEmbedding(MODEL, cache_dir=cache_dir)

    def count_tokens(self, text: str) -> int:
        """Return how many tokens the model reads in text."""
        return self._model.token_count(text)

    def embed_passages(self, texts: Iterable[str]) -> Iterator[list[float]]:
        """Yield one vector per text, in order."""
        return (vector.tolist() for vector in self._model.passage_embed(texts, batch_size=16))

    def embed_question(self, text: str) -> list[float]:
        """Return the vector of a question."""
        vector: list[float] = next(iter(self._model.query_embed(text))).tolist()
        return vector
