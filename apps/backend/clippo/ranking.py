"""Deterministic, local transcript-only candidate scoring."""

import math
import re
import unicodedata
from bisect import bisect_left, bisect_right
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass

VERSION = "transcript-1"
STOP = set("a an and are as at be by for from in is it of on or that the this to we with yang dan di ke dari atau ini itu adalah untuk dengan pada".split())
FILLER = set("um uh hmm erm eh anu apa basically literally like".split())
HOOKS = ("kenapa", "ternyata", "masalahnya", "yang paling penting", "here is why", "the problem", "what if", "the most important", "how to")
WEIGHTS = {"topic": .30, "hook": .25, "completeness": .25, "density": .15, "non_filler": .05}


@dataclass(frozen=True)
class Cue:
    start: int
    end: int
    text: str


@dataclass(frozen=True)
class Token:
    start: int
    end: int
    text: str
    estimated: bool


@dataclass(frozen=True)
class Suggestion:
    start_ms: int
    end_ms: int
    score: float
    features: dict
    reasons: list[str]
    excerpt: str
    timing_quality: str


def normalize(value):
    return re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", value).casefold())


def unit(count, idf):
    vector = {token: amount * idf.get(token, 0) for token, amount in count.items()}
    norm = math.sqrt(sum(value * value for value in vector.values()))
    return {token: value / norm for token, value in vector.items()} if norm else {}


def topic_model(words):
    chunks = {}
    for word, tokens in words:
        bag = chunks.setdefault(word.start // 30_000, Counter())
        bag.update(token for token in tokens if token not in STOP and token not in FILLER)
    frequencies = Counter(token for chunk in chunks.values() for token in chunk)
    idf = {token: math.log((1 + len(chunks)) / (1 + count)) + 1 for token, count in frequencies.items()}
    centroid = Counter()
    for chunk in chunks.values():
        centroid.update(unit(chunk, idf))
    norm = math.sqrt(sum(value * value for value in centroid.values()))
    return idf, {token: value / norm for token, value in centroid.items()} if norm else {}


def nearest(values, point):
    index = bisect_left(values, point)
    options = values[max(0, index - 1):index + 1]
    return min(options, key=lambda value: (abs(value - point), value), default=point)


def overlap(start, end, left, right):
    return max(0, min(end, right) - max(start, left))


def coverage(start, end, intervals, ends):
    index = bisect_right(ends, start)
    total = 0
    for left, right in intervals[index:]:
        if left >= end:
            break
        total += overlap(start, end, left, right)
    return total


def rank(
    duration: int, cues: list[Cue], tokens: list[Token], *,
    min_ms: int = 30_000, max_ms: int = 60_000, threshold: int = 60, limit: int = 10,
    heartbeat: Callable[[], None] = lambda: None,
) -> tuple[list[Suggestion], str | None, bool]:
    if duration < min_ms:
        return [], "source_too_short", False
    if not tokens or not cues:
        return [], "insufficient_transcript", False
    cues = sorted(cues, key=lambda cue: (cue.start, cue.end))
    intervals = []
    for cue in cues:
        if intervals and cue.start <= intervals[-1][1]:
            intervals[-1] = (intervals[-1][0], max(intervals[-1][1], cue.end))
        else:
            intervals.append((cue.start, cue.end))
    ends = [end for _, end in intervals]
    cue_starts = sorted({cue.start for cue in cues})
    cue_ends = sorted({cue.end for cue in cues})
    start_edges, end_edges = set(cue_starts), set(cue_ends)
    openings = sorted(set(cue_starts) | set(range(0, duration, 10_000)))
    lengths = sorted({min_ms, max_ms, *(length for length in (30_000, 45_000, 60_000)
                                        if min_ms <= length <= max_ms)})
    raw = sorted({(min(start, duration - length), min(start, duration - length) + length)
                  for start in openings for length in lengths if length <= duration})
    sampled = len(raw) > 5000
    if sampled:
        raw = [raw[index * (len(raw) - 1) // 4999] for index in range(5000)]
    windows = set()
    for start, end in raw:
        left, right = nearest(cue_starts, start), nearest(cue_ends, end)
        if abs(left - start) <= 5000 and abs(right - end) <= 5000 and min_ms <= right - left <= max_ms:
            windows.add((left, right))
        else:
            windows.add((start, end))

    words = [(word, normalize(word.text)) for word in sorted(tokens, key=lambda word: (word.start, word.end))]
    starts = [word.start for word, _ in words]
    idf, centroid = topic_model(words)
    candidates = []
    usable = False
    for index, (start, end) in enumerate(sorted(windows)):
        if index % 100 == 0:
            heartbeat()
        if coverage(start, end, intervals, ends) < (end - start) * .2:
            continue
        first, last = bisect_left(starts, start), bisect_left(starts, end)
        slice_ = words[first:last]
        lexical = [token for _, normalized in slice_ for token in normalized]
        if len(lexical) < 8:
            continue
        usable = True
        count = Counter(token for token in lexical if token not in STOP and token not in FILLER)
        opening = " ".join(token for _, normalized in words[first:bisect_left(starts, start + 5000)]
                           for token in normalized)
        hooks = sum(f" {phrase} " in f" {opening} " for phrase in HOOKS)
        last_text = slice_[-1][0].text.rstrip()
        complete = (.4 * (start in start_edges) + .4 * (end in end_edges)
                    + .2 * last_text.endswith((".", "!", "?")))
        components = {
            "topic": min(1, sum(value * centroid.get(token, 0) for token, value in unit(count, idf).items())) if centroid else None,
            "hook": min(1, hooks * .6), "completeness": complete,
            "density": min(1, 500 * len(count) / (end - start)),
            "non_filler": 1 - sum(token in FILLER for token in lexical) / len(lexical),
        }
        total = sum(WEIGHTS[key] for key, value in components.items() if value is not None)
        score = round(100 * sum(WEIGHTS[key] * value for key, value in components.items()
                                if value is not None) / total, 4)
        if score < threshold:
            continue
        estimated = sum(word.estimated for word, _ in slice_)
        reasons = [key for key, value in components.items() if value is not None and value >= .55]
        if start not in start_edges or end not in end_edges:
            reasons.append("unsnapped_boundary")
        candidates.append(Suggestion(
            start, end, score, {
                key: {"score": round(value, 5), "weight": WEIGHTS[key] / total} if value is not None else None
                for key, value in components.items()
            }, reasons, " ".join(word.text for word, _ in slice_)[:500],
            "provided" if not estimated else "estimated" if estimated == len(slice_) else "mixed",
        ))
    selected = []
    for candidate in sorted(candidates, key=lambda item: (-item.score, item.start_ms, item.end_ms)):
        length = candidate.end_ms - candidate.start_ms
        for prior in selected:
            other = prior.end_ms - prior.start_ms
            shared = overlap(candidate.start_ms, candidate.end_ms, prior.start_ms, prior.end_ms)
            if shared / (length + other - shared) > .35 or shared / min(length, other) > .8:
                break
        else:
            selected.append(candidate)
            if len(selected) == limit:
                break
    return selected, None if selected else "below_cutoff" if usable else "insufficient_transcript", sampled
