"""Question-bank integrity engine.

Detects, with evidence, the ways a question bank quietly rots:

* exact duplicates
* shuffle duplicates   -- same question, options reordered, answer letter moved
* answer conflicts     -- same question + same option set, but the *correct
                          option content* differs between copies
* near duplicates      -- rare-shingle inverted index for candidate
                          generation, exact Jaccard verification, so 100k
                          questions need no O(n^2) pass (MinHash/LSH
                          signatures also exposed)
* numeric variants     -- stems identical except for numbers (110V -> 220V):
                          legitimate variants, classified separately, never
                          reported as duplicates to delete
* negation flips       -- "which is correct" vs "which is incorrect": near
                          identical text, opposite answer logic, high risk
* image duplicates     -- identical image hash (file hash or perceptual hash)

Nothing is ever auto-deleted. Every finding carries a similarity score,
a human-readable diff, a severity, and a recommended action
(merge / review / keep).
"""
from __future__ import annotations

import hashlib
import re
import unicodedata
import zlib
from functools import lru_cache
from dataclasses import dataclass, field
from typing import Iterable, Optional, Sequence

__all__ = [
    "Question", "Finding", "Report", "ScanConfig", "Cluster",
    "normalize_text", "canonical_key", "answer_content", "answer_index",
    "shingles", "minhash_signature", "jaccard", "negation_markers",
    "scan_questions", "file_sha256", "average_hash_ppm",
    "effective_threshold", "completeness_score",
]

# --------------------------------------------------------------------------
# Normalization
# --------------------------------------------------------------------------

_OPTION_PREFIX = re.compile(r"^\s*[\(\[]?\s*[A-Ha-hＡ-Ｈ]\s*[\)\]\.、:：]\s*")
_WS = re.compile(r"\s+")
_NUMBER = re.compile(r"\d+(?:\.\d+)?")
_NUMBER_SPLIT = re.compile(r"(\d+(?:\.\d+)?)")
_PUNCT = re.compile(r"[^\w\u4e00-\u9fff]+", re.UNICODE)


_ASCII_PUNCT_TABLE = {i: " " for i in range(128)
                      if not (chr(i).isalnum() or chr(i) == "_")}


@lru_cache(maxsize=262144)
def normalize_text(text: str) -> str:
    """NFKC, lowercase, strip punctuation/whitespace. CJK-safe."""
    raw = str(text)
    if raw.isascii():  # NFKC is identity on ASCII
        return " ".join(raw.lower().translate(_ASCII_PUNCT_TABLE).split())
    t = unicodedata.normalize("NFKC", raw).lower()
    t = _PUNCT.sub(" ", t)
    return _WS.sub(" ", t).strip()


@lru_cache(maxsize=262144)
def normalize_option(text: str) -> str:
    raw = str(text)
    # Fast path: no "A." / "(A)" style prefix possible.
    if raw.isascii() and len(raw) > 1 and raw[1] not in ")].:：、" \
            and raw[0] not in "([ ":
        return normalize_text(raw)
    return normalize_text(_OPTION_PREFIX.sub("", raw))


def mask_numbers(normalized: str) -> tuple[str, tuple[str, ...]]:
    parts = _NUMBER_SPLIT.split(normalized)
    if len(parts) == 1:
        return normalized, ()
    return "#".join(parts[::2]), tuple(parts[1::2])


# Negation / polarity markers. A stem containing one asks for the *wrong*
# option; flipping it inverts the answer logic while barely changing text.
_NEGATION_MARKERS = (
    # English
    "incorrect", "incorrectly", "not correct", "not true", "untrue",
    "false", "except", "least likely", "least", "never", "which is not",
    "does not", "doesn't", "is not", "isn't", "are not", "aren't",
    "cannot", "can't", "wrong", "not an example", "not a valid",
    "not valid", "invalid", "fails to", "fail to", "avoid",
    "prohibited", "forbidden", "not appropriate", "inappropriate",
    "no longer", "not part of", "does not belong", "not belong",
    "which of the following is not", "all of the following except",
    # Traditional / Simplified Chinese
    "錯誤", "不正確", "何者非", "何者不是", "何者為非", "下列何者錯誤",
    "下列何者不", "哪一個不是", "哪一項不", "哪一個不", "不屬於",
    "不包括", "除外", "最不", "不應", "不可", "禁止", "避免",
    "不適當", "不恰當", "無效", "不成立", "不符合", "錯誤的",
    "不正确", "错误", "不属于", "不包括", "不适当", "无效", "不符合",
)


