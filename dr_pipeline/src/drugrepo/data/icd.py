"""ICD-10-CM hierarchy and ICD-9 -> ICD-10-CM conversion (CMS GEM).

A diagnosis token is five hierarchical sub-tokens (the paper's Hierarchical Sub-token
Aggregation):

    level 1  chapter            CH04
    level 2  block              E10-E14
    level 3  3-character code   E11      (the MLM prediction target in the paper)
    level 4  4-character code   E112
    level 5  5-character code   E1122    (longer ICD-10-CM codes are cut to 5 characters)

Levels that a code does not have are `[PAD]`.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

from ..errors import PipelineError
from .vocab import PAD

Token = tuple[str, str, str, str, str]
N_LEVELS = 5
_BLOCK_ID = re.compile(r"^([A-Z0-9]{3})(?:-([A-Z0-9]{3}))?$")


def normalize(code: str) -> str:
    return str(code).replace(".", "").strip().upper()


class IcdHierarchy:
    """Chapter and block of each 3-character ICD-10-CM category, from the CMS tabular XML.

    The table lists every category inside the section (block) it belongs to, and that is what is
    used. Ranges alone are not enough: some blocks contain others (V00-X58 contains V00-V09), and
    Z3A belongs to Z30-Z39 although it sorts after Z39."""

    def __init__(
        self,
        blocks: list[tuple[str, str, str]],
        categories: dict[str, tuple[str, str]] | None = None,
    ):
        """`blocks` holds (first, last, chapter label) per block, e.g. ("E10", "E14", "CH04");
        `categories` holds (chapter label, block id) per category listed in the table."""
        if not blocks:
            raise PipelineError("no ICD-10-CM blocks found; is this the tabular XML?")
        self.blocks = blocks
        self.categories = categories or {}
        self._cache: dict[str, tuple[str, str] | None] = {}

    @classmethod
    def from_tabular_xml(cls, path: str | Path) -> IcdHierarchy:
        root = ET.parse(path).getroot()
        blocks: dict[tuple[str, str, str], None] = {}  # ordered, without repeats
        categories: dict[str, tuple[str, str]] = {}
        for chapter in root.iter("chapter"):
            name = (chapter.findtext("name") or "").strip()
            if not name.isdigit():
                continue
            label = f"CH{int(name):02d}"
            for el in chapter.iter():
                if el.tag not in ("sectionRef", "section"):
                    continue
                match = _BLOCK_ID.match(el.attrib.get("id", ""))
                if not match:
                    continue
                # A block of one category has a bare id in the table ("Z66"). It is written as a
                # range too, so that a block never looks like the category below it.
                first, last = match[1], match[2] or match[1]
                blocks[(first, last, label)] = None
                for diag in el.findall("diag"):
                    category = normalize(diag.findtext("name") or "")
                    categories[category] = (label, f"{first}-{last}")
        return cls(list(blocks), categories)

    def chapter_block(self, category: str) -> tuple[str, str] | None:
        """(chapter label, block id) for a 3-character category, or None if no block covers it.
        A category that the table does not list (e.g. from a later release) gets the innermost
        block whose range contains it."""
        if category in self.categories:
            return self.categories[category]
        if category not in self._cache:
            containing = [b for b in self.blocks if b[0] <= category <= b[1]]
            # Innermost: the last to start and, among those, the first to end.
            containing.sort(key=lambda b: b[1])
            containing.sort(key=lambda b: b[0], reverse=True)
            self._cache[category] = (
                (containing[0][2], f"{containing[0][0]}-{containing[0][1]}") if containing else None
            )
        return self._cache[category]

    def levels(self, code: str) -> Token | None:
        """Five sub-tokens for an ICD-10-CM code, or None if its category is unknown."""
        code = normalize(code)
        if len(code) < 3:
            return None
        located = self.chapter_block(code[:3])
        if located is None:
            return None
        chapter, block = located
        return (
            chapter,
            block,
            code[:3],
            code[:4] if len(code) >= 4 else PAD,
            code[:5] if len(code) >= 5 else PAD,
        )


def load_gem_icd9_to_icd10(path: str | Path) -> dict[str, list[str]]:
    """Parse the CMS forward GEM (`*_I9gem.txt`): lines of `<icd9> <icd10> <flags>`.
    `NoDx` entries (no ICD-10 equivalent) are kept as an empty list."""
    gem: dict[str, list[str]] = {}
    for line in Path(path).read_text().splitlines():
        parts = line.split()
        if len(parts) < 2:
            continue
        icd9, icd10 = normalize(parts[0]), parts[1].strip()
        targets = gem.setdefault(icd9, [])
        if icd10.lower() != "nodx":
            targets.append(normalize(icd10))
    return gem


def collapse(tokens: list[Token]) -> Token | None:
    """Keep the levels on which every candidate agrees; deeper levels become PAD.
    Returns None if the candidates already differ at the chapter level."""
    agreed: list[str] = []
    for level in range(N_LEVELS):
        values = {t[level] for t in tokens}
        if len(values) != 1:
            break
        agreed.append(tokens[0][level])
    if not agreed:
        return None
    return (*agreed, *([PAD] * (N_LEVELS - len(agreed))))  # type: ignore[return-value]


def depth(token: Token) -> int:
    return sum(level != PAD for level in token)


# The paper's MLM target is the 3rd level, so every diagnosis token must reach it.
MIN_DEPTH = 3


class DiagnosisMapper:
    """Maps (icd_code, icd_version) from MIMIC-IV to a five-level ICD-10-CM token.

    ICD-9 codes go through the GEM. When one ICD-9 code has several ICD-10 candidates, the
    levels on which all candidates agree are kept (see `collapse`); if they agree on fewer than
    `MIN_DEPTH` levels the code is dropped. Results are cached and `stats` counts the outcome
    per distinct code, for the dataset summary."""

    def __init__(self, hierarchy: IcdHierarchy, gem: dict[str, list[str]]):
        self.hierarchy = hierarchy
        self.gem = gem
        self.stats: Counter[str] = Counter()
        self.collapsed_depth: Counter[int] = Counter()
        self._cache: dict[tuple[str, int], Token | None] = {}

    def __call__(self, icd_code: str, icd_version: int) -> Token | None:
        key = (normalize(icd_code), int(icd_version))
        if key not in self._cache:
            self._cache[key] = self._map(*key)
        return self._cache[key]

    def _map(self, code: str, version: int) -> Token | None:
        if version == 10:
            token = self.hierarchy.levels(code)
            self.stats["icd10_mapped" if token else "icd10_unknown_category"] += 1
            return token
        if version != 9:
            self.stats["unsupported_version"] += 1
            return None
        candidates = self.gem.get(code)
        if candidates is None:
            self.stats["icd9_not_in_gem"] += 1
            return None
        if not candidates:
            self.stats["icd9_no_icd10_equivalent"] += 1
            return None
        tokens = [t for t in (self.hierarchy.levels(c) for c in candidates) if t is not None]
        if len(tokens) != len(candidates):
            self.stats["icd9_candidate_unknown_category"] += 1
            return None
        merged = collapse(tokens)
        if merged is None:
            self.stats["icd9_candidates_disagree_at_chapter"] += 1
            return None
        if depth(merged) < MIN_DEPTH:
            self.stats["icd9_candidates_disagree_above_category"] += 1
            return None
        if len(candidates) == 1:
            self.stats["icd9_one_to_one"] += 1
        else:
            self.stats["icd9_one_to_many_collapsed"] += 1
            self.collapsed_depth[depth(merged)] += 1
        return merged
