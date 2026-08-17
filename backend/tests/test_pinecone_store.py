"""The LangChain wiring of PineconeStore. Nothing is sent to Pinecone."""

from types import SimpleNamespace

from pinecone import Pinecone
from pydantic import SecretStr

from app.config import Settings
from app.rag.pinecone_store import PineconeStore


class FakeIndex:
    def __init__(self) -> None:
        self.upserts: list[dict] = []
        # LangChain reads the host from the index it is given.
        self.config = SimpleNamespace(host="https://index.invalid", api_key="test-key")

    def upsert(self, **kwargs) -> None:
        self.upserts.append(kwargs)

    def query(self, **kwargs):
        match = {"id": "c1", "score": 0.9, "metadata": {"text": "clause", "title": "T"}}
        return {"matches": [match]}


def store() -> tuple[PineconeStore, FakeIndex]:
    settings = Settings(pinecone_api_key=SecretStr("test-key"))
    built = PineconeStore(settings)
    index = FakeIndex()
    built._indexes = {
        settings.pinecone_dense_index: index,
        settings.pinecone_sparse_index: index,
    }
    return built, index


def fake_embed(built: PineconeStore, calls: list) -> None:
    def embed(model, inputs, parameters):
        calls.append(parameters)
        return [{"values": [0.0, 1.0]} for _ in inputs]

    built._embeddings._client = SimpleNamespace(inference=SimpleNamespace(embed=embed))


async def test_upsert_embeds_passages_and_leaves_metadata_alone():
    built, index = store()
    calls: list = []
    fake_embed(built, calls)
    metadata = [{"text": "clause", "title": "T"}]

    await built.upsert(["c1"], metadata, [{"indices": [1], "values": [0.5]}])

    assert metadata == [{"text": "clause", "title": "T"}]
    assert calls[0]["input_type"] == "passage"
    assert calls[0]["dimension"] == built._settings.embed_dimension
    assert len(index.upserts) == 2


async def test_dense_search_keeps_the_text_in_the_metadata():
    built, _ = store()
    calls: list = []
    fake_embed(built, calls)

    hits = await built.dense_search("missing item", {}, 5)

    assert calls[0]["input_type"] == "query"
    assert (hits[0].id, hits[0].score) == ("c1", 0.9)
    assert hits[0].metadata == {"text": "clause", "title": "T"}


async def test_rerank_scores_every_candidate(monkeypatch):
    built, _ = store()
    asked: dict = {}

    def rerank(**kwargs):
        asked.update(kwargs)
        rows = [
            SimpleNamespace(
                document=SimpleNamespace(id=d["id"], to_dict=lambda: {}), index=i, score=1 / (i + 1)
            )
            for i, d in enumerate(kwargs["documents"])
        ]
        return SimpleNamespace(data=rows[: kwargs["top_n"]])

    fake = SimpleNamespace(rerank=rerank)
    monkeypatch.setattr(Pinecone, "inference", property(lambda self: fake))

    ranked = await built.rerank("q", ["a", "b", "c", "d", "e"])

    assert asked["top_n"] == 5
    assert [index for index, _ in ranked] == [0, 1, 2, 3, 4]