def negation_markers(stem: str) -> tuple[str, ...]:
    low = unicodedata.normalize("NFKC", str(stem)).lower()
    return tuple(m for m in _NEGATION_MARKERS if m in low)


# --------------------------------------------------------------------------
# Data model
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Question:
    id: str
    stem: str
    options: tuple[str, ...] = ()
    # answer may be: int index, letter "A"-"H", or the correct option text
    answer: object = None
    image_hash: Optional[str] = None
    category: Optional[str] = None
    explanation: Optional[str] = None

    @staticmethod
    def from_dict(d: dict, index: int = 0) -> "Question":
        if not isinstance(d, dict):
            raise ValueError(f"question #{index}: expected an object, got {type(d).__name__}")
        stem = d.get("stem", d.get("question", d.get("text")))
        if stem is None or str(stem).strip() == "":
            raise ValueError(f"question #{index}: missing 'stem' (question text)")
        raw_opts = d.get("options", d.get("choices", [])) or []
        if isinstance(raw_opts, dict):  # {"A": "...", "B": "..."}
            raw_opts = [raw_opts[k] for k in sorted(raw_opts)]
        if not isinstance(raw_opts, (list, tuple)):
            raise ValueError(f"question #{index}: 'options' must be a list")
        answer = d.get("answer", d.get("answer_index", d.get("correct")))
        return Question(
            id=str(d.get("id", index)),
            stem=str(stem),
            options=tuple(str(o) for o in raw_opts),
            answer=answer,
            image_hash=(str(d["image_hash"]) if d.get("image_hash") else None),
            category=(str(d["category"]) if d.get("category") else None),
            explanation=(str(d.get("explanation") or d.get("rationale"))
                         if (d.get("explanation") or d.get("rationale"))
                         else None),
        )


def answer_index(q: Question) -> Optional[int]:
    a = q.answer
    if a is None:
        return None
    if isinstance(a, bool):
        return None
    if isinstance(a, int):
        return a if 0 <= a < len(q.options) else None
    s = str(a).strip()
    if len(s) == 1 and s.upper() in "ABCDEFGH":
        i = ord(s.upper()) - ord("A")
        return i if i < len(q.options) else None
    if s.isdigit():
        i = int(s)
        return i if 0 <= i < len(q.options) else None
    target = normalize_option(s)
    for i, opt in enumerate(q.options):
        if normalize_option(opt) == target:
            return i
    return None


def answer_content(q: Question) -> Optional[str]:
    """Normalized text of the correct option -- letter-independent."""
    i = answer_index(q)
    if i is None:
        return None
    return normalize_option(q.options[i])


def canonical_key(q: Question) -> str:
    """Shuffle-invariant identity: normalized stem + sorted option set."""
    stem = normalize_text(q.stem)
    opts = sorted(normalize_option(o) for o in q.options)
    payload = stem + "\x00" + "\x00".join(opts)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _ordered_key(q: Question) -> str:
    stem = normalize_text(q.stem)
    opts = [normalize_option(o) for o in q.options]
    return hashlib.sha256((stem + "\x00" + "\x00".join(opts)).encode()).hexdigest()


# --------------------------------------------------------------------------
# Shingles + MinHash/LSH
# --------------------------------------------------------------------------

def shingles(text: str, k: int = 3) -> frozenset[int]:
    """Shingle hashes of normalized text.

    Word unigrams+bigrams when the stem has enough words (fast, and rare
    words make excellent index keys); character k-grams otherwise, which
    covers CJK stems that have no word spacing. Built-in string hash
    (SipHash, C speed); values are only compared within a single scan,
    so per-process randomization is harmless.
    """
    return _shingles_normalized(normalize_text(text), k)


