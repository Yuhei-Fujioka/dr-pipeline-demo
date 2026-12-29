"""NDC -> ATC conversion through the NLM RxNav API.

Only NDC codes (drug product identifiers) and RxNorm ingredient ids are sent to the API; no
patient data is.

A prescription token is five hierarchical sub-tokens, like a diagnosis token:

    level 1-4  ATC levels 1-4 of the drug's ingredient   C / C10 / C10A / C10AA
    level 5    PAD

RxClass only serves ATC levels 1-4 (class type `ATC1-4`), not the 5th, substance level, so the
5th level is PAD (a human decision). An NDC maps to the ATC classes of all its RxNorm
ingredients; every class is kept, including classes for combination products.

The cache holds the raw RxNav answers (NDC -> ingredients, ingredient -> ATC classes), not the
tokens, so that changing how tokens are built does not need a new round of API calls.
"""

from __future__ import annotations

import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Protocol

from ..errors import PipelineError
from .icd import Token
from .vocab import PAD

BASE_URL = "https://rxnav.nlm.nih.gov/REST"
CACHE_FORMAT = 2


class RxNavLike(Protocol):
    def ndc_to_ingredients(self, ndc11: str) -> list[tuple[str, str]]: ...

    def ingredient_atc(self, rxcui: str) -> list[tuple[str, str]]: ...


def normalize_ndc(raw: object) -> str | None:
    """MIMIC-IV stores NDCs as numbers, so leading zeros are lost: pad to 11 digits.
    Returns None for missing or placeholder values (empty, 0)."""
    if raw is None:
        return None
    text = str(raw).strip()
    if text.endswith(".0"):
        text = text[:-2]
    if not text.isdigit() or int(text) == 0 or len(text) > 11:
        return None
    return text.zfill(11)


class RxNavClient:
    """NLM asks for at most 20 requests per second per IP; `delay` per request and a few
    worker threads (see `NdcAtcResolver.prefetch`) keep well under it."""

    def __init__(self, base_url: str = BASE_URL, delay: float = 0.06, timeout: float = 20):
        self.base_url = base_url
        self.delay = delay
        self.timeout = timeout

    def _get(self, path: str, params: dict[str, str]) -> dict | None:
        url = f"{self.base_url}/{path}?{urllib.parse.urlencode(params)}"
        for attempt in range(3):
            time.sleep(self.delay)
            try:
                with urllib.request.urlopen(url, timeout=self.timeout) as resp:
                    return json.load(resp)
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    return None
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError):
                pass
            time.sleep(1 + attempt)
        raise PipelineError(f"RxNav request failed after retries: {path}")

    def ndc_to_ingredients(self, ndc11: str) -> list[tuple[str, str]]:
        status = (self._get("ndcstatus.json", {"ndc": ndc11}) or {}).get("ndcStatus", {})
        rxcui = status.get("rxcui")
        if not rxcui:  # retired NDCs carry their RxCUI only in the history
            history = status.get("ndcHistory") or []
            rxcui = next((h.get("activeRxcui") or h.get("originalRxcui") for h in history), None)
        if not rxcui:
            return []
        related = (self._get(f"rxcui/{rxcui}/related.json", {"tty": "IN"}) or {}).get(
            "relatedGroup", {}
        )
        found = []
        for group in related.get("conceptGroup") or []:
            for prop in group.get("conceptProperties") or []:
                found.append((prop["rxcui"], prop["name"].strip().lower()))
        return found

    def ingredient_atc(self, rxcui: str) -> list[tuple[str, str]]:
        data = self._get("rxclass/class/byRxcui.json", {"rxcui": rxcui, "relaSource": "ATC"})
        infos = ((data or {}).get("rxclassDrugInfoList") or {}).get("rxclassDrugInfo") or []
        classes = {}
        for info in infos:
            item = info["rxclassMinConceptItem"]
            classes[item["classId"]] = item["className"]
        return sorted(classes.items())


_ATC_LEVEL4 = re.compile(r"^[A-Z]\d{2}[A-Z]{2}$")


