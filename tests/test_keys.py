"""A Gemini key Google turns away rests for the day, or for a minute, and then comes back by itself."""

import math

import pytest

from craig_transcriber.llm import gemini, keys
from craig_transcriber.llm.base import LLMUnavailable, ProviderChain

# Google's refusals, cut down: the limit's name says which it is, and it says how long to wait
PER_DAY = ("429 RESOURCE_EXHAUSTED. {'error': {'code': 429, 'message': 'You exceeded your current quota.', 'details': "
           "[{'violations': [{'quotaId': 'GenerateRequestsPerDayPerProjectPerModel-FreeTier'}]}, {'retryDelay': '33s'}]}}")
PER_MINUTE = ("429 RESOURCE_EXHAUSTED. {'error': {'code': 429, 'details': "
              "[{'violations': [{'quotaId': 'GenerateRequestsPerMinutePerProjectPerModel-FreeTier'}]}, {'retryDelay': '20s'}]}}")


class Clock:
    def __init__(self, monkeypatch):
        self.now, self.day = 1_000_000.0, "2026-12-04"
        monkeypatch.setattr(keys.time, "time", lambda: self.now)
        monkeypatch.setattr(keys, "quota_day", lambda: self.day)

    def sleep(self, seconds):
        self.now += seconds


def pool_of(tmp_path, *names):
    return keys.KeyPool(list(names), daily_limit=20, model="m", make_client=lambda k: k, usage_file=tmp_path / "usage.json")


def test_how_long_a_key_rests():
    assert keys.rest_for(PER_DAY) == math.inf
    assert keys.rest_for(PER_MINUTE) == 20
    assert keys.rest_for("429 RESOURCE_EXHAUSTED") == keys.REST_S          # Google didn't say


def test_a_key_out_for_the_day_comes_back_the_next_day(tmp_path, monkeypatch):
    clock = Clock(monkeypatch)
    pool = pool_of(tmp_path, "a", "b")
    pool.mark_exhausted("key 1", PER_DAY)
    assert pool.current() == ("key 2", "b") and pool.left_today() == 20     # the other key takes over
    pool.mark_exhausted("key 2", PER_DAY)
    assert (pool.current(), pool.wait_s(), pool.left_today()) == (None, None, 0)
    clock.sleep(86_400)                                                     # the server runs on: a new quota day
    clock.day = "2026-12-05"
    assert pool.current() == ("key 1", "a") and pool.left_today() == 40


def test_a_key_asked_too_fast_rests_as_long_as_google_says(tmp_path, monkeypatch):
    clock = Clock(monkeypatch)
    pool = pool_of(tmp_path, "a")
    pool.mark_exhausted("key 1", PER_MINUTE)
    assert pool.current() is None and pool.wait_s() == 20
    assert pool.left_today() == 20                                          # its day's calls are still there
    clock.sleep(20)
    assert pool.current() == ("key 1", "a")


def test_a_whole_answer_waits_out_the_minute_and_the_chat_says_when_to_try(tmp_path, monkeypatch):
    clock = Clock(monkeypatch)
    monkeypatch.setattr(gemini.time, "sleep", clock.sleep)

    class TooFast(Exception):
        code = 429

    calls = []

    class Models:
        def generate_content(self, **kw):
            calls.append(clock.now)
            if len(calls) == 1:
                raise TooFast(PER_MINUTE)
            return type("R", (), {"text": "answer", "candidates": []})()

        def generate_content_stream(self, **kw):
            raise AssertionError("the chat doesn't ask a resting key")

    monkeypatch.setattr(gemini.GeminiProvider, "_config", lambda *a: None)
    provider = gemini.GeminiProvider.__new__(gemini.GeminiProvider)
    provider.model, provider.thinking_budget = "m", None
    provider.pool = keys.KeyPool(["a"], 20, "m", make_client=lambda k: type("C", (), {"models": Models()})(),
                                 usage_file=tmp_path / "usage.json")
    assert provider.complete("s", "p") == "answer"
    assert calls[1] - calls[0] >= 20                                        # waited, then the same key again

    provider.pool.mark_exhausted("key 1", PER_MINUTE)
    with pytest.raises(LLMUnavailable, match="try again in 20 s"):
        list(provider.stream("s", "p"))
    provider.pool.mark_exhausted("key 1", PER_DAY)
    with pytest.raises(LLMUnavailable, match="daily call limit"):
        provider.complete("s", "p")


def test_the_health_panel_shows_each_key(tmp_path, monkeypatch):
    Clock(monkeypatch)
    pool = pool_of(tmp_path, "a", "b")
    pool.count_call("key 1")
    pool.mark_exhausted("key 1", PER_MINUTE)
    pool.mark_exhausted("key 2", PER_DAY)
    assert pool.report() == [{"key": "key 1", "used": 1, "limit": 20, "resting_s": 20},
                             {"key": "key 2", "used": 0, "limit": 20, "resting_s": None}]