def _shingles_normalized(normalized: str, k: int = 3) -> frozenset[int]:
    words = normalized.split()
    if len(words) >= 8:
        out = {hash(w) & 0xFFFFFFFF for w in words}
        out.update(hash(words[i] + " " + words[i + 1]) & 0xFFFFFFFF
                   for i in range(len(words) - 1))
        return frozenset(out)
    t = normalized.replace(" ", "")
    if len(t) < k:
        return frozenset({hash(t) & 0xFFFFFFFF}) if t else frozenset()
    return frozenset(hash(t[i:i + k]) & 0xFFFFFFFF
                     for i in range(len(t) - k + 1))


_PRIME = (1 << 61) - 1


def _perm_params(num_perm: int, seed: int = 20261219):
    # Deterministic LCG so signatures are reproducible across runs/machines.
    a, b, x = [], [], seed
    for _ in range(num_perm):
        x = (6364136223846793005 * x + 1442695040888963407) % (1 << 64)
        a.append((x % (_PRIME - 1)) + 1)
        x = (6364136223846793005 * x + 1442695040888963407) % (1 << 64)
        b.append(x % _PRIME)
    return a, b


def minhash_signature(shingle_set: frozenset[int], num_perm: int = 128,
                      params=None) -> tuple[int, ...]:
    if not shingle_set:
        return tuple([_PRIME] * num_perm)
    a, b = params if params else _perm_params(num_perm)
    sig = [_PRIME] * num_perm
    for h in shingle_set:
        for i in range(num_perm):
            v = (a[i] * h + b[i]) % _PRIME
            if v < sig[i]:
                sig[i] = v
    return tuple(sig)


def jaccard(a: frozenset, b: frozenset) -> float:
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    inter = len(a & b)
    return inter / (len(a) + len(b) - inter)


# --------------------------------------------------------------------------
# Findings
# --------------------------------------------------------------------------

@dataclass
class Finding:
    type: str            # exact_duplicate | shuffle_duplicate | answer_conflict
                         # | near_duplicate | numeric_variant | negation_flip
                         # | image_duplicate
    question_ids: list[str]
    similarity: float
    severity: str        # critical | high | medium | low | info
    recommendation: str  # merge | review | keep
    evidence: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "type": self.type,
            "question_ids": self.question_ids,
            "similarity": round(self.similarity, 4),
            "severity": self.severity,
            "recommendation": self.recommendation,
            "evidence": self.evidence,
        }


def completeness_score(q: Question) -> tuple[float, list[str]]:
    """How much information a copy carries; used to pick a cluster keeper.

    Explanation and figure are worth most (they are the expensive parts to
    recreate), then a resolvable answer, option count, stem length and
    category. Returns (score, human-readable reasons).
    """
    score, reasons = 0.0, []
    if q.explanation:
        score += 3.0
        reasons.append("has explanation")
    if q.image_hash:
        score += 2.0
        reasons.append("has figure")
    if answer_content(q) is not None:
        score += 2.0
        reasons.append("answer resolvable to an option")
    if q.options:
        score += min(len(q.options), 6) * 0.25
        reasons.append(f"{len(q.options)} options")
    stem_len = len(normalize_text(q.stem).replace(" ", ""))
    score += min(stem_len, 120) / 120.0
    if stem_len >= 40:
        reasons.append("complete stem")
    if q.category:
        score += 0.5
        reasons.append("categorized")
    return score, reasons


@dataclass
class Cluster:
    """A connected group of duplicate-ish questions (union-find)."""
    question_ids: list[str]
    finding_types: list[str]
    keep_id: Optional[str]
    keep_reasons: list[str]
    merge_candidates: list[str]   # everyone except the keeper; never auto-deleted
    recommendation: str           # merge | review

    def to_dict(self) -> dict:
        return {"question_ids": self.question_ids,
                "finding_types": self.finding_types,
                "keep_id": self.keep_id,
                "keep_reasons": self.keep_reasons,
                "merge_candidates": self.merge_candidates,
                "recommendation": self.recommendation}


