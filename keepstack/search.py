"""Search and discovery.

Three complementary modes over one catalog:

  * keyword  - FTS5 full-text across title, description, tags, metadata
  * filter   - faceted structured filters (media type, tag, status, dates)
  * semantic - embedding cosine ranking ("natural language" / more-like-this)

Facet counts are returned alongside results so the UI can render a live,
drill-down sidebar.
"""
from __future__ import annotations

from itertools import chain, groupby
from typing import Iterator, Optional

from . import ai
from .db import get_conn

SORTS = {
    "newest": "a.created_at DESC, a.id DESC",
    "oldest": "a.created_at ASC, a.id ASC",
    "name": "a.title ASC, a.id ASC",
    "largest": "a.size DESC, a.id ASC",
}


def _fts_query(q: str) -> str:
    """Turn user text into a safe FTS5 prefix query."""
    terms = [t for t in "".join(c if c.isalnum() or c.isspace() else " " for c in q).split() if t]
    return " ".join(f'"{t}"*' for t in terms)


def _asset_query(
    *,
    q: str = "",
    media_type: Optional[str] = None,
    tag: Optional[str] = None,
    include_tags: Optional[list[str]] = None,
    exclude_tags: Optional[list[str]] = None,
    collection_id: Optional[int] = None,
    status: str = "active",
    sort: str = "newest",
) -> tuple[str, str, list, str]:
    where = ["a.status = ?"]
    params: list = [status]
    join = ""

    if q.strip():
        keyword = _fts_query(q)
        if keyword:
            join = " JOIN asset_fts f ON f.rowid = a.id"
            where.append("asset_fts MATCH ?")
            params.append(keyword)
        else:
            where.append("0")
    if media_type:
        where.append("a.media_type = ?")
        params.append(media_type)
    if collection_id is not None:
        where.append("EXISTS (SELECT 1 FROM collection_assets ca"
                     " WHERE ca.asset_id = a.id AND ca.collection_id = ?)")
        params.append(collection_id)

    included = list(include_tags or [])
    if tag:
        included.append(tag)
    for raw_names, require_all in ((included, True), (exclude_tags or [], False)):
        names = sorted({name.strip().lower() for name in raw_names if name.strip()})
        if not names:
            continue
        placeholders = ", ".join("?" for _ in names)
        tagged = ("FROM asset_tags at JOIN tags t ON t.id = at.tag_id"
                  f" WHERE at.asset_id = a.id AND t.name IN ({placeholders})")
        params.extend(names)
        if require_all:
            where.append(f"(SELECT COUNT(*) {tagged}) = ?")
            params.append(len(names))
        else:
            where.append(f"NOT EXISTS (SELECT 1 {tagged})")

    return join, " AND ".join(where), params, SORTS.get(sort, SORTS["newest"])


def search(
    *,
    q: str = "",
    media_type: Optional[str] = None,
    tag: Optional[str] = None,
    include_tags: Optional[list[str]] = None,
    exclude_tags: Optional[list[str]] = None,
    collection_id: Optional[int] = None,
    status: str = "active",
    sort: str = "newest",
    mode: str = "keyword",
    limit: int = 60,
    offset: int = 0,
) -> dict:
    semantic = mode == "semantic" and bool(q.strip())
    join, where_sql, params, order = _asset_query(
        q="" if semantic else q, media_type=media_type, tag=tag, include_tags=include_tags,
        exclude_tags=exclude_tags, collection_id=collection_id, status=status, sort=sort,
    )
    if semantic:
        return _semantic_search(q, where_sql, params, status, limit, offset)

    conn = get_conn()
    total = conn.execute(
        f"SELECT COUNT(*) AS c FROM assets a{join} WHERE {where_sql}", params
    ).fetchone()["c"]

    rows = conn.execute(
        f"""SELECT a.* FROM assets a{join} WHERE {where_sql}
            ORDER BY {order} LIMIT ? OFFSET ?""",
        [*params, limit, offset],
    ).fetchall()

    return {
        "total": total,
        "items": [_card(dict(r)) for r in rows],
        "facets": _facets(status),
        "mode": mode,
    }


