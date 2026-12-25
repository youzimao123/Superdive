import base64
import io
import json
import os
import sys
import types
import unittest
import wave
from unittest.mock import patch

import httpx

from superdive.voice import (
    ASR_MODEL,
    ContinuousListener,
    MicrophoneRecorder,
    UtteranceSegmenter,
    VoiceError,
    _asr_url,
    _pcm_to_wav,
    env_flag,
    transcribe_wav,
)


class AsrTests(unittest.TestCase):
    def test_env_flag_defaults_and_parses_true_values(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertFalse(env_flag("SUPERDIVE_VOICE_INPUT"))
        for value in ("1", "true", "YES", " on "):
            with patch.dict(os.environ, {"SUPERDIVE_VOICE_INPUT": value}, clear=True):
                self.assertTrue(env_flag("SUPERDIVE_VOICE_INPUT"))
        for value in ("0", "false", "off", ""):
            with patch.dict(os.environ, {"SUPERDIVE_VOICE_INPUT": value}, clear=True):
                self.assertFalse(env_flag("SUPERDIVE_VOICE_INPUT"))

    def test_asr_endpoint_uses_workspace_when_present(self):
        self.assertEqual(
            _asr_url("ws-abc", "cn-beijing"),
            "https://ws-abc.cn-beijing.maas.aliyuncs.com/compatible-mode/v1/chat/completions",
        )
        self.assertEqual(
            _asr_url("", "cn-beijing"),
            "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions",
        )
        self.assertIn("ap-southeast-1.maas.aliyuncs.com", _asr_url("ws-abc", "ap-southeast-1"))

    def test_transcribe_wav_posts_data_uri_and_returns_text(self):
        captured = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["url"] = str(request.url)
            captured["headers"] = dict(request.headers)
            captured["body"] = json.loads(request.content.decode("utf-8"))
            return httpx.Response(200, json={
                "choices": [{"message": {"role": "assistant", "content": "打开WPS，新建一个Word。 "}}],
            })

        wav = _pcm_to_wav(b"\x00\x00" * 3200, 16000)
        client = httpx.Client(transport=httpx.MockTransport(handler))
        try:
            text = transcribe_wav(
                wav, api_key="sk-test", workspace="ws-abc", region="cn-beijing", client=client,
            )
        finally:
            client.close()
        self.assertEqual(text, "打开WPS，新建一个Word。")
        self.assertIn("ws-abc.cn-beijing.maas.aliyuncs.com", captured["url"])
        self.assertEqual(captured["headers"]["authorization"], "Bearer sk-test")
        self.assertEqual(captured["body"]["model"], ASR_MODEL)
        self.assertEqual(captured["body"]["stream"], False)
        audio = captured["body"]["messages"][0]["content"][0]["input_audio"]["data"]
        self.assertTrue(audio.startswith("data:audio/wav;base64,"))
        decoded = base64.b64decode(audio.split(",", 1)[1])
        self.assertEqual(decoded[:4], b"RIFF")
        self.assertTrue(decoded[8:12] == b"WAVE")

    def test_transcribe_wav_surfaces_http_error_and_empty_text(self):
        def error_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(401, json={"error": {"message": "invalid api key"}})

        client = httpx.Client(transport=httpx.MockTransport(error_handler))
        try:
            with self.assertRaises(VoiceError) as ctx:
                transcribe_wav(b"RIFFfake", api_key="sk-bad", client=client)
            self.assertIn("HTTP 401", str(ctx.exception))
            self.assertIn("invalid api key", str(ctx.exception))
        finally:
            client.close()

        def empty_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"choices": [{"message": {"content": "   "}}]})

        client = httpx.Client(transport=httpx.MockTransport(empty_handler))
        try:
            with self.assertRaises(VoiceError) as ctx:
                transcribe_wav(b"RIFFfake", api_key="sk-ok", client=client)
            self.assertIn("没有识别到", str(ctx.exception))
        finally:
            client.close()

    def test_transcribe_requires_api_key(self):
        with self.assertRaises(VoiceError):
            transcribe_wav(b"RIFFfake", api_key="")


