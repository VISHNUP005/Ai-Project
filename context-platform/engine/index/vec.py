"""Minimal Ollama + Qdrant HTTP clients (stdlib only). Local services only."""
from __future__ import annotations

import json
from urllib import error, request

from ..config import load_env


class ServiceDown(Exception):
    pass


def _http(method: str, url: str, body=None, timeout: int = 120):
    data = json.dumps(body).encode() if body is not None else None
    req = request.Request(url, data=data, method=method, headers={"content-type": "application/json"})
    try:
        with request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read() or b"{}")
    except error.HTTPError as e:
        raise RuntimeError(f"{method} {url} -> {e.code}: {e.read()[:300]!r}") from e
    except (error.URLError, TimeoutError, ConnectionError) as e:
        raise ServiceDown(f"cannot reach {url}: {e}") from e


QUERY_INSTRUCTION = "Instruct: Given a software feature requirement, retrieve the code that implements it\nQuery: "


class Embedder:
    def __init__(self):
        e = load_env()
        self.url = e.get("OLLAMA_URL", "http://localhost:11434")
        self.model = e.get("EMBED_MODEL", "qwen3-embedding:0.6b")

    def embed_query(self, text: str) -> list[float]:
        """Queries get the retrieval instruction (benchmarked: +0.05 MRR on paraphrases); documents never do, so no re-indexing."""
        prefix = QUERY_INSTRUCTION if self.model.startswith("qwen3-embedding") else ""
        return self.embed([prefix + text])[0]

    def embed(self, texts: list[str], batch: int = 16) -> list[list[float]]:
        out: list[list[float]] = []
        for i in range(0, len(texts), batch):
            out += _http("POST", f"{self.url}/api/embed", {"model": self.model, "input": texts[i:i + batch]})["embeddings"]
        if len(out) != len(texts):
            raise RuntimeError("embedding count mismatch")
        return out


class Qdrant:
    def __init__(self, collection: str):
        e = load_env()
        self.base = f"http://localhost:{e.get('QDRANT_PORT', '6333')}"
        self.c = f"{self.base}/collections/{collection}"
        self.name = collection

    def exists(self) -> bool:
        return self.name in [c["name"] for c in _http("GET", f"{self.base}/collections")["result"]["collections"]]

    def ensure(self, dim: int) -> None:
        if not self.exists():
            _http("PUT", self.c, {"vectors": {"size": dim, "distance": "Cosine"}})
            for f in ("commits", "repo", "kind", "layer", "symbol_id"):
                _http("PUT", f"{self.c}/index", {"field_name": f, "field_schema": "keyword"})

    def existing(self, ids: list[str]) -> dict[str, dict]:
        out: dict[str, dict] = {}
        for i in range(0, len(ids), 200):
            r = _http("POST", f"{self.c}/points", {"ids": ids[i:i + 200], "with_payload": True, "with_vector": False})["result"]
            out.update({p["id"]: p["payload"] for p in r})
        return out

    def upsert(self, points: list[dict]) -> None:
        for i in range(0, len(points), 64):
            _http("PUT", f"{self.c}/points?wait=true", {"points": points[i:i + 64]})

    def set_payloads(self, updates: list[tuple[str, dict]]) -> None:
        for i in range(0, len(updates), 100):
            ops = [{"set_payload": {"payload": pl, "points": [pid]}} for pid, pl in updates[i:i + 100]]
            _http("POST", f"{self.c}/points/batch?wait=true", {"operations": ops})

    def delete(self, ids: list[str]) -> None:
        for i in range(0, len(ids), 200):
            _http("POST", f"{self.c}/points/delete?wait=true", {"points": ids[i:i + 200]})

    def scroll(self, flt: dict) -> list[dict]:
        out, offset = [], None
        while True:
            r = _http("POST", f"{self.c}/points/scroll", {"filter": flt, "limit": 256, "with_payload": True, "with_vector": False,
                                                            **({"offset": offset} if offset else {})})["result"]
            out += r["points"]
            offset = r.get("next_page_offset")
            if not offset:
                return out

    def search(self, vector: list[float], flt: dict, limit: int) -> list[dict]:
        return _http("POST", f"{self.c}/points/search", {"vector": vector, "filter": flt, "limit": limit, "with_payload": True})["result"]

    def count(self, flt: dict | None = None) -> int:
        return _http("POST", f"{self.c}/points/count", {"exact": True, **({"filter": flt} if flt else {})})["result"]["count"]
