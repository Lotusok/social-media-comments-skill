"""Bilibili WBI request signing.

The web player calls /x/v2/reply/wbi/main with a signed query. Signing needs
the per-session img_key/sub_key from /x/web-interface/nav and a fixed
permutation table; keys rotate, so they are cached for a while and refreshed
on signature failures.
"""

from __future__ import annotations

import hashlib
import time
from functools import reduce
from urllib.parse import quote, urlencode

from .net import Http

_MIXIN_TAB = [
    46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35,
    27, 43, 5, 49, 33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13,
    37, 48, 7, 16, 24, 55, 40, 61, 26, 17, 0, 1, 60, 51, 30, 4,
    22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11, 36, 20, 34, 44, 52,
]
_TTL = 6 * 3600


class Wbi:
    def __init__(self, http: Http):
        self.http = http
        self._key: tuple[str, str, float] | None = None

    def mixin_key(self, force: bool = False) -> str | None:
        now = time.time()
        if not force and self._key and now - self._key[2] < _TTL:
            return self._key[0] + self._key[1]
        try:
            nav = self.http.get_json("https://api.bilibili.com/x/web-interface/nav", platform="bilibili")
            img = nav["data"]["wbi_img"]["img_url"].rsplit("/", 1)[-1].split(".")[0]
            sub = nav["data"]["wbi_img"]["sub_url"].rsplit("/", 1)[-1].split(".")[0]
        except Exception:  # any failure just disables signing
            return None
        self._key = (img, sub, now)
        return img + sub

    def sign(self, params: dict[str, str | int]) -> dict[str, str]:
        merged = {k: str(v) for k, v in params.items()}
        merged["wts"] = str(int(time.time()))
        raw = self.mixin_key()
        if not raw:
            return merged
        mixin = reduce(lambda acc, i: acc + raw[i], _MIXIN_TAB, "")[:32]
        query = urlencode(sorted(merged.items()), quote_via=quote)
        merged["w_rid"] = hashlib.md5((query + mixin).encode()).hexdigest()
        return merged