class RecorderTests(unittest.TestCase):
    class FakeStream:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
            self.callback = kwargs["callback"]
            self.started = False
            self.stopped = False
            self.closed = False

        def start(self):
            self.started = True

        def stop(self):
            self.stopped = True

        def close(self):
            self.closed = True

    def test_records_frames_and_returns_valid_wav(self):
        streams = []

        def make_stream(**kwargs):
            stream = self.FakeStream(**kwargs)
            streams.append(stream)
            return stream

        fake_sd = types.SimpleNamespace(InputStream=make_stream)
        with patch.dict(sys.modules, {"sounddevice": fake_sd}):
            recorder = MicrophoneRecorder(samplerate=16000, max_seconds=2.0)
            recorder.start()
            stream = streams[0]
            self.assertTrue(stream.started)
            self.assertEqual(stream.kwargs["samplerate"], 16000)
            self.assertEqual(stream.kwargs["channels"], 1)
            stream.callback(b"\x01\x00" * 3200, 3200, None, None)
            wav = recorder.stop()
        self.assertTrue(stream.stopped)
        self.assertTrue(stream.closed)
        with wave.open(io.BytesIO(wav), "rb") as handle:
            self.assertEqual(handle.getnchannels(), 1)
            self.assertEqual(handle.getframerate(), 16000)
            self.assertEqual(handle.getsampwidth(), 2)
            self.assertEqual(handle.getnframes(), 3200)

    def test_too_short_recording_and_cancel(self):
        streams = []

        def make_stream(**kwargs):
            stream = self.FakeStream(**kwargs)
            streams.append(stream)
            return stream

        fake_sd = types.SimpleNamespace(InputStream=make_stream)
        with patch.dict(sys.modules, {"sounddevice": fake_sd}):
            recorder = MicrophoneRecorder()
            recorder.start()
            with self.assertRaises(VoiceError):
                recorder.stop()
            recorder.start()
            streams[-1].callback(b"\x00\x00" * 3200, 3200, None, None)
            recorder.cancel()
            self.assertFalse(recorder.recording)
            self.assertTrue(streams[-1].closed)


def _frame(value: int = 0) -> bytes:
    from array import array

    return array("h", [value] * 320).tobytes()


class UtteranceSegmenterTests(unittest.TestCase):
    def test_speech_and_pause_produces_one_utterance_with_preroll(self):
        segmenter = UtteranceSegmenter()
        silence, speech = _frame(0), _frame(1200)
        out = []
        for _ in range(20):
            out += segmenter.push(silence)
        for _ in range(40):
            out += segmenter.push(speech)
        self.assertEqual(out, [])
        for _ in range(39):
            out += segmenter.push(silence)
        self.assertEqual(out, [])
        out += segmenter.push(silence)
        self.assertEqual(len(out), 1)
        frames = len(out[0]) // UtteranceSegmenter.FRAME_BYTES
        self.assertGreaterEqual(frames, 48)
        self.assertLessEqual(frames, 100)
        for _ in range(12):
            out += segmenter.push(silence)
        self.assertEqual(len(out), 1)

    def test_short_click_is_ignored_and_flush_returns_active_speech(self):
        segmenter = UtteranceSegmenter()
        self.assertEqual(segmenter.push(_frame(1500)), [])
        for _ in range(45):
            self.assertEqual(segmenter.push(_frame(0)), [])
        for _ in range(20):
            self.assertEqual(segmenter.push(_frame(1200)), [])
        flushed = segmenter.flush()
        self.assertEqual(len(flushed), 1)
        self.assertGreater(len(flushed[0]), UtteranceSegmenter.FRAME_BYTES * 20)


class ContinuousListenerTests(unittest.TestCase):
    class FakeStream:
        def __init__(self, **kwargs):
            self.callback = kwargs["callback"]
            self.kwargs = kwargs
            self.started = self.stopped = self.closed = False

        def start(self):
            self.started = True

        def stop(self):
            self.stopped = True

        def close(self):
            self.closed = True

    def test_callback_segments_wav_clips_and_cancel_clears_them(self):
        streams = []

        def make_stream(**kwargs):
            stream = self.FakeStream(**kwargs)
            streams.append(stream)
            return stream

        fake_sd = types.SimpleNamespace(InputStream=make_stream)
        with patch.dict(sys.modules, {"sounddevice": fake_sd}):
            listener = ContinuousListener()
            listener.start()
            stream = streams[0]
            self.assertTrue(stream.started)
            pcm = (_frame(0) * 20) + (_frame(1200) * 40) + (_frame(0) * 40)
            stream.callback(pcm, len(pcm) // 2, None, None)
            clips = listener.poll()
            self.assertEqual(len(clips), 1)
            with wave.open(io.BytesIO(clips[0]), "rb") as handle:
                self.assertEqual(handle.getnchannels(), 1)
                self.assertEqual(handle.getframerate(), 16000)
                self.assertGreaterEqual(handle.getnframes(), 48 * 320)
            self.assertEqual(listener.poll(), [])
            listener.cancel()
            self.assertTrue(stream.stopped)
            self.assertTrue(stream.closed)


if __name__ == "__main__":
    unittest.main()
