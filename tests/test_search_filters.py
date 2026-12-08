"""Combined filters over an isolated SQLite catalog."""

import asyncio
import csv
import io
import json
import sqlite3
from contextlib import closing

import httpx
import pytest

from keepstack import app as api, audit, auth, db, ingest, search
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
    assert result["total"] == 1
    assert asset_ids(result) == {"public"}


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


def test_any_excluded_tag_removes_asset(catalog):
    filters = dict(q="harbor", collection_id=1, media_type="document")
    assert asset_ids(search.search(**filters, exclude_tags=["internal", "private"])) == {
        "public", "draft", "partial",
    }
    assert asset_ids(search.search(**filters, exclude_tags=["internal"])) == {
        "public", "draft", "partial", "private",
    }
    assert asset_ids(search.search(**filters, exclude_tags=["internal", "missing"])) == {
        "public", "draft", "partial", "private",
    }


def test_duplicate_tags_and_case_do_not_change_results(catalog):
    result = search.search(**{
        **COMBINED_FILTERS,
        "include_tags": [" APPROVED ", "approved", "CAMPAIGN", ""],
        "exclude_tags": ["INTERNAL", "internal", "private"],
    })
    assert asset_ids(result) == {"public"}


def test_tag_in_both_lists_yields_no_matches(catalog):
    result = search.search(**{**COMBINED_FILTERS, "exclude_tags": ["CAMPAIGN"]})
    assert result["total"] == 0
    assert result["items"] == []


def test_overlap_with_one_of_multiple_excluded_tags_yields_no_matches(catalog):
    result = search.search(**{**COMBINED_FILTERS, "exclude_tags": ["campaign", "internal"]})
    assert result["total"] == 0
    assert result["items"] == []


@pytest.mark.parametrize(("keyword", "expected"), [
    (" \t ", {"public", "river"}),
    ('"Harbor!"', {"public"}),
    ('"!?"', set()),
])
def test_keyword_blank_and_special_characters(catalog, keyword, expected):
    assert asset_ids(search.search(**{**COMBINED_FILTERS, "q": keyword})) == expected


def test_semantic_mode_respects_structured_filters(catalog, monkeypatch):
    monkeypatch.setattr(search.ai, "embed", lambda _: [1.0])
    catalog.execute("UPDATE assets SET embedding = ?", (search.ai.pack_embedding([1.0]),))
    result = search.search(**COMBINED_FILTERS, mode="semantic")
    assert result["mode"] == "semantic"
    assert asset_ids(result) == {"public", "river"}


@pytest.fixture
def asset_request(catalog, monkeypatch):
    for module in (api, audit, auth, db):
        monkeypatch.setattr(module, "get_conn", lambda: catalog)
    user_id = catalog.execute(
        "INSERT INTO users (username, password_hash, role, created_at) VALUES (?, ?, ?, CURRENT_TIMESTAMP)",
        ("test-editor", "unused", "contributor"),
    ).lastrowid
    token = auth.make_token(user_id, "contributor")

    async def send(params, path, method, payload, headers):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=api.app), base_url="http://test") as client:
            return await client.request(method, path, params=params, json=payload, headers=headers)

    def request(params=None, path="/api/assets", *, method="GET", payload=None, authenticated=True):
        headers = {"Authorization": f"Bearer {token}"} if authenticated else {}
        return asyncio.run(send(params, path, method, payload, headers))

    return request


def test_asset_list_accepts_repeated_tag_parameters(asset_request):
    response = asset_request([
        ("q", "harbor"), ("collection_id", "1"), ("media_type", "document"),
        ("include_tags", "approved"), ("include_tags", "campaign"),
        ("exclude_tags", "internal"), ("exclude_tags", "private"),
        ("status", "archived"),
    ])
    assert response.status_code == 200
    assert response.json()["total"] == 1
    assert asset_ids(response.json()) == {"public"}