def test_the_chat_waits_for_no_key_and_leaves_a_busy_model_for_the_next(tmp_path, monkeypatch):
    clock = Clock(monkeypatch)
    monkeypatch.setattr(gemini.time, "sleep", clock.sleep)
    monkeypatch.setattr(gemini.GeminiProvider, "_config", lambda *a: None)

    class Busy(Exception):
        code = 503

    def provider(name, answers, hurry):
        class Models:
            def generate_content(self, **kw):
                answer = answers.pop(0)
                if isinstance(answer, Exception):
                    raise answer
                return type("R", (), {"text": answer, "candidates": []})()
        p = gemini.GeminiProvider.__new__(gemini.GeminiProvider)
        p.model, p.thinking_budget, p.hurry = name, None, hurry
        p.pool = keys.KeyPool(["a"], 20, name, make_client=lambda k: type("C", (), {"models": Models()})(),
                              usage_file=tmp_path / f"{name}.json")
        return p

    started = clock.now
    first, second = provider("quick-one", [Busy("overloaded")], True), provider("next-one", ["the next one's"], False)
    assert ProviderChain([first, second]).quick("s", "p") == "the next one's" and clock.now == started
    first.pool.mark_exhausted("key 1", PER_MINUTE)                          # resting for 20 s: not waited for either
    second = provider("next-one", ["again"], False)
    assert ProviderChain([first, second]).quick("s", "p") == "again" and clock.now == started
    # a reading in the background asks the busy one again
    patient = provider("patient", [Busy("overloaded"), "worth the wait"], True)
    assert patient.complete("s", "p") == "worth the wait" and clock.now > started


def test_two_names_for_one_model_share_its_calls_and_a_busy_one_isnt_asked_twice(tmp_path, monkeypatch):
    Clock(monkeypatch)
    monkeypatch.setattr(gemini.GeminiProvider, "_config", lambda *a: None)

    class Busy(Exception):
        code = 503
    asked, answers = [], []

    def provider(name):
        class Models:
            def generate_content(self, **kw):
                asked.append(kw["model"])
                answer = answers.pop(0)
                if isinstance(answer, Exception):
                    raise answer
                return type("R", (), {"text": answer, "candidates": [], "model_version": "gemini-3.8-flash-001"})()
        p = gemini.GeminiProvider.__new__(gemini.GeminiProvider)
        p.model, p.thinking_budget, p.persist = name, None, False
        p.pool = keys.KeyPool(["a", "b"], 20, name, make_client=lambda k: type("C", (), {"models": Models()})(),
                              usage_file=tmp_path / "usage.json")
        return p
    latest, named = provider("gemini-flash-latest"), provider("gemini-3.8-flash")
    chain = ProviderChain([latest, named])
    answers[:] = [Busy("503"), Busy("503")]                                  # not known to be one yet: each is asked, once
    with pytest.raises(LLMUnavailable):
        chain.complete("s", "p")
    assert asked == ["gemini-flash-latest", "gemini-3.8-flash"]
    answers[:] = ["yes"]
    assert chain.complete("s", "p") == "yes" and named.counted_as == latest.counted_as == "gemini-3.8-flash"
    assert latest.pool.left_today() == named.pool.left_today() == 40 - 3     # what each was asked, together
    assert chain.describe() == "gemini-flash-latest (37 calls left today) → gemini-3.8-flash (the same calls)"
    asked.clear()
    answers[:] = [Busy("503")]
    with pytest.raises(LLMUnavailable):
        chain.complete("s", "p")
    assert asked == ["gemini-flash-latest"]
    latest.pool.mark_exhausted("key 1", PER_DAY)                             # out under one name: out under both
    assert named.pool.current()[0] == "key 2"

    # and Google's refusal says it too, when nothing was answered yet
    other = keys.KeyPool(["a"], 20, "gemini-pro-latest", make_client=lambda k: k, usage_file=tmp_path / "other.json")
    other.mark_exhausted("key 1", PER_DAY.replace("-FreeTier'", "-FreeTier', 'quotaDimensions': {'location': 'global', 'model': 'gemini-9-pro'}, 'quotaValue': '20'"))
    assert other.real() == "gemini-9-pro" and other.google_limit() == 20 and other.left_today() == 0