def atc_tokens(classes: Iterable[tuple[str, str]]) -> list[Token]:
    """ATC level-4 class codes -> five-level tokens with PAD at level 5. Other ids are skipped."""
    tokens = [(c[:1], c[:3], c[:4], c[:5], PAD) for c, _ in classes if _ATC_LEVEL4.match(c)]
    return list(dict.fromkeys(tokens))  # type: ignore[arg-type]


class NdcAtcResolver:
    """NDC -> list of five-level prescription tokens, with an on-disk cache of the raw RxNav
    answers so that each NDC and ingredient is looked up once. With `offline=True` only the
    cache is used."""

    def __init__(
        self,
        client: RxNavLike | None = None,
        cache_path: str | Path | None = None,
        offline: bool = False,
        workers: int = 4,
    ):
        self.client = client
        self.cache_path = Path(cache_path) if cache_path else None
        self.offline = offline
        self.workers = workers
        self.stats: Counter[str] = Counter()
        self.ndc_ingredients: dict[str, list[list[str]]] = {}
        self.ingredient_classes: dict[str, list[list[str]]] = {}
        if self.cache_path and self.cache_path.exists():
            data = json.loads(self.cache_path.read_text())
            if data.get("format") == CACHE_FORMAT:
                self.ndc_ingredients = data["ndc_ingredients"]
                self.ingredient_classes = data["ingredient_atc"]
            elif offline:
                raise PipelineError(
                    f"{self.cache_path} is in an older format; rebuild once without --offline"
                )

    @property
    def _online(self) -> bool:
        return not self.offline and self.client is not None

    def prefetch(self, ndcs: Iterable[str]) -> None:
        """Look up every NDC (and then every ingredient) missing from the cache, in parallel."""
        if not self._online:
            return
        assert self.client is not None
        todo = [n for n in dict.fromkeys(ndcs) if n not in self.ndc_ingredients]
        self._fetch("NDCs", todo, self.client.ndc_to_ingredients, self.ndc_ingredients)
        rxcuis = [r for ings in self.ndc_ingredients.values() for r, _ in ings]
        todo = [r for r in dict.fromkeys(rxcuis) if r not in self.ingredient_classes]
        self._fetch("ingredients", todo, self.client.ingredient_atc, self.ingredient_classes)

    def _fetch(
        self,
        what: str,
        keys: list[str],
        call: Callable[[str], list[tuple[str, str]]],
        into: dict[str, list[list[str]]],
    ) -> None:
        if not keys:
            return
        with ThreadPoolExecutor(self.workers) as pool:
            for i, (key, value) in enumerate(zip(keys, pool.map(call, keys), strict=True), 1):
                into[key] = [list(v) for v in value]
                if i % 100 == 0 or i == len(keys):
                    print(f"RxNav: {i}/{len(keys)} {what}", file=sys.stderr, flush=True)
                    self.save()  # keep progress if a later request fails

    def resolve(self, ndc11: str) -> list[Token]:
        self.prefetch([ndc11])  # no-op offline or when already cached
        if ndc11 not in self.ndc_ingredients:
            self.stats["not_in_cache"] += 1
            return []
        ingredients = self.ndc_ingredients[ndc11]
        if not ingredients:
            self.stats["unmapped_ndc_no_rxnorm_ingredient"] += 1
            return []
        classes = [c for rxcui, _ in ingredients for c in self.ingredient_classes.get(rxcui, [])]
        tokens = atc_tokens(classes)  # type: ignore[arg-type]
        self.stats["mapped_ndc" if tokens else "unmapped_ndc_no_atc_class"] += 1
        return tokens

    def save(self) -> None:
        """Write the cache. Offline runs never change it. The file is replaced in one step so
        that another process never reads it half-written."""
        if self.cache_path is None or self.offline:
            return
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "format": CACHE_FORMAT,
            "ndc_ingredients": self.ndc_ingredients,
            "ingredient_atc": self.ingredient_classes,
        }
        tmp = self.cache_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=0, sort_keys=True))
        tmp.replace(self.cache_path)
