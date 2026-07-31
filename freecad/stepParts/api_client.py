"""Client for the step.parts catalog, served straight from GitHub.

The catalog is a single static file (`catalog/parts.json`) in the
earthtojake/step.parts repo, and every STEP file lives in that repo via Git
LFS. So there is no server to depend on: we download parts.json once (cached,
with an ETag freshness check so new parts appear automatically), search it
locally, and pull STEP files directly from raw GitHub. Works as long as GitHub
does.

parts.json items carry metadata only; the on-disk STEP path is derived from the
part id (catalog/step/<id>.step). Preview thumbnails aren't in the static
catalog, but they're reconstructable: the preview filename is
`<id>-<sha256>.png` where sha256 is the STEP file's hash, which equals its Git
LFS object id. So we read the tiny LFS pointer from raw GitHub, pull the oid,
and build the thumbnail URL (see fetch_thumbnail). Those thumbnails are still
served from the step.parts host, so they degrade if it goes down - but search
and insert keep working from GitHub regardless.
"""

import json
import math
import os
import urllib.error
import urllib.parse
import urllib.request

CATALOG_URL = "https://raw.githubusercontent.com/earthtojake/step.parts/main/catalog/parts.json"
STEP_MEDIA_BASE = "https://media.githubusercontent.com/media/earthtojake/step.parts/main/catalog/step/"
STEP_RAW_BASE = "https://raw.githubusercontent.com/earthtojake/step.parts/main/catalog/step/"
PREVIEW_PNG_BASE = "https://8ljrorjug0ps5al0.public.blob.vercel-storage.com/preview/png/"
TIMEOUT_SECONDS = 30

_SHA_CACHE = {}  # part id -> STEP sha256 (from its LFS pointer)

_CATALOG = None  # enriched list of part dicts
_FACETS = None   # {categories,families,tags,standards} -> [{"value": ...}]


# -- catalog loading (download once, cache, refresh via ETag) ----------------

def _cache_paths():
    try:
        import FreeCAD
        base = FreeCAD.getUserCachePath()
    except Exception:
        import tempfile
        base = tempfile.gettempdir()
    cache_file = os.path.join(base, "stepparts_catalog.json")
    return cache_file, cache_file + ".etag"


def _download(etag):
    """GET the catalog. Returns (bytes, etag), or (None, etag) on 304."""
    req = urllib.request.Request(CATALOG_URL)
    if etag:
        req.add_header("If-None-Match", etag)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_SECONDS) as resp:
            return resp.read(), resp.headers.get("ETag")
    except urllib.error.HTTPError as exc:
        if exc.code == 304:
            return None, etag
        raise


def _enrich(item):
    item["stepUrl"] = STEP_MEDIA_BASE + item["id"] + ".step"
    return item


def _build_facets(catalog):
    cats, fams, tags, stds = set(), set(), set(), set()
    for p in catalog:
        if p.get("category"):
            cats.add(p["category"])
        if p.get("family"):
            fams.add(p["family"])
        for t in (p.get("tags") or []):
            tags.add(t)
        designation = (p.get("standard") or {}).get("designation")
        if designation:
            stds.add(designation)
    mk = lambda values: [{"value": v} for v in sorted(values)]
    return {"categories": mk(cats), "families": mk(fams),
            "tags": mk(tags), "standards": mk(stds)}


def _ensure_loaded():
    global _CATALOG, _FACETS
    if _CATALOG is not None:
        return
    cache_file, etag_file = _cache_paths()
    etag = None
    if os.path.exists(etag_file):
        with open(etag_file) as f:
            etag = f.read().strip() or None

    raw = None
    try:
        data, new_etag = _download(etag)
        if data is None and not os.path.exists(cache_file):
            data, new_etag = _download(None)  # stale etag, cache gone -> refetch
        if data is None:
            with open(cache_file, "rb") as f:
                raw = f.read()
        else:
            raw = data
            with open(cache_file, "wb") as f:
                f.write(data)
            if new_etag:
                with open(etag_file, "w") as f:
                    f.write(new_etag)
    except Exception:
        # Offline or fetch failed: fall back to a cached copy if we have one.
        if os.path.exists(cache_file):
            with open(cache_file, "rb") as f:
                raw = f.read()
        else:
            raise

    catalog = json.loads(raw.decode("utf-8"))
    for item in catalog:
        _enrich(item)
    _CATALOG = catalog
    _FACETS = _build_facets(catalog)