# Finding types that mean "these are copies of one question" and therefore
# belong in a duplicate cluster. numeric_variant (keep both) and
# negation_flip (opposite logic) are deliberately excluded.
_CLUSTER_TYPES = {"exact_duplicate", "shuffle_duplicate", "near_duplicate",
                  "image_duplicate", "answer_conflict"}


@dataclass
class Report:
    total_questions: int
    findings: list[Finding]
    questions: tuple = field(default=(), repr=False)

    def summary(self) -> dict:
        counts: dict[str, int] = {}
        for f in self.findings:
            counts[f.type] = counts.get(f.type, 0) + 1
        return {"total_questions": self.total_questions,
                "total_findings": len(self.findings), "by_type": counts,
                "duplicate_clusters": len(self.clusters())}

    def clusters(self) -> list[Cluster]:
        """Union-find over duplicate findings; recommend a keeper per group.

        The keeper is the most complete copy (explanation > figure >
        resolvable answer > options/stem/category). Clusters containing an
        answer conflict are 'review', never 'merge': resolve which answer
        is right before merging anything. Nothing is auto-deleted.
        """
        parent: dict[str, str] = {}

        def find(x: str) -> str:
            parent.setdefault(x, x)
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def union(a: str, b: str) -> None:
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[rb] = ra

        types_by_root: dict[str, set] = {}
        members: dict[str, set] = {}
        for f in self.findings:
            if f.type not in _CLUSTER_TYPES or len(f.question_ids) < 2:
                continue
            for other in f.question_ids[1:]:
                union(f.question_ids[0], other)
        for f in self.findings:
            if f.type not in _CLUSTER_TYPES or len(f.question_ids) < 2:
                continue
            root = find(f.question_ids[0])
            types_by_root.setdefault(root, set()).add(f.type)
            members.setdefault(root, set()).update(f.question_ids)

        by_id = {q.id: q for q in self.questions}
        out: list[Cluster] = []
        for root, ids in members.items():
            id_list = sorted(ids)
            scored = []
            for qid in id_list:
                q = by_id.get(qid)
                if q is not None:
                    scored.append((completeness_score(q), qid))
            if scored:
                (best_score, reasons), keep_id = max(
                    scored, key=lambda t: t[0][0])  # ties: first copy wins
                keep_reasons = reasons or ["most complete copy in cluster"]
            else:
                keep_id, keep_reasons = id_list[0], ["first copy (no metadata)"]
            ftypes = sorted(types_by_root[root])
            out.append(Cluster(
                question_ids=id_list, finding_types=ftypes,
                keep_id=keep_id, keep_reasons=keep_reasons,
                merge_candidates=[i for i in id_list if i != keep_id],
                recommendation=("review" if "answer_conflict" in ftypes
                                else "merge")))
        out.sort(key=lambda c: (-len(c.question_ids), c.question_ids))
        return out

    def to_dict(self) -> dict:
        return {"summary": self.summary(),
                "findings": [f.to_dict() for f in self.findings],
                "clusters": [c.to_dict() for c in self.clusters()]}


@dataclass
class ScanConfig:
    near_threshold: float = 0.70   # exact Jaccard on stem shingles
    num_perm: int = 128
    bands: int = 32                # LSH bands; rows = num_perm // bands
    shingle_size: int = 3
    # Short stems make Jaccard jumpy (a 10-character CJK stem sharing a
    # template with an unrelated question scores like a duplicate).
    # With the guard on, short stems must clear a higher, length-aware
    # bar and their option sets must also agree. Turn it off to reproduce
    # the v0.1 behaviour (used by benchmarks/short_stem.py).
    short_stem_guard: bool = True