def test_keys_added_to_env_count_at_once_and_a_wrong_one_is_passed_over(tmp_path, monkeypatch, capsys):
    env = tmp_path / ".env"
    monkeypatch.setattr(keys, "ENV_FILE", env)
    for name in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    env.write_text("GEMINI_API_10=j\nGEMINI_API_2=b\nGEMINI_API=a\n", encoding="utf-8")
    assert keys.api_keys() == ["a", "b", "j"]                                # 10 after 2

    class Wrong(Exception):
        code = 400

    asked = []

    def client(key):
        class Models:
            def generate_content(self, **kw):
                asked.append(key)
                if key in ("a", "typo"):
                    raise Wrong("400 INVALID_ARGUMENT. API key not valid. 'reason': 'API_KEY_INVALID'")
                return type("R", (), {"text": key, "candidates": []})()
        return type("C", (), {"models": Models()})()

    monkeypatch.setattr(gemini.GeminiProvider, "_config", lambda *a: None)
    provider = gemini.GeminiProvider.__new__(gemini.GeminiProvider)
    provider.model, provider.thinking_budget = "m", None
    pool = provider.pool = keys.KeyPool(keys.api_keys, 20, "m", make_client=client, usage_file=tmp_path / "usage.json")
    assert provider.complete("s", "p") == "b" and asked == ["a", "b"]        # not stopped by the wrong key
    assert provider.complete("s", "p") == "b" and asked == ["a", "b", "b"]   # nor asked with it again
    assert "GEMINI_API:" in capsys.readouterr().err and pool.report()[0]["refused"] == "GEMINI_API"

    env.write_text("GEMINI_API=fixed\nGEMINI_API_2=b\nGEMINI_API_3=c\n", encoding="utf-8")       # no restart
    assert pool.left_today() == 58 and [r["key"] for r in pool.report()] == ["key 2", "key 4", "key 5"]
    pool.count_call("key 3")                                                 # a call begun with the one taken out
    for label in ("key 2", "key 4"):
        pool.mark_exhausted(label, PER_DAY)
    assert provider.complete("s", "p") == "c"
    env.write_text("", encoding="utf-8")                                     # being saved: what was known stands
    assert provider.complete("s", "p") == "c"
    env.write_text("GEMINI_API=typo\n", encoding="utf-8")
    with pytest.raises(LLMUnavailable, match="doesn't accept any"):
        provider.complete("s", "p")


def test_what_google_says_of_its_limit_is_remembered_by_the_next_program(tmp_path, monkeypatch):
    clock = Clock(monkeypatch)
    refusal = PER_DAY.replace("-FreeTier'", "-FreeTier', 'quotaValue': '5'")
    assert keys.daily_quota(refusal) == 5 and keys.daily_quota(PER_MINUTE) is None
    first = pool_of(tmp_path, "a", "b", "c")
    assert first.left_today() == 60                                          # the guess: 20 each
    first.count_call("key 2")
    first.mark_exhausted("key 1", refusal)
    second = pool_of(tmp_path, "a", "b", "c")                                 # the next command
    assert second.left_today() == 4 + 5 and second.current() == ("key 2", "b")
    assert [r["limit"] for r in second.report()] == [5, 5, 5] and second.report()[0]["resting_s"] is None
    for label in ("key 2", "key 3"):
        second.mark_exhausted(label, refusal)
    assert first.left_today() == 0 and "gives this model 5 a day" in first.why_none()
    second.works("key 2")
    assert pool_of(tmp_path, "a", "b", "c").current() == ("key 2", "b")
    clock.day = "2026-12-05"                                                 # the limit is known the next day too
    assert pool_of(tmp_path, "a", "b", "c").left_today() == 15


def test_scribe_keys_says_what_google_answers_for_each(tmp_path, monkeypatch, capsys):
    from craig_transcriber.cli import keys as cli
    Clock(monkeypatch)
    env = tmp_path / ".env"
    env.write_text("GEMINI_API=good\nGEMINI_API_2=spent\nGEMINI_API_3=typo\n", encoding="utf-8")
    monkeypatch.setattr(keys, "ENV_FILE", env)
    for name in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    asked = []

    def client(key):
        class Models:
            def generate_content(self, **kw):
                asked.append(key)
                if key != "good":
                    raise RuntimeError(PER_DAY if key == "spent" else "400 API_KEY_INVALID")
        return type("C", (), {"models": Models()})()
    monkeypatch.setattr(cli, "KeyPool", lambda *a: keys.KeyPool(*a, make_client=client, usage_file=tmp_path / "usage.json"))
    cli.main(["--model", "m", "--dry-run"])
    assert not asked and "3 tiny call(s)" in capsys.readouterr().out
    cli.main(["--model", "m"])
    out = capsys.readouterr().out
    assert "GEMINI_API: works" in out and "GEMINI_API_2: out for today" in out and "GEMINI_API_3: NOT ACCEPTED" in out
    assert "1 of 3 answer now" in out and "good" not in out and "typo" not in out
