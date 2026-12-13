"""Optional DeepPulse retrieval. Only literal loopback, no proxies or redirects."""
import http.client
import json
import re
from contextlib import closing

from django.conf import settings

LIMIT = 20
_MAX_BYTES = 4096
_LOOPBACK = re.compile(r"http://(127\.0\.0\.1|\[::1\]):([1-9][0-9]{0,4})/?")
# Exact lookups, explicit qualifiers and private identifiers are not semantic prompts.
_PROTECTED = re.compile(
    r'[“”"「」『』]|否认|排除|未见|不伴|初诊|复诊|[一二三四五六七八九十\d]+诊|'
    r"姓名|手机号|身份证|联系电话|地址|就诊编号|住院号|电子邮箱|https?://|@"
)


def semantic_question(question):
    text = question.strip()
    return (2 <= len(text) <= 2000 and not _PROTECTED.search(text)
            and not (re.fullmatch(r"[\w:-]{1,160}", text) and any(c.isdigit() for c in text)))


def _request(path, data=None):
    match = _LOOPBACK.fullmatch(getattr(settings, "CASE_VECTOR_BASE_URL", "") or "")
    if not match or int(match[2]) > 65535:
        return None
    # HTTPConnection talks directly to the declared IP. It never follows a
    # redirect, consults proxy settings, or attaches application credentials.
    try:
        with closing(http.client.HTTPConnection(
            match[1].strip("[]"), int(match[2]), timeout=0.6 if data is None else 5,
        )) as client:
            if data is None:
                client.request("GET", path)
            else:
                client.request("POST", path, json.dumps(data, ensure_ascii=False).encode("utf-8"),
                               {"Content-Type": "application/json"})
            with client.getresponse() as response:
                if response.status != 200:
                    return None
                raw = response.read(_MAX_BYTES + 1)
                if len(raw) > _MAX_BYTES:
                    return None
                decoded = json.loads(raw.decode("utf-8"))
                return decoded if isinstance(decoded, dict) else None
    except (OSError, http.client.HTTPException, ValueError, RecursionError):
        # Do not log the question, connection details or response body.
        return None


def _health(release):
    if not release or not release.version or not re.fullmatch(r"[0-9a-fA-F]{64}", release.checksum_sha256):
        return None
    health = _request("/health")
    if (health and health.get("releaseVersion") == release.version
            and health.get("releaseChecksum") == release.checksum_sha256
            and isinstance(health.get("partial", False), bool)):
        return health
    return None


def available(release):
    return _health(release) is not None


def valid_ids(ids):
    return (isinstance(ids, list) and len(ids) <= LIMIT
            and all(type(pk) is int and 0 < pk < 2 ** 63 for pk in ids))


def search(question, release):
    """Return validated candidate IDs and sample coverage, or None if unavailable/stale."""
    health = _health(release)
    if health is None:
        return None
    response = _request("/search", {
        "query": question, "releaseVersion": release.version,
        "releaseChecksum": release.checksum_sha256, "limit": LIMIT,
    })
    if not response or set(response) != {"ids"} or not valid_ids(response["ids"]):
        return None
    return list(dict.fromkeys(response["ids"])), health.get("partial", False)
