"""Thin stdlib-only client for the step.parts public catalog API.

API docs: https://api.step.parts/v1/openapi.json
No authentication required.
"""

import json
import urllib.parse
import urllib.request

BASE_URL = "https://api.step.parts/v1"
TIMEOUT_SECONDS = 15


def search_parts(q="", category=None, family=None, tag=None, standard=None,
                  page=1, page_size=25):
    """Query GET /v1/parts and return the parsed PartQueryResponse dict."""
    params = {"page": page, "pageSize": page_size}
    if q:
        params["q"] = q
    if category:
        params["category"] = category
    if family:
        params["family"] = family
    if tag:
        params["tag"] = tag
    if standard:
        params["standard"] = standard

    url = f"{BASE_URL}/parts?" + urllib.parse.urlencode(params, doseq=True)
    with urllib.request.urlopen(url, timeout=TIMEOUT_SECONDS) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_bytes(url):
    """Download raw bytes from an absolute or catalog-relative URL."""
    url = urllib.parse.urljoin(BASE_URL + "/", url)
    with urllib.request.urlopen(url, timeout=TIMEOUT_SECONDS) as resp:
        return resp.read()