# -- search ------------------------------------------------------------------

def _query(catalog, q="", category=None, family=None, tag=None, standard=None,
           page=1, page_size=25):
    """Filter/paginate the catalog in memory. Pure function (testable)."""
    ql = q.lower().strip() if q else ""

    def matches(p):
        if category and p.get("category") != category:
            return False
        if family and p.get("family") != family:
            return False
        if tag and tag not in (p.get("tags") or []):
            return False
        if standard and (p.get("standard") or {}).get("designation") != standard:
            return False
        if ql:
            hay = " ".join([
                p.get("name", ""), p.get("description", ""), p.get("id", ""),
                " ".join(p.get("aliases") or []), " ".join(p.get("tags") or []),
            ]).lower()
            if ql not in hay:
                return False
        return True

    results = [p for p in catalog if matches(p)]
    total = len(results)
    total_pages = max(1, math.ceil(total / page_size))
    page = max(1, min(page, total_pages))
    start = (page - 1) * page_size
    return {
        "items": results[start:start + page_size],
        "page": page,
        "pageSize": page_size,
        "total": total,
        "totalPages": total_pages,
        "hasNextPage": page < total_pages,
        "hasPreviousPage": page > 1,
    }


def search_parts(q="", category=None, family=None, tag=None, standard=None,
                 page=1, page_size=25):
    """Search the catalog and return a response dict the dialog understands."""
    _ensure_loaded()
    resp = _query(_CATALOG, q, category, family, tag, standard, page, page_size)
    resp["facets"] = _FACETS
    return resp


def fetch_bytes(url):
    """Download raw bytes from an absolute URL (STEP file or thumbnail)."""
    with urllib.request.urlopen(url, timeout=TIMEOUT_SECONDS) as resp:
        return resp.read()


# -- thumbnails (reconstructed from the STEP file's LFS oid) ------------------

def _parse_lfs_oid(pointer_text):
    """Pull the sha256 out of a Git LFS pointer file, or None."""
    for line in pointer_text.splitlines():
        if line.startswith("oid sha256:"):
            return line.split("oid sha256:", 1)[1].strip()
    return None


def _step_sha256(part_id):
    if part_id not in _SHA_CACHE:
        pointer = fetch_bytes(STEP_RAW_BASE + part_id + ".step").decode("utf-8", "replace")
        _SHA_CACHE[part_id] = _parse_lfs_oid(pointer)
    return _SHA_CACHE[part_id]


def fetch_thumbnail(part_id):
    """Return preview PNG bytes for a part, or None if unavailable."""
    try:
        sha = _step_sha256(part_id)
        if not sha:
            return None
        return fetch_bytes(PREVIEW_PNG_BASE + part_id + "-" + sha + ".png")
    except urllib.error.HTTPError:
        return None  # part has no preview, or the preview host is gone


if __name__ == "__main__":
    # ponytail: offline self-check of the filter/pagination/facet logic.
    fake = [
        {"id": "din913_m3", "name": "M3 set screw", "description": "",
         "category": "fastener", "family": "set-screw", "tags": ["metric"],
         "aliases": ["grub screw"], "standard": {"designation": "DIN 913"}},
        {"id": "nut_m4", "name": "M4 nut", "description": "hex nut",
         "category": "fastener", "family": "nut", "tags": ["metric"],
         "aliases": [], "standard": {}},
        {"id": "bracket", "name": "L bracket", "description": "",
         "category": "structural", "family": "bracket", "tags": [],
         "aliases": [], "standard": {}},
    ]
    r = _query(fake, q="grub")
    assert [p["id"] for p in r["items"]] == ["din913_m3"], r
    assert _query(fake, category="fastener")["total"] == 2
    assert _query(fake, tag="metric")["total"] == 2
    assert [p["id"] for p in _query(fake, standard="DIN 913")["items"]] == ["din913_m3"]
    r = _query(fake, page=2, page_size=2)
    assert r["page"] == 2 and r["total"] == 3 and r["items"][0]["id"] == "bracket"
    assert r["hasPreviousPage"] and not r["hasNextPage"]
    f = _build_facets(fake)
    assert {"value": "fastener"} in f["categories"]
    assert {"value": "DIN 913"} in f["standards"]
    ptr = "version https://git-lfs.github.com/spec/v1\noid sha256:abc123\nsize 42\n"
    assert _parse_lfs_oid(ptr) == "abc123"
    assert _parse_lfs_oid("not a pointer") is None
    print("ok")
