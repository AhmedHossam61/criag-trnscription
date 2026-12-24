"""The speech backends' own logic with stand-ins for the models: no GPU, no downloads."""

from types import SimpleNamespace

import numpy as np
import pytest

from craig_transcriber.transcription.backends import (BACKENDS, CohereArabicBackend, FasterWhisperBackend,
                                                      QwenCleoBackend)

AUDIO = [np.zeros(16000, dtype=np.float32), np.zeros(8000, dtype=np.float32)]


def test_every_backend_is_listed_by_its_name():
    assert {name: b.name for name, b in BACKENDS.items()} == {n: n for n in BACKENDS}
    assert [n for n, b in BACKENDS.items() if b.supports_hotwords] == ["qwencleo", "qwen3asr"]


def test_qwencleo_keeps_the_models_language_or_reads_the_script():
    class Model:
        def transcribe(self, inputs, language, context=""):
            self.asked, self.context = (len(inputs), inputs[0][1], language), context
            return [SimpleNamespace(text="انا هعمل religion check", language="Arabic"),
                    SimpleNamespace(text="long rest", language=None)]

    b = QwenCleoBackend(language="ar")
    b.model = Model()
    out = b.transcribe_batch(AUDIO, 64)
    assert b.model.asked == (2, 16000, "Arabic") and b.model.max_new_tokens == 64
    assert b.model.context == ""                       # no names unless asked for
    b.hotwords = "Arnok, Klifra"
    b.transcribe_batch(AUDIO, 64)
    assert b.model.context == "Arnok, Klifra"
    assert out == [("انا هعمل religion check", "Arabic"), ("long rest", "en")]


def test_cohere_on_auto_keeps_whichever_tag_it_was_surer_of():
    b = CohereArabicBackend(language="auto")
    scores = {"ar": [("يلا بينا", -0.2), ("لونج رست", -1.5)], "en": [("yalla bina", -0.9), ("long rest", -0.3)]}
    asked = []
    b._decode_with_score = lambda audio, tag, n: asked.append(tag) or scores[tag]
    assert b.transcribe_batch(AUDIO, 64) == [("يلا بينا", "ar"), ("long rest", "en")]
    assert asked == ["ar", "en"]
    forced = CohereArabicBackend(language="en")
    forced._decode_with_score = lambda audio, tag, n: asked.append(tag) or scores[tag]
    assert forced.transcribe_batch(AUDIO, 64) == [("yalla bina", "en"), ("long rest", "en")]   # one pass only
    assert asked == ["ar", "en", "en"]


def test_whisper_joins_its_pieces_and_is_told_the_glossary():
    calls = []

    class Model:
        def transcribe(self, samples, **kw):
            calls.append(kw)
            return iter([SimpleNamespace(text=" I make a "), SimpleNamespace(text="religion check ")]), SimpleNamespace(language="en")

    b = FasterWhisperBackend(language="auto", hotwords="Arnok, Valthoraak")
    b.model = Model()
    assert b.transcribe_batch(AUDIO, 64) == [("I make a religion check", "en")] * 2
    assert calls[0]["language"] is None and calls[0]["initial_prompt"] == "Arnok, Valthoraak"
    assert calls[0]["condition_on_previous_text"] is False and calls[0]["vad_filter"] is False


def test_qwen3asr_sends_the_hotwords_and_reads_the_parsed_answer():
    torch = pytest.importorskip("torch")
    from craig_transcriber.transcription.backends import Qwen3ASRBackend

    class Inputs(dict):
        def to(self, device, dtype):
            return self

    class Processor:
        def apply_transcription_request(self, **request):
            self.request = request
            return Inputs(input_ids=torch.zeros((2, 3), dtype=torch.long))

        def decode(self, generated, return_format):
            self.generated = tuple(generated.shape)
            return [{"transcription": "Valthoraak", "language": "English"}, {"transcription": "يلا", "language": ""}]

    class Model:
        device, dtype = "cpu", torch.float16

        def generate(self, **kw):
            self.kw = kw
            return torch.zeros((2, 7), dtype=torch.long)

    b = Qwen3ASRBackend(language="ar", hotwords="Valthoraak")
    b.processor, b.model = Processor(), Model()
    assert b.transcribe_batch(AUDIO, 32) == [("Valthoraak", "en"), ("يلا", "ar")]
    req = b.processor.request
    assert len(req["audio"]) == 2 and req["language"] == ["Arabic", "Arabic"] and req["prompt"] == "Valthoraak"
    assert b.model.kw["max_new_tokens"] == 32 and b.model.kw["do_sample"] is False
    assert b.processor.generated == (2, 4)                    # only what came after the prompt