@pytest.mark.parametrize("keyword", ["", '"Harbor!"'])
def test_created_at_order_is_respected_with_and_without_keyword(catalog, keyword):
    catalog.executemany("UPDATE assets SET created_at = ? WHERE uuid = ?", [
        ("2024-01-01T00:00:00+00:00", "photo"),
        ("2025-01-01T00:00:00+00:00", "public"),
        ("2026-01-01T00:00:00+00:00", "internal"),
    ])
    filters = dict(q=keyword, collection_id=1, include_tags=["approved", "campaign"], exclude_tags=["private"])
    for sort, reverse in (("newest", True), ("oldest", False)):
        items = search.search(**filters, sort=sort)["items"]
        dates = [item["created_at"] for item in items]
        assert len(set(dates)) > 1
        assert dates == sorted(dates, reverse=reverse)


@pytest.mark.parametrize(("sort", "expected"), [
    ("oldest", ["public", "draft", "partial", "internal", "private", "both", "photo"]),
    ("newest", ["photo", "both", "private", "internal", "partial", "draft", "public"]),
])
def test_pages_are_stable_when_creation_times_match(catalog, asset_request, sort, expected):
    catalog.execute("UPDATE assets SET created_at = '2026-01-01T00:00:00+00:00'")
    params = {"q": "harbor", "collection_id": 1, "sort": sort, "limit": 3}
    pages = [asset_request({**params, "offset": offset}).raise_for_status().json()
             for offset in (0, 3, 6, 9)]

    assert [page["total"] for page in pages] == [7, 7, 7, 7]
    assert [len(page["items"]) for page in pages] == [3, 3, 1, 0]
    assert [item["uuid"] for page in pages for item in page["items"]] == expected
    assert asset_request({**params, "offset": 3}).json()["items"] == pages[1]["items"]


@pytest.mark.parametrize(("name", "value"), [
    ("limit", -1), ("limit", 0), ("limit", 201), ("limit", "many"),
    ("offset", -1), ("offset", "first"), ("offset", 2**63),
])
def test_asset_list_rejects_invalid_pagination(asset_request, name, value):
    response = asset_request({name: value})
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["query", name]


CSV_COLUMNS = ("uuid", "title", "description", "filename", "media_type", "tags", "created_at")


@pytest.mark.parametrize(("sort", "expected"), [
    ("oldest", ["public", "partial", "private"]),
    ("newest", ["private", "partial", "public"]),
])
def test_csv_export_matches_all_pages_in_order(catalog, asset_request, sort, expected):
    catalog.execute("UPDATE assets SET created_at = '2026-01-01T00:00:00+00:00'")
    params = {"q": "harbor", "collection_id": 1, "media_type": "document", "sort": sort,
              "include_tags": ["approved"], "exclude_tags": ["internal", "missing"]}
    pages = [asset_request({**params, "limit": 1, "offset": offset}).raise_for_status().json()
             for offset in range(3)]
    exported = asset_request({**params, "limit": 1, "offset": 1}, "/api/assets/export.csv").raise_for_status()
    rows = list(csv.DictReader(io.StringIO(exported.content.decode("utf-8-sig"))))

    assert [item["uuid"] for page in pages for item in page["items"]] == expected
    assert [row["uuid"] for row in rows] == expected
    assert len(rows) == pages[0]["total"]
    assert exported.headers["content-type"] == "text/csv; charset=utf-8"
    assert exported.headers["content-disposition"] == 'attachment; filename="assets.csv"'


