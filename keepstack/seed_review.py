"""Generate a deterministic catalog for the interview acceptance checks."""
from __future__ import annotations

import io
from hashlib import sha256
from uuid import NAMESPACE_URL, uuid5

from PIL import Image, ImageDraw

from . import ingest
from .db import get_conn, init_db, transaction

CREATED_AT = "2025-01-01T12:00:00+00:00"
REQUIRED_TAGS = ("approved", "campaign")
SPECIAL_FILENAME = "review-港口,正式图.jpg"


def _image(label: str, number: int) -> bytes:
    color = (40 + number % 120, 70 + number * 3 % 120, 110 + number * 7 % 120)
    image = Image.new("RGB", (480, 320), color)
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 236, 480, 320), fill="#172033")
    draw.text((24, 266), label, fill="white")
    output = io.BytesIO()
    image.save(output, format="JPEG", quality=88)
    return output.getvalue()


def _collection(name: str) -> int:
    uuid = str(uuid5(NAMESPACE_URL, f"keepstack-quiz/{name}"))
    with transaction() as conn:
        conn.execute("INSERT OR IGNORE INTO collections (uuid, name, created_at) VALUES (?, ?, ?)",
                     (uuid, name, CREATED_AT))
        return conn.execute("SELECT id FROM collections WHERE uuid = ?", (uuid,)).fetchone()["id"]


def _seed_asset(collection_id: int, filename: str, title: str, content: bytes, tags: tuple[str, ...],
                *, description: str = "", status: str = "active") -> None:
    asset = get_conn().execute("SELECT id, sha256 FROM assets WHERE filename = ? ORDER BY id LIMIT 1",
                               (filename,)).fetchone()
    if asset is None:
        asset = ingest.ingest_stream(io.BytesIO(content), filename, title=title, run_ai=False)
        if asset.get("duplicate"):
            raise RuntimeError(f"Review file {filename!r} matches an asset with a different filename")
    elif asset["sha256"] != sha256(content).hexdigest():
        raise RuntimeError(f"Review file {filename!r} already exists with different contents")

    asset_id = asset["id"]
    with transaction() as conn:
        conn.execute("UPDATE assets SET title = ?, description = ?, created_at = ?, status = ? WHERE id = ?",
                     (title, description, CREATED_AT, status, asset_id))
        conn.execute("INSERT OR IGNORE INTO collection_assets (collection_id, asset_id, added_at) VALUES (?, ?, ?)",
                     (collection_id, asset_id, CREATED_AT))
        conn.execute("DELETE FROM asset_tags WHERE asset_id = ?", (asset_id,))
        conn.executemany("INSERT OR IGNORE INTO tags (name) VALUES (?)", [(tag,) for tag in tags])
        conn.executemany("INSERT INTO asset_tags (asset_id, tag_id) SELECT ?, id FROM tags WHERE name = ?",
                         [(asset_id, tag) for tag in tags])
    ingest.reindex_fts(asset_id)
    ingest.reindex_embedding(asset_id)


def run_review_seed() -> None:
    init_db()
    harbor = _collection("Harbor Review")
    other = _collection("Outside Review")

    for number in range(1, 121):
        title = f"Harbor Review {number:03}"
        _seed_asset(harbor, f"review-harbor-{number:03}.jpg", title, _image(title, number), REQUIRED_TAGS)
    _seed_asset(harbor, SPECIAL_FILENAME, 'Harbor 港口, "正式图"', _image("Harbor CSV sample", 121),
                (*REQUIRED_TAGS, '活动, "发布"'), description='第一行, 港口宣传图\n第二行含"引号"。')

    controls = [
        (harbor, "Harbor Internal", (*REQUIRED_TAGS, "internal"), "active"),
        (harbor, "Harbor Private", (*REQUIRED_TAGS, "private"), "active"),
        (harbor, "Harbor Draft", ("campaign",), "active"),
        (other, "Harbor Elsewhere", REQUIRED_TAGS, "active"),
        (harbor, "River Review", REQUIRED_TAGS, "active"),
        (harbor, "Harbor Archived", REQUIRED_TAGS, "archived"),
    ]
    for number, (collection, title, tags, status) in enumerate(controls, 122):
        _seed_asset(collection, f"review-control-{number}.jpg", title, _image(title, number), tags, status=status)
    _seed_asset(harbor, "review-harbor-notes.txt", "Harbor Notes", b"Harbor review document control.\n", REQUIRED_TAGS)

    print('Review catalog ready. The documented combined search matches 121 images.')