def effective_threshold(stem_char_len: int, cfg: ScanConfig) -> float:
    """Length-aware near-duplicate threshold for the shorter stem."""
    if not cfg.short_stem_guard:
        return cfg.near_threshold
    if stem_char_len < 12:
        return max(cfg.near_threshold, 0.90)
    if stem_char_len < 20:
        return max(cfg.near_threshold, 0.82)
    if stem_char_len < 30:
        return max(cfg.near_threshold, 0.75)
    return cfg.near_threshold


# --------------------------------------------------------------------------
# Image hashing interface
# --------------------------------------------------------------------------

def file_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def average_hash_ppm(data: bytes) -> str:
    """Perceptual average-hash for binary PPM/PGM (P6/P5), zero-dependency.

    For JPEG/PNG, decode with your imaging library and pass the resulting
    hash as Question.image_hash -- the engine only compares hash strings.
    """
    parts = data.split(None, 4)
    if len(parts) < 4 or parts[0] not in (b"P6", b"P5"):
        raise ValueError("expected binary PPM (P6) or PGM (P5) data")
    magic = parts[0]
    # header: magic width height maxval, single whitespace, then raster
    idx, fields = 0, []
    while len(fields) < 4:
        while idx < len(data) and data[idx:idx + 1].isspace():
            idx += 1
        if data[idx:idx + 1] == b"#":
            while idx < len(data) and data[idx:idx + 1] != b"\n":
                idx += 1
            continue
        start = idx
        while idx < len(data) and not data[idx:idx + 1].isspace():
            idx += 1
        fields.append(data[start:idx])
    idx += 1  # single whitespace after maxval
    width, height, maxval = int(fields[1]), int(fields[2]), int(fields[3])
    channels = 3 if magic == b"P6" else 1
    raster = data[idx:idx + width * height * channels]
    if len(raster) < width * height * channels:
        raise ValueError("truncated image raster")
    # downsample to 8x8 grayscale, threshold at mean
    cells = []
    for cy in range(8):
        for cx in range(8):
            total, count = 0, 0
            y0, y1 = cy * height // 8, max(cy * height // 8 + 1, (cy + 1) * height // 8)
            x0, x1 = cx * width // 8, max(cx * width // 8 + 1, (cx + 1) * width // 8)
            for y in range(y0, min(y1, height)):
                for x in range(x0, min(x1, width)):
                    p = (y * width + x) * channels
                    total += sum(raster[p:p + channels]) // channels
                    count += 1
            cells.append(total / max(count, 1))
    mean = sum(cells) / len(cells)
    bits = "".join("1" if c >= mean else "0" for c in cells)
    return f"ahash:{int(bits, 2):016x}"


# --------------------------------------------------------------------------
# Scanner
# --------------------------------------------------------------------------

