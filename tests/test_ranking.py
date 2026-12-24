from clippo.ranking import Cue, Token, overlap, rank


def podcast():
    cues, words = [], []
    for point in range(0, 3_000_000, 5_000):
        text = "Kenapa pendidikan podcast membutuhkan contoh nyata dan perubahan kebiasaan?"
        cues.append(Cue(point, point + 4500, text))
        words.extend(Token(point + i * 350, point + (i + 1) * 350, token, True)
                     for i, token in enumerate(text.split()))
    return cues, words


def test_fifty_minute_ranking_is_deterministic_and_bounded():
    cues, words = podcast()
    first = rank(3_000_000, cues, words)
    assert first == rank(3_000_000, cues, words)
    results, reason, sampled = first
    assert results and reason is None and not sampled
    assert len(results) <= 10
    for index, item in enumerate(results):
        length = item.end_ms - item.start_ms
        assert 30_000 <= length <= 60_000
        assert 0 <= item.start_ms < item.end_ms <= 3_000_000
        for previous in results[:index]:
            other = previous.end_ms - previous.start_ms
            shared = overlap(item.start_ms, item.end_ms, previous.start_ms, previous.end_ms)
            assert shared / (length + other - shared) <= .35
            assert shared / min(length, other) <= .8


def test_empty_and_short_inputs():
    assert rank(1_000, [], [])[1] == "source_too_short"
    assert rank(60_000, [], [])[1] == "insufficient_transcript"
    cues, words = podcast()
    assert rank(3_000_000, cues, words, threshold=100)[1] == "below_cutoff"
