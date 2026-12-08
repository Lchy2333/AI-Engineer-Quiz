"""Supplement the demo catalog with images for the interview acceptance checks."""
from __future__ import annotations

import io
from itertools import count
from uuid import NAMESPACE_URL, uuid5

from PIL import Image, ImageDraw

from . import ingest
from .db import get_conn, transaction

CREATED_AT = "2025-01-01T12:00:00+00:00"
TARGET_ASSETS = 121
REQUIRED_TAGS = ("approved", "campaign")

CHINESE_SAMPLES = (
    ("review-港口,正式图.jpg", 'Harbor 港口, "正式图"',
     '第一行, 港口宣传图\n第二行含"引号"。', (*REQUIRED_TAGS, '活动, "发布"')),
    ("review-港口夜景.jpg", "Harbor 港口夜景",
     "夜景宣传用图，适合横版展示。", (*REQUIRED_TAGS, "已审批", "夜景")),
    ("review-港口,内部图.jpg", 'Harbor 港口, "内部资料"',
     "港口巡检示意图，仅供内部参考。", (*REQUIRED_TAGS, "internal", "内部资料")),
    ("review-港口活动预告.jpg", "Harbor 港口活动预告",
     "活动草稿，发布前需要审批。", ("campaign", "待审批")),
)


def _image(number: int) -> bytes:
    color = (40 + number % 120, 70 + number * 3 % 120, 110 + number * 7 % 120)
    image = Image.new("RGB", (480, 320), color)
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 236, 480, 320), fill="#172033")
    draw.text((24, 266), f"Review image {number:03}", fill="white")
    output = io.BytesIO()
    image.save(output, format="JPEG", quality=88)
    return output.getvalue()


def _collection(name: str) -> int:
    uuid = str(uuid5(NAMESPACE_URL, f"keepstack-quiz/{name}"))
    with transaction() as conn:
        conn.execute("INSERT OR IGNORE INTO collections (uuid, name, created_at) VALUES (?, ?, ?)",
                     (uuid, name, CREATED_AT))
        return conn.execute("SELECT id FROM collections WHERE uuid = ?", (uuid,)).fetchone()["id"]


def _seed_image(collection_id: int, number: int, filename: str, title: str, tags: tuple[str, ...],
                *, description: str = "") -> bool:
    if get_conn().execute("SELECT 1 FROM assets WHERE filename = ?", (filename,)).fetchone():
        return False

    asset = ingest.ingest_stream(io.BytesIO(_image(number)), filename, title=title, run_ai=False)
    if asset.get("duplicate"):
        return False

    asset_id = asset["id"]
    with transaction() as conn:
        conn.execute("UPDATE assets SET description = ?, created_at = ? WHERE id = ?",
                     (description, CREATED_AT, asset_id))
        conn.execute("INSERT INTO collection_assets (collection_id, asset_id, added_at) VALUES (?, ?, ?)",
                     (collection_id, asset_id, CREATED_AT))
        conn.executemany("INSERT OR IGNORE INTO tags (name) VALUES (?)", [(tag,) for tag in tags])
        conn.executemany("INSERT OR IGNORE INTO asset_tags (asset_id, tag_id) SELECT ?, id FROM tags WHERE name = ?",
                         [(asset_id, tag) for tag in tags])
    ingest.reindex_fts(asset_id)
    ingest.reindex_embedding(asset_id)
    return True


def fill_review_assets() -> None:
    conn = get_conn()
    initial = conn.execute("SELECT COUNT(*) FROM assets WHERE status = 'active'").fetchone()[0]
    if initial >= TARGET_ASSETS:
        print(f"The catalog already has {initial} active assets; no review samples added.")
        return

    harbor = _collection("Harbor Review")
    remaining = TARGET_ASSETS - initial

    for number, (filename, title, description, tags) in enumerate(CHINESE_SAMPLES, 1):
        if not remaining:
            break
        remaining -= _seed_image(harbor, number, filename, title, tags, description=description)

    if remaining:
        other = _collection("Outside Review")
        controls = (
            (harbor, "Harbor Private", (*REQUIRED_TAGS, "private")),
            (other, "Harbor Elsewhere", REQUIRED_TAGS),
            (harbor, "River Review", REQUIRED_TAGS),
        )
        for number, (collection, title, tags) in enumerate(controls, len(CHINESE_SAMPLES) + 1):
            if not remaining:
                break
            remaining -= _seed_image(collection, number, f"review-control-{number:03}.jpg", title, tags)

    for number in count(1):
        if not remaining:
            break
        title = f"Harbor Review {number:03}"
        remaining -= _seed_image(harbor, 100 + number, f"review-harbor-{number:03}.jpg", title, REQUIRED_TAGS)

    print(f"Added {TARGET_ASSETS - initial} review images. The catalog now has {TARGET_ASSETS} active assets.")
