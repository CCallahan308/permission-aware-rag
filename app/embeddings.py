"""Embedding providers.

``EMBEDDING_PROVIDER=fastembed`` (default) loads BAAI/bge-small-en-v1.5 through
fastembed on first use. ``EMBEDDING_PROVIDER=hashing`` is a dependency-free
signed feature-hashing embedder: word unigrams and bigrams hashed into 384
dimensions and L2-normalized. It needs no model download, so CI and the CPU
eval can run anywhere, but it only captures word overlap, not meaning.
"""

import hashlib
import math
import os
import re
import threading
from typing import TYPE_CHECKING, List

from app.config import settings

if TYPE_CHECKING:
    from fastembed import TextEmbedding

_model_instance = None
_model_lock = threading.Lock()
_TOKEN = re.compile(r"[a-z0-9]+")
_STOP = frozenset(
    "a an and are as at be by can do does for from get how i in is it my of on or our per the to we what when "
    "where which who will with".split()
)


def embedding_provider() -> str:
    provider = os.getenv("EMBEDDING_PROVIDER", "fastembed").strip().lower()
    if provider not in {"fastembed", "hashing"}:
        raise ValueError("EMBEDDING_PROVIDER must be 'fastembed' or 'hashing'")
    return provider


def hashing_embedding(text: str, dim: int = settings.EMBEDDING_DIM) -> List[float]:
    tokens = [token for token in _TOKEN.findall(text.lower()) if token not in _STOP]
    features = tokens + [f"{left} {right}" for left, right in zip(tokens, tokens[1:])]
    vector = [0.0] * dim
    for feature in features:
        digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
        value = int.from_bytes(digest, "big")
        vector[value % dim] += 1.0 if (value >> 63) & 1 else -1.0
    norm = math.sqrt(sum(x * x for x in vector))
    if not norm:
        # Text with no usable tokens still needs a valid nonzero vector.
        vector[0] = 1.0
        return vector
    return [x / norm for x in vector]


def get_embedding_model() -> "TextEmbedding":
    global _model_instance
    with _model_lock:
        if _model_instance is None:
            # Tests replace embeddings without loading ONNX or downloading a model.
            from fastembed import TextEmbedding
            _model_instance = TextEmbedding(model_name=settings.EMBEDDING_MODEL_NAME)
    return _model_instance


def _as_floats(vec) -> List[float]:
    if hasattr(vec, "tolist"):
        vec = vec.tolist()
    return [float(x) for x in vec]


def embed_text(text: str) -> List[float]:
    return embed_texts([text])[0]


def embed_texts(texts: List[str]) -> List[List[float]]:
    if not texts:
        return []
    if embedding_provider() == "hashing":
        return [hashing_embedding(text) for text in texts]
    return [_as_floats(vec) for vec in get_embedding_model().embed(texts)]