def test_csv_export_preserves_unicode_and_special_characters(catalog, asset_request):
    title = '港口, "宣传素材"'
    description = '第一行, 含逗号\n第二行含"引号"'
    filename = '港口, "横幅".jpg'
    catalog.execute("UPDATE assets SET title=?, description=?, filename=? WHERE uuid='public'",
                    (title, description, filename))
    catalog.execute("INSERT INTO tags (name) VALUES (?)", ('跨行\n标签',))
    catalog.execute("INSERT INTO asset_tags (asset_id, tag_id) SELECT a.id, t.id FROM assets a, tags t"
                    " WHERE a.uuid = 'public' AND t.name = ?", ('跨行\n标签',))
    response = asset_request({"include_tags": 'legal, "final"'}, "/api/assets/export.csv").raise_for_status()
    reader = csv.DictReader(io.StringIO(response.content.decode("utf-8-sig"), newline=""))
    row, = reader
    assert tuple(reader.fieldnames) == CSV_COLUMNS
    assert response.content.startswith(b"\xef\xbb\xbf")
    assert row["uuid"] == "public"
    assert (row["title"], row["description"], row["filename"]) == (title, description, filename)
    assert json.loads(row["tags"]) == ["approved", "campaign", 'legal, "final"', '跨行\n标签']


def test_csv_export_includes_assets_without_tags(catalog, asset_request):
    catalog.execute("DELETE FROM asset_tags WHERE asset_id = (SELECT id FROM assets WHERE uuid = 'river')")
    response = asset_request({"q": "river"}, "/api/assets/export.csv").raise_for_status()
    row, = csv.DictReader(io.StringIO(response.content.decode("utf-8-sig")))
    assert row["uuid"] == "river"
    assert json.loads(row["tags"]) == []


def test_csv_export_contains_header_for_empty_result(asset_request):
    response = asset_request({"q": "unmatchedkeyword"}, "/api/assets/export.csv").raise_for_status()
    rows = list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))
    assert rows == [list(CSV_COLUMNS)]


def test_csv_export_requires_authentication(asset_request):
    response = asset_request(path="/api/assets/export.csv", authenticated=False)
    assert response.status_code == 401
    assert "content-disposition" not in response.headers


def test_edited_title_and_description_appear_in_search_and_export(asset_request):
    original = {"q": "harbor public"}
    assert asset_ids(asset_request(original).raise_for_status().json()) == {"public"}
    updated = {"title": '港口, "Showcase"', "description": 'NewCaption 第一行\n第二行'}
    asset_request(path="/api/assets/public", method="PATCH", payload=updated).raise_for_status()

    for keyword in ("showcase", "newcaption"):
        params = {"q": keyword}
        result = asset_request(params).raise_for_status().json()
        row, = csv_rows(asset_request, params)
        assert asset_ids(result) == {"public"}
        assert result["items"][0]["title"] == updated["title"]
        assert {field: row[field] for field in updated} == updated
    assert asset_request(original).raise_for_status().json()["items"] == []
    assert csv_rows(asset_request, original) == []


def test_added_and_removed_tag_changes_search_and_export(asset_request):
    tags_path = "/api/assets/public/tags"
    tag = '复核/review, "ready"'
    filtered = {"include_tags": tag}
    keyword = {"q": "复核"}
    assert asset_request(filtered).raise_for_status().json()["total"] == 0

    asset_request(path=tags_path, method="POST", payload={"name": tag}).raise_for_status()
    for params in (filtered, keyword):
        assert asset_ids(asset_request(params).raise_for_status().json()) == {"public"}
        row, = csv_rows(asset_request, params)
        assert row["uuid"] == "public"
        assert tag in json.loads(row["tags"])

    asset_request({"name": tag}, tags_path, method="DELETE").raise_for_status()
    for params in (filtered, keyword):
        assert asset_request(params).raise_for_status().json()["total"] == 0
        assert csv_rows(asset_request, params) == []
    row, = csv_rows(asset_request, {"q": "harbor public"})
    assert tag not in json.loads(row["tags"])


def csv_rows(asset_request, params):
    response = asset_request(params, "/api/assets/export.csv").raise_for_status()
    return list(csv.DictReader(io.StringIO(response.content.decode("utf-8-sig"), newline="")))