def scan_questions(questions: Sequence[Question],
                   config: Optional[ScanConfig] = None) -> Report:
    cfg = config or ScanConfig()
    qs = list(questions)
    n = len(qs)
    findings: list[Finding] = []
    handled_pairs: set[tuple[int, int]] = set()

    def pair_key(i: int, j: int) -> tuple[int, int]:
        return (i, j) if i < j else (j, i)

    # ---- Precompute once per question (v0.2: this was the hot spot) ----
    from collections import defaultdict
    norm_stems: list[str] = []
    norm_opts: list[tuple[str, ...]] = []
    canonical_keys: list = []
    ordered_keys: list = []
    answers: list[Optional[str]] = []
    stem_lens: list[int] = []
    groups: dict = defaultdict(list)
    masked_groups: dict = defaultdict(list)
    stem_nums: list[tuple[str, ...]] = []
    opt_nums: list[tuple[str, ...]] = []
    masked_opt_sets: list[frozenset] = []
    for idx, q in enumerate(qs):
        stem = normalize_text(q.stem)
        opts = tuple(normalize_option(o) for o in q.options)
        norm_stems.append(stem)
        norm_opts.append(opts)
        # Tuple keys hash the (already cached-hash) strings directly;
        # no sha256/joins needed for in-scan grouping.
        canonical = (stem, tuple(sorted(opts)))
        canonical_keys.append(canonical)
        ordered_keys.append((stem, opts))
        groups[canonical].append(idx)
        masked_stem, snums = mask_numbers(stem)
        stem_nums.append(snums)
        masked_opts, onums = [], []
        for opt in opts:
            m, nums = mask_numbers(opt)
            if nums:
                # "1 ampere" vs "2 amperes": singular/plural is part of
                # the numeric change, not a different option.
                m = " ".join(w[:-1] if len(w) > 3 and w.endswith("s")
                             and w.isalpha() else w for w in m.split())
            masked_opts.append(m)
            onums.extend(nums)
        opt_nums.append(tuple(onums))
        masked_opt_sets.append(frozenset(masked_opts))
        if snums or onums:
            masked_groups[(masked_stem,
                           tuple(sorted(masked_opts)))].append(idx)
        # Inline answer_index against precomputed normalized options.
        a, ai = q.answer, None
        if isinstance(a, int) and not isinstance(a, bool):
            ai = a if 0 <= a < len(opts) else None
        elif a is not None:
            s = str(a).strip()
            if len(s) == 1 and s.upper() in "ABCDEFGH":
                k = ord(s.upper()) - ord("A")
                ai = k if k < len(opts) else None
            elif s.isdigit():
                k = int(s)
                ai = k if 0 <= k < len(opts) else None
            else:
                target = normalize_option(s)
                ai = opts.index(target) if target in opts else None
        answers.append(opts[ai] if ai is not None else None)
        stem_lens.append(len(stem.replace(" ", "")))

    # ---- 1. Canonical groups: exact / shuffle / answer conflict --------
    for idxs in groups.values():
        if len(idxs) < 2:
            continue
        group_answers = {answers[i] for i in idxs}
        group_answers.discard(None)
        ordered = {ordered_keys[i] for i in idxs}
        ids = [qs[i].id for i in idxs]
        for x in range(len(idxs)):
            for y in range(x + 1, len(idxs)):
                handled_pairs.add(pair_key(idxs[x], idxs[y]))
        if len(group_answers) > 1:
            findings.append(Finding(
                type="answer_conflict", question_ids=ids, similarity=1.0,
                severity="critical", recommendation="review",
                evidence={
                    "diff": "identical stem and option set, but correct option content differs",
                    "answer_contents": sorted(group_answers),
                    "answer_letters": [str(qs[i].answer) for i in idxs],
                }))
        elif len(ordered) == 1:
            findings.append(Finding(
                type="exact_duplicate", question_ids=ids, similarity=1.0,
                severity="medium", recommendation="merge",
                evidence={"diff": "stem, option order and answer are identical"}))
        else:
            findings.append(Finding(
                type="shuffle_duplicate", question_ids=ids, similarity=1.0,
                severity="medium", recommendation="merge",
                evidence={
                    "diff": "same stem and option set, options reordered; "
                            "answer letter moved but answer content is the same",
                    "answer_content": next(iter(group_answers), None),
                    "answer_letters": [str(qs[i].answer) for i in idxs],
                }))

    # ---- 2. Numeric variants: masked stem+options identical, numbers --
    # ---- differ in the stem OR in the options (v0.2) -------------------
    for idxs in masked_groups.values():
        if len(idxs) < 2:
            continue
        number_sets = {(stem_nums[i], opt_nums[i]) for i in idxs}
        if len(number_sets) < 2:
            continue  # same numbers -> handled by canonical/near passes
        fresh = [i for i in idxs
                 if any(pair_key(i, j) not in handled_pairs
                        for j in idxs if j != i)]
        if len(fresh) < 2:
            continue
        for x in range(len(fresh)):
            for y in range(x + 1, len(fresh)):
                handled_pairs.add(pair_key(fresh[x], fresh[y]))
        findings.append(Finding(
            type="numeric_variant", question_ids=[qs[i].id for i in fresh],
            similarity=1.0, severity="info", recommendation="keep",
            evidence={
                "diff": "identical except for numbers (stem and/or options); "
                        "legitimate parameter variants, do not delete as "
                        "duplicates",
                "numbers": {qs[i].id: {"stem": list(stem_nums[i]),
                                       "options": list(opt_nums[i])}
                            for i in fresh},
            }))

    # ---- 3. Near duplicates + negation flips ---------------------------
    # Candidate generation: rare-shingle inverted index with pruning.
    # Each question indexes only its rarest-prefix shingles; buckets are
    # capped; a pair must share >= 2 indexed
    # shingles (or >= 1 when either side indexed very few, e.g. short
    # stems) before it is verified. Every surviving candidate is checked
    # with exact Jaccard -- reported similarities are exact, never
    # estimates -- and recall is measured against brute force in
    # benchmarks/bench.py. MinHash signatures remain available via
    # minhash_signature() for consumers who want LSH banding themselves.
    from collections import Counter
    shingle_sets = [_shingles_normalized(s, cfg.shingle_size)
                    for s in norm_stems]
    freq: Counter = Counter()
    for s in shingle_sets:
        freq.update(s)
    rare_cap = max(10, n // 2000)
    indexed_count = [0] * n
    rare_lists: list[list[int]] = []
    import math
    for i, s in enumerate(shingle_sets):
        if not s:
            rare_lists.append([])
            continue
        # Prefix-filter length: a pair at Jaccard >= threshold must share
        # an element of both rarest-prefixes, so indexing exactly the
        # prefix (capped) keeps recall while buckets stay small. A fixed
        # small prefix misses near-duplicates whose unique shingles are
        # all rarer than the shared ones.
        prefix = min(16, max(3, len(s) - math.ceil(cfg.near_threshold
                                                   * len(s)) + 1))
        # Stable double sort = (freq, hash) global order without building
        # a rank table over every distinct shingle.
        rarest = sorted(sorted(s), key=freq.__getitem__)[:prefix]
        rare = [h for h in rarest if freq[h] <= rare_cap]
        if len(rare) < 3:
            rare = [h for h in rarest[:3] if freq[h] <= 200]
        indexed_count[i] = len(rare)
        rare_lists.append(rare)
    # Prune singleton buckets before building the index: a shingle only
    # one question indexes can never produce a pair, and at 100k scale
    # most rare shingles are singletons.
    bucket_counts: Counter = Counter()
    for rare in rare_lists:
        bucket_counts.update(rare)
    index: dict = defaultdict(list)
    for i, rare in enumerate(rare_lists):
        for h in rare:
            if 2 <= bucket_counts[h] <= 100:
                index[h].append(i)
    del rare_lists, bucket_counts, freq

    pair_hits: dict[tuple[int, int], int] = {}
    for idxs in index.values():
        if len(idxs) < 2 or len(idxs) > 100:
            continue  # giant bucket = boilerplate; avoid quadratic blowup
        for x in range(len(idxs)):
            a = idxs[x]
            la = len(shingle_sets[a])
            for y in range(x + 1, len(idxs)):
                b = idxs[y]
                lb = len(shingle_sets[b])
                if min(la, lb) / max(la, lb) < cfg.near_threshold:
                    continue
                key = pair_key(a, b)
                pair_hits[key] = pair_hits.get(key, 0) + 1

    opt_sets: list = [None] * n
    neg_cache: list = [None] * n

    def opt_set(k: int) -> frozenset:
        if opt_sets[k] is None:
            opt_sets[k] = frozenset(norm_opts[k])
        return opt_sets[k]

    def neg(k: int) -> tuple:
        if neg_cache[k] is None:
            neg_cache[k] = negation_markers(qs[k].stem)
        return neg_cache[k]
    for (i, j), hits in pair_hits.items():
        if (i, j) in handled_pairs:
            continue
        if hits < 2 and min(indexed_count[i], indexed_count[j]) >= 10:
            continue  # shared only one rare shingle: template coincidence
        sim = jaccard(shingle_sets[i], shingle_sets[j])
        neg_i, neg_j = neg(i), neg(j)
        flipped = bool(neg_i) != bool(neg_j)
        oi, oj = opt_set(i), opt_set(j)
        opt_sim = jaccard(oi, oj) if (oi or oj) else 1.0
        if sim < cfg.near_threshold:
            # Short flipped stems ("...correct?" vs "...incorrect?" in
            # 8 CJK characters) score ~0.5 on trigrams -- below the near
            # bar, but with near-identical options they are exactly the
            # dangerous pair. Admit them on option evidence.
            if not (flipped and sim >= 0.45 and opt_sim >= 0.75):
                continue
        # Short-stem guard: length-aware bar + option-set agreement.
        # Negation flips are exempt from the higher bar (a flipped short
        # stem is exactly the dangerous case).
        combined = 0.75 * sim + 0.25 * opt_sim
        eff = effective_threshold(min(stem_lens[i], stem_lens[j]), cfg)
        if not flipped and eff > cfg.near_threshold and combined < eff:
            continue
        handled_pairs.add((i, j))
        if flipped:
            findings.append(Finding(
                type="negation_flip", question_ids=[qs[i].id, qs[j].id],
                similarity=sim, severity="high", recommendation="review",
                evidence={
                    "diff": "near-identical stems but polarity differs "
                            "(one asks for the correct option, the other for "
                            "the incorrect one); answer logic is inverted -- "
                            "never auto-delete as a duplicate",
                    "negation_markers": {qs[i].id: list(neg_i),
                                         qs[j].id: list(neg_j)},
                    "answer_contents": [answers[i], answers[j]],
                    "option_similarity": round(opt_sim, 4),
                }))
            continue
        # Numeric variant that slipped past the masked grouping (e.g.
        # option order + numbers both changed): reclassify, never merge.
        mi, ni = mask_numbers(norm_stems[i])
        mj, nj = mask_numbers(norm_stems[j])
        # Options must also match once numbers are masked; a boilerplate
        # stem with unrelated options that merely contain different
        # numbers is not a numeric variant.
        if (mi == mj and masked_opt_sets[i] == masked_opt_sets[j]
                and (ni != nj or opt_nums[i] != opt_nums[j])):
            findings.append(Finding(
                type="numeric_variant", question_ids=[qs[i].id, qs[j].id],
                similarity=sim, severity="info", recommendation="keep",
                evidence={"diff": "identical except for numbers",
                          "numbers": {
                              qs[i].id: {"stem": list(ni),
                                         "options": list(opt_nums[i])},
                              qs[j].id: {"stem": list(nj),
                                         "options": list(opt_nums[j])}}}))
            continue
        ans_i, ans_j = answers[i], answers[j]
        conflict = ans_i is not None and ans_j is not None and ans_i != ans_j
        findings.append(Finding(
            type="near_duplicate", question_ids=[qs[i].id, qs[j].id],
            similarity=sim,
            severity="high" if conflict else "medium",
            recommendation="review" if conflict else "merge",
            evidence={
                "diff": "stem shingle Jaccard above threshold",
                "answer_contents": [ans_i, ans_j],
                "answer_conflict": conflict,
                "option_similarity": round(opt_sim, 4),
                "combined_similarity": round(combined, 4),
                "effective_threshold": eff,
            }))

    # ---- 4. Image duplicates -------------------------------------------
    by_image: dict = defaultdict(list)
    for i, q in enumerate(qs):
        if q.image_hash:
            by_image[q.image_hash].append(i)
    for h, idxs in by_image.items():
        if len(idxs) < 2:
            continue
        findings.append(Finding(
            type="image_duplicate", question_ids=[qs[i].id for i in idxs],
            similarity=1.0, severity="low", recommendation="review",
            evidence={"diff": "identical image hash; check whether the "
                              "questions are truly the same or reuse a figure",
                      "image_hash": h}))

    order = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}
    findings.sort(key=lambda f: (order[f.severity], f.type, f.question_ids))
    return Report(total_questions=n, findings=findings, questions=tuple(qs))