def export_rows(**filters) -> Iterator[dict]:
    join, where_sql, params, order = _asset_query(**filters)
    rows = get_conn().execute(
        f"""SELECT a.id, a.uuid, a.title, a.description, a.filename, a.media_type, a.created_at, t.name AS tag
            FROM assets a{join}
            LEFT JOIN asset_tags at ON at.asset_id = a.id
            LEFT JOIN tags t ON t.id = at.tag_id
            WHERE {where_sql} ORDER BY {order}, t.name""",
        params,
    )
    for _, group in groupby(rows, key=lambda row: row["id"]):
        first = next(group)
        asset = dict(first)
        del asset["id"], asset["tag"]
        asset["tags"] = [row["tag"] for row in chain((first,), group) if row["tag"] is not None]
        yield asset


def _semantic_search(q, where_sql, params, status, limit, offset) -> dict:
    conn = get_conn()
    qvec = ai.embed(q)
    rows = conn.execute(
        f"SELECT a.* FROM assets a WHERE {where_sql} AND a.embedding IS NOT NULL", params
    ).fetchall()
    scored = []
    for r in rows:
        score = ai.cosine(qvec, ai.unpack_embedding(r["embedding"]))
        scored.append((score, r))
    scored.sort(key=lambda x: x[0], reverse=True)
    page = scored[offset:offset + limit]
    items = []
    for score, r in page:
        card = _card(dict(r))
        card["score"] = round(score, 4)
        items.append(card)
    return {"total": len(scored), "items": items, "facets": _facets(status), "mode": "semantic"}


def more_like(asset_id: int, limit: int = 12) -> list[dict]:
    conn = get_conn()
    base = conn.execute("SELECT embedding FROM assets WHERE id = ?", (asset_id,)).fetchone()
    if not base or not base["embedding"]:
        return []
    bvec = ai.unpack_embedding(base["embedding"])
    rows = conn.execute(
        "SELECT * FROM assets WHERE id != ? AND status = 'active' AND embedding IS NOT NULL",
        (asset_id,),
    ).fetchall()
    scored = [(ai.cosine(bvec, ai.unpack_embedding(r["embedding"])), r) for r in rows]
    scored.sort(key=lambda x: x[0], reverse=True)
    out = []
    for score, r in scored[:limit]:
        card = _card(dict(r))
        card["score"] = round(score, 4)
        out.append(card)
    return out


def _facets(status: str) -> dict:
    conn = get_conn()
    media = conn.execute(
        "SELECT media_type, COUNT(*) c FROM assets WHERE status = ? GROUP BY media_type ORDER BY c DESC",
        (status,),
    ).fetchall()
    tags = conn.execute(
        """SELECT t.name, COUNT(*) c FROM tags t
           JOIN asset_tags at ON at.tag_id = t.id
           JOIN assets a ON a.id = at.asset_id AND a.status = ?
           GROUP BY t.name ORDER BY c DESC LIMIT 25""",
        (status,),
    ).fetchall()
    return {
        "media_types": [{"value": r["media_type"], "count": r["c"]} for r in media],
        "tags": [{"value": r["name"], "count": r["c"]} for r in tags],
    }


def _card(a: dict) -> dict:
    """Compact asset representation for grid/list views."""
    return {
        "id": a["id"],
        "uuid": a["uuid"],
        "title": a["title"],
        "filename": a["filename"],
        "media_type": a["media_type"],
        "mime_type": a["mime_type"],
        "ext": a["ext"],
        "size": a["size"],
        "width": a["width"],
        "height": a["height"],
        "alt_text": a["alt_text"],
        "status": a["status"],
        "created_at": a["created_at"],
    }
