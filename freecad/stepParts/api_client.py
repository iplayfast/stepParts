"""Client for the step.parts catalog, served straight from GitHub.

The catalog is a single static file (`catalog/parts.json`) in the
earthtojake/step.parts repo, and every STEP file lives in that repo via Git
LFS. So there is no server to depend on: we download parts.json once (cached,
with an ETag freshness check so new parts appear automatically), search it
locally, and pull STEP files directly from raw GitHub. Works as long as GitHub
does.

parts.json items carry metadata only; the on-disk STEP path is derived from the
part id (catalog/step/<id>.step). Preview thumbnails were served by the old
step.parts host and are not reconstructable from the static data, so results
have no pngUrl (the dialog simply shows no thumbnail).
"""

import json
import math
import os
import urllib.error
import urllib.parse
import urllib.request

CATALOG_URL = "https://raw.githubusercontent.com/earthtojake/step.parts/main/catalog/parts.json"
STEP_MEDIA_BASE = "https://media.githubusercontent.com/media/earthtojake/step.parts/main/catalog/step/"
TIMEOUT_SECONDS = 30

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
    print("ok")
