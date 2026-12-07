"""Combined filters over an isolated SQLite catalog."""

import asyncio
import sqlite3
from contextlib import closing

import httpx
import pytest

from keepstack import ingest, search
from keepstack.db import SCHEMA


COMBINED_FILTERS = {
    "q": "harbor",
    "collection_id": 1,
    "media_type": "document",
    "include_tags": ["approved", "campaign"],
    "exclude_tags": ["internal", "private"],
}


@pytest.fixture
def catalog(monkeypatch):
    with closing(sqlite3.connect(":memory:", check_same_thread=False)) as conn:
        conn.row_factory = sqlite3.Row
        conn.executescript(SCHEMA)
        monkeypatch.setattr(search, "get_conn", lambda: conn)
        monkeypatch.setattr(ingest, "get_conn", lambda: conn)
        conn.executemany(
            "INSERT INTO collections (id, uuid, name, created_at) VALUES (?, ?, ?, CURRENT_TIMESTAMP)",
            [(1, "harbor", "Harbor Campaign"), (2, "other", "Other Collection")],
        )

        examples = [
            ("public", "Harbor Public", 1, "document", "active", ("approved", "campaign", 'legal, "final"')),
            ("draft", "Harbor Draft", 1, "document", "active", ("campaign",)),
            ("partial", "Harbor Partial", 1, "document", "active", ("approved", "campaign-draft")),
            ("internal", "Harbor Internal", 1, "document", "active", ("approved", "campaign", "internal")),
            ("private", "Harbor Private", 1, "document", "active", ("approved", "campaign", "private")),
            ("both", "Harbor Restricted", 1, "document", "active", ("approved", "campaign", "internal", "private")),
            ("other", "Harbor Elsewhere", 2, "document", "active", ("approved", "campaign")),
            ("archived", "Harbor Archived", 1, "document", "archived", ("approved", "campaign")),
            ("photo", "Harbor Photo", 1, "image", "active", ("approved", "campaign")),
            ("river", "River Report", 1, "document", "active", ("approved", "campaign")),
        ]
        for uuid, title, collection, media_type, status, tags in examples:
            asset_id = conn.execute(
                """INSERT INTO assets (uuid, title, filename, sha256, storage_key,
                                       media_type, status, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)""",
                (uuid, title, uuid, uuid, uuid, media_type, status),
            ).lastrowid
            conn.execute("INSERT INTO collection_assets (collection_id, asset_id) VALUES (?, ?)",
                         (collection, asset_id))
            conn.executemany("INSERT OR IGNORE INTO tags (name) VALUES (?)", [(name,) for name in tags])
            conn.executemany(
                "INSERT INTO asset_tags (asset_id, tag_id) SELECT ?, id FROM tags WHERE name = ?",
                [(asset_id, name) for name in tags],
            )
            ingest.reindex_fts(asset_id)
        yield conn


def asset_ids(result):
    return {item["uuid"] for item in result["items"]}


def test_combines_keyword_collection_type_and_tags(catalog):
    result = search.search(**COMBINED_FILTERS)
    assert result["total"] == 3
    assert asset_ids(result) == {"public", "internal", "private"}


def test_included_tags_match_full_names_and_require_all(catalog):
    filters = dict(q="harbor", collection_id=1, media_type="document")
    assert asset_ids(search.search(**filters, include_tags=["approved", "campaign"])) == {
        "public", "internal", "private", "both",
    }
    assert asset_ids(search.search(**filters, include_tags=['LEGAL, "FINAL"'])) == {"public"}
    assert asset_ids(search.search(**filters, include_tags=["legal"])) == set()
    assert asset_ids(search.search(**filters, tag="APPROVED", include_tags=["campaign"])) == {
        "public", "internal", "private", "both",
    }


def test_exclude_removes_only_assets_that_have_all_selected_tags(catalog):
    filters = dict(q="harbor", collection_id=1, media_type="document")
    assert asset_ids(search.search(**filters, exclude_tags=["internal", "private"])) == {
        "public", "draft", "partial", "internal", "private",
    }
    assert asset_ids(search.search(**filters, exclude_tags=["internal"])) == {
        "public", "draft", "partial", "private",
    }
    assert asset_ids(search.search(**filters, exclude_tags=["internal", "missing"])) == {
        "public", "draft", "partial", "internal", "private", "both",
    }


def test_duplicate_tags_and_case_do_not_change_results(catalog):
    result = search.search(**{
        **COMBINED_FILTERS,
        "include_tags": [" APPROVED ", "approved", "CAMPAIGN", ""],
        "exclude_tags": ["INTERNAL", "internal", "private"],
    })
    assert asset_ids(result) == {"public", "internal", "private"}


def test_tag_in_both_lists_yields_no_matches(catalog):
    result = search.search(**{**COMBINED_FILTERS, "exclude_tags": ["CAMPAIGN"]})
    assert result["total"] == 0
    assert result["items"] == []


def test_overlapping_tag_alone_does_not_match_a_multi_tag_exclusion(catalog):
    result = search.search(**{**COMBINED_FILTERS, "exclude_tags": ["campaign", "internal"]})
    assert asset_ids(result) == {"public", "private"}


@pytest.mark.parametrize(("keyword", "expected"), [
    (" \t ", {"public", "internal", "private", "river"}),
    ('"Harbor!"', {"public", "internal", "private"}),
    ('"!?"', set()),
])
def test_keyword_blank_and_special_characters(catalog, keyword, expected):
    assert asset_ids(search.search(**{**COMBINED_FILTERS, "q": keyword})) == expected


def test_semantic_mode_respects_structured_filters(catalog, monkeypatch):
    monkeypatch.setattr(search.ai, "embed", lambda _: [1.0])
    catalog.execute("UPDATE assets SET embedding = ?", (search.ai.pack_embedding([1.0]),))
    result = search.search(**COMBINED_FILTERS, mode="semantic")
    assert result["mode"] == "semantic"
    assert asset_ids(result) == {"public", "internal", "private", "river"}


def test_asset_list_accepts_repeated_tag_parameters(catalog, monkeypatch):
    from keepstack.app import app, require_user

    monkeypatch.setitem(app.dependency_overrides, require_user, lambda: {"role": "viewer"})

    async def request():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            return await client.get("/api/assets", params=[
                ("q", "harbor"), ("collection_id", "1"), ("media_type", "document"),
                ("include_tags", "approved"), ("include_tags", "campaign"),
                ("exclude_tags", "internal"), ("exclude_tags", "private"),
                ("status", "archived"),
            ])

    response = asyncio.run(request())
    assert response.status_code == 200
    assert response.json()["total"] == 3
    assert asset_ids(response.json()) == {"public", "internal", "private"}
