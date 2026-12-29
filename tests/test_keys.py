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
