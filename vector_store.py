import os
import uuid
import chromadb

# Same reasoning as pipeline.py: anchor to this file's directory so the vector
# store always lands in the same place regardless of the process's cwd.
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
VECTOR_DIR = os.path.join(BASE_DIR, "vector_db")
os.makedirs(VECTOR_DIR, exist_ok=True)
_client = chromadb.PersistentClient(path=VECTOR_DIR)
_collection = _client.get_or_create_collection(name="lecture_chunks", metadata={"hnsw:space": "cosine"})

def _value(value, default=""):
    try:
        if value is None or value != value:  # NaN check
            return default
    except Exception:
        pass
    return value


def count():
    return _collection.count()


def _row_from(id_, document, metadata):
    row = {"id": id_, "text": document}
    row.update(metadata or {})
    return row


def upsert_chunks(rows):
    """Stores chunk rows (each must include 'embedding' and 'text') in Chroma. This is now the only storage."""
    if not rows:
        return []
    ids, embeddings, documents, metadatas = [], [], [], []
    for row in rows:
        row_id = str(row.get("id") or uuid.uuid4())
        row["id"] = row_id
        ids.append(row_id)
        embeddings.append([float(x) for x in row["embedding"]])
        documents.append(str(row.get("text", "")))
        metadatas.append({
            "source_type": str(_value(row.get("source_type"), "video")),
            "title":       str(_value(row.get("title"), "")),
            "audio_file":  str(_value(row.get("audio_file"), "")),
            "file_name":   str(_value(row.get("file_name"), "")),
            "number":      str(_value(row.get("number"), "")),
            "page":        int(_value(row.get("page"), 0) or 0),
            "start":       float(_value(row.get("start"), 0) or 0),
            "end":         float(_value(row.get("end"), 0) or 0),
        })
    _collection.upsert(ids=ids, embeddings=embeddings, documents=documents, metadatas=metadatas)
    return ids


def search_chunks(query_embedding, topn=10):
    """Vector similarity search. Returns full chunk rows (id, text, metadata, similarity)."""
    n = _collection.count()
    if n == 0:
        return []
    result = _collection.query(
        query_embeddings=[[float(x) for x in query_embedding]],
        n_results=min(topn, n),
        include=["documents", "metadatas", "distances"],
    )
    ids       = result.get("ids", [[]])[0]
    docs      = result.get("documents", [[]])[0]
    metas     = result.get("metadatas", [[]])[0]
    distances = result.get("distances", [[]])[0]
    rows = []
    for id_, doc, meta, dist in zip(ids, docs, metas, distances):
        row = _row_from(id_, doc, meta)
        # Collection uses hnsw:space "cosine", where distance = 1 - cosine_similarity.
        # Convert back to a 0..1 similarity so callers get a real relevance score,
        # not just "how many chunks came back".
        row["similarity"] = max(0.0, min(1.0, 1.0 - float(dist)))
        rows.append(row)
    return rows


def get_chunks(where=None):
    """Returns all chunk rows matching an optional metadata filter, without a vector search."""
    if _collection.count() == 0:
        return []
    result = _collection.get(where=where) if where else _collection.get()
    ids   = result.get("ids", [])
    docs  = result.get("documents", [])
    metas = result.get("metadatas", [])
    return [_row_from(i, d, m) for i, d, m in zip(ids, docs, metas)]

def delete_where(where):
    if _collection.count() == 0:
        return
    _collection.delete(where=where)