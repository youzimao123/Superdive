"""Optional voice input/output for Superdive.

Voice is opt-in and off by default.  Input uses the local default microphone,
records 16 kHz mono PCM while the user is holding the button state, then asks
Qwen3-ASR-Flash (Aliyun Bailian) to transcribe it.  Output uses the built-in
Windows SAPI voice so it needs no extra service or package at runtime.
"""

from __future__ import annotations

import base64
import io
import math
import os
import queue
import subprocess
import sys
import threading
import time
import wave
from array import array
from collections import deque
from typing import Any

import httpx


ASR_MODEL = "qwen3-asr-flash"
MAX_RECORD_SECONDS = 20.0
_MIN_PCM_BYTES = 3200  # 0.1s of 16 kHz mono 16-bit PCM


class VoiceError(RuntimeError):
    """Voice capture or speech recognition failed; the message is user-readable."""


def env_flag(name: str, default: bool = False) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


def _asr_url(workspace: str, region: str) -> str:
    space = (workspace or "").strip()
    region = (region or "").strip() or "cn-beijing"
    if space:
        host = "%s.%s.maas.aliyuncs.com" % (space, region)
    elif region == "cn-beijing":
        host = "dashscope.aliyuncs.com"
    else:
        host = "dashscope-intl.aliyuncs.com"
    return "https://%s/compatible-mode/v1/chat/completions" % host


def _response_content(message: Any) -> str:
    if not isinstance(message, dict):
        return ""
    content = message.get("content")
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, dict) and isinstance(part.get("text"), str):
                parts.append(part["text"])
            elif isinstance(part, str):
                parts.append(part)
        return "".join(parts).strip()
    return ""


def transcribe_wav(
    wav_bytes: bytes,
    *,
    api_key: str,
    workspace: str = "",
    region: str = "cn-beijing",
    model: str | None = None,
    timeout: float = 60.0,
    client: httpx.Client | None = None,
) -> str:
    """Transcribe one recorded WAV clip with Qwen3-ASR-Flash."""

    if not api_key:
        raise VoiceError("语音输入需要百炼 API Key，请先在模型设置里配置千问实时模型")
    if not wav_bytes:
        raise VoiceError("没有录到声音，请再说一次")
    model_name = (model or os.environ.get("SUPERDIVE_ASR_MODEL", "") or ASR_MODEL).strip()
    encoded = base64.b64encode(wav_bytes).decode("ascii")
    body = {
        "model": model_name,
        "messages": [{
            "role": "user",
            "content": [{
                "type": "input_audio",
                "input_audio": {"data": "data:audio/wav;base64," + encoded},
            }],
        }],
        "stream": False,
        "asr_options": {"enable_itn": False},
    }
    url = _asr_url(workspace, region)
    headers = {"Authorization": "Bearer " + api_key, "Content-Type": "application/json"}
    own_client = client is None
    if client is None:
        client = httpx.Client(timeout=timeout)
    try:
        try:
            response = client.post(url, headers=headers, json=body, timeout=timeout)
        except Exception as exc:
            raise VoiceError("语音识别网络错误：%s" % exc) from exc
        if response.status_code != 200:
            detail = ""
            try:
                data = response.json()
                err = data.get("error") if isinstance(data, dict) else None
                if isinstance(err, dict):
                    detail = str(err.get("message") or err.get("code") or "")
                elif err:
                    detail = str(err)
                if not detail and isinstance(data, dict):
                    detail = str(data.get("message") or "")[:300]
            except Exception:
                detail = response.text[:300]
            raise VoiceError("语音识别失败（HTTP %d）：%s" % (response.status_code, detail or "服务未返回原因"))
        try:
            data = response.json()
        except Exception as exc:
            raise VoiceError("语音识别返回的不是 JSON") from exc
        choices = data.get("choices") if isinstance(data, dict) else None
        message = choices[0].get("message") if isinstance(choices, list) and choices else None
        text = _response_content(message)
        if not text:
            raise VoiceError("没有识别到语音内容，请靠近麦克风再说一次")
        return text
    finally:
        if own_client:
            client.close()


def _pcm_to_wav(pcm: bytes, sample_rate: int) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(pcm)
    return buffer.getvalue()


class MicrophoneRecorder:
    """Capture from the default Windows microphone until stop() or the time limit."""

    def __init__(self, samplerate: int = 16000, max_seconds: float = MAX_RECORD_SECONDS) -> None:
        self.samplerate = int(samplerate)
        self.max_seconds = float(max_seconds)
        self._stream: Any = None
        self._frames: list[bytes] = []
        self._lock = threading.Lock()
        self._started_at = 0.0
        self._overflowed = False

    @property
    def recording(self) -> bool:
        return self._stream is not None

    @property
    def duration(self) -> float:
        return max(0.0, time.monotonic() - self._started_at) if self._stream is not None else 0.0

    @property
    def overflowed(self) -> bool:
        return self._overflowed

    def start(self) -> None:
        if self._stream is not None:
            return
        try:
            import sounddevice as sd
        except Exception as exc:
            raise VoiceError("缺少 sounddevice 录音依赖，请重新安装项目依赖") from exc
        self._frames = []
        self._overflowed = False
        self._started_at = time.monotonic()

        def callback(indata: Any, _frames: int, _time_info: Any, _status: Any) -> None:
            with self._lock:
                self._frames.append(bytes(indata))
            if time.monotonic() - self._started_at >= self.max_seconds:
                self._overflowed = True

        stream: Any = None
        try:
            stream = sd.InputStream(samplerate=self.samplerate, channels=1, dtype="int16", callback=callback)
            stream.start()
        except Exception as exc:
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass
            raise VoiceError("无法打开麦克风：%s" % exc) from exc
        self._stream = stream

    def stop(self) -> bytes:
        stream, self._stream = self._stream, None
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception:
                pass
        with self._lock:
            data = b"".join(self._frames)
            self._frames = []
        if len(data) < _MIN_PCM_BYTES:
            raise VoiceError("录音太短了，请点语音按钮后多说一会儿再停止")
        return _pcm_to_wav(data, self.samplerate)

    def cancel(self) -> None:
        stream, self._stream = self._stream, None
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception:
                pass
        with self._lock:
            self._frames = []
        self._overflowed = False


class UtteranceSegmenter:
    """Split 16 kHz PCM into utterances at pauses (about 0.8 s of quiet).

    The energy gate follows a simple pre-roll → trigger → silence pattern.
    Endpoint detection is inspired by dsh-whaley's MIT-licensed batch VAD,
    with thresholds tuned for the default Windows microphone and short commands.
    """

    FRAME_BYTES = 640  # 20 ms of 16 kHz signed 16-bit mono PCM.

    def __init__(
        self,
        *,
        pre_roll_frames: int = 18,
        trigger_frames: int = 3,
        silence_frames: int = 40,
        min_speech_frames: int = 8,
        max_frames: int = 1400,
        min_threshold: float = 320.0,
    ) -> None:
        self.pre_roll_frames = int(pre_roll_frames)
        self.trigger_frames = int(trigger_frames)
        self.silence_frames = int(silence_frames)
        self.min_speech_frames = int(min_speech_frames)
        self.max_frames = int(max_frames)
        self.min_threshold = float(min_threshold)
        self._ring: deque[bytes] = deque(maxlen=self.pre_roll_frames)
        self._carry = b""
        self._capture: list[bytes] | None = None
        self._speech_frames = 0
        self._silence_frames = 0
        self._loud_frames = 0
        self._capture_gate = 0.0
        self._noise_floor = 55.0

    def _gate(self) -> float:
        return max(self.min_threshold, min(1500.0, self._noise_floor * 3.0))

    @staticmethod
    def _rms(frame: bytes) -> float:
        samples = array("h")
        samples.frombytes(frame)
        if sys.byteorder != "little":
            samples.byteswap()
        if not samples:
            return 0.0
        return math.sqrt(sum(sample * sample for sample in samples) / len(samples))

    def _finish(self, out: list[bytes]) -> None:
        capture, self._capture = self._capture, None
        if capture is not None and self._speech_frames >= self.min_speech_frames:
            out.append(b"".join(capture))

    def _process(self, frame: bytes, out: list[bytes]) -> None:
        energy = self._rms(frame)
        if self._capture is None:
            gate = self._gate()
            self._ring.append(frame)
            if energy >= gate:
                self._noise_floor = self._noise_floor * 0.995 + min(energy, 500.0) * 0.005
                self._loud_frames += 1
                if self._loud_frames >= self.trigger_frames:
                    self._capture = list(self._ring)
                    self._speech_frames = self._loud_frames
                    self._silence_frames = 0
                    self._capture_gate = gate * 0.65
                    self._ring.clear()
                    self._loud_frames = 0
                    if len(self._capture) >= self.max_frames:
                        self._finish(out)
            else:
                self._noise_floor = self._noise_floor * 0.985 + energy * 0.015
                self._loud_frames = 0
            return
        self._capture.append(frame)
        if energy >= self._capture_gate:
            self._silence_frames = 0
            self._speech_frames += 1
        else:
            self._silence_frames += 1
        if len(self._capture) >= self.max_frames or self._silence_frames >= self.silence_frames:
            self._finish(out)

    def push(self, chunk: bytes) -> list[bytes]:
        """Feed PCM bytes (any length); return zero or more complete utterances."""

        out: list[bytes] = []
        if not chunk:
            return out
        data = self._carry + chunk
        offset = 0
        while len(data) - offset >= self.FRAME_BYTES:
            frame = data[offset:offset + self.FRAME_BYTES]
            self._process(frame, out)
            offset += self.FRAME_BYTES
        self._carry = data[offset:]
        return out

    def flush(self) -> list[bytes]:
        """Finish an utterance currently being captured (used when stopping)."""

        out: list[bytes] = []
        self._finish(out)
        self._ring.clear()
        self._loud_frames = 0
        self._carry = b""
        return out


class ContinuousListener:
    """Keep the microphone open and put complete WAV utterances on a queue.

    The audio callback only segments PCM; transcription is done by the GUI
    worker thread, so a slow ASR request never blocks the microphone callback.
    """

    def __init__(self, samplerate: int = 16000, max_seconds: float = 28.0) -> None:
        if int(samplerate) != 16000:
            raise ValueError("continuous listening uses 16 kHz PCM")
        self.samplerate = 16000
        self._detector = UtteranceSegmenter(max_frames=max(1, int(max_seconds * 50)))
        self._utterances: queue.Queue[bytes] = queue.Queue()
        self._stream: Any = None

    def start(self) -> None:
        if self._stream is not None:
            return
        try:
            import sounddevice as sd
        except Exception as exc:
            raise VoiceError("缺少 sounddevice 录音依赖，请重新安装项目依赖") from exc

        def callback(indata: Any, _frames: int, _time_info: Any, _status: Any) -> None:
            try:
                for pcm in self._detector.push(bytes(indata)):
                    self._utterances.put(_pcm_to_wav(pcm, self.samplerate))
            except Exception:
                pass

        stream: Any = None
        try:
            stream = sd.InputStream(samplerate=self.samplerate, channels=1, dtype="int16", callback=callback)
            stream.start()
        except Exception as exc:
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass
            raise VoiceError("无法打开麦克风：%s" % exc) from exc
        self._stream = stream

    def poll(self) -> list[bytes]:
        """Return WAV clips completed since the last call."""

        out: list[bytes] = []
        while True:
            try:
                out.append(self._utterances.get_nowait())
            except queue.Empty:
                return out

    def cancel(self) -> None:
        stream, self._stream = self._stream, None
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception:
                pass
        while True:
            try:
                self._utterances.get_nowait()
            except queue.Empty:
                break


class WindowsSpeaker:
    """Speak text with the built-in Windows SAPI voice in a background process."""

    _SCRIPT = (
        "$ErrorActionPreference='Stop'; "
        "Add-Type -AssemblyName System.Speech; "
        "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer; "
        "try { "
        "$zh=$s.GetInstalledVoices() | Where-Object { $_.VoiceInfo.Culture.Name -like 'zh-*' -and $_.Enabled } | Select-Object -First 1; "
        "if ($zh) { $s.SelectVoice($zh.VoiceInfo.Name) }; "
        "$s.Rate=1; $s.Volume=100; "
        "$s.Speak($env:SUPERDIVE_TTS_TEXT) "
        "} finally { $s.Dispose() }"
    )

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[Any] | None = None
        self._speaking = False
        self._finished_at = time.monotonic()

    @property
    def speaking(self) -> bool:
        with self._lock:
            return self._speaking

    @property
    def quiet_seconds(self) -> float:
        with self._lock:
            if self._speaking:
                return 0.0
            return max(0.0, time.monotonic() - self._finished_at)

    def speak(self, text: str) -> None:
        text = (text or "").strip()
        if not text:
            return
        self.stop()
        with self._lock:
            self._speaking = True
        thread = threading.Thread(target=self._run, args=(text,), daemon=True, name="superdive-tts")
        thread.start()

    def _run(self, text: str) -> None:
        env = os.environ.copy()
        env["SUPERDIVE_TTS_TEXT"] = text
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc: subprocess.Popen[Any] | None = None
        try:
            try:
                proc = subprocess.Popen(
                    ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", self._SCRIPT],
                    env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    creationflags=creationflags,
                )
            except Exception:
                return
            with self._lock:
                self._proc = proc
            try:
                proc.wait(timeout=max(15.0, min(90.0, len(text) * 0.5 + 15.0)))
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        finally:
            with self._lock:
                if proc is not None and self._proc is proc:
                    self._proc = None
                self._speaking = False
                self._finished_at = time.monotonic()

    def stop(self) -> None:
        with self._lock:
            proc = self._proc
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass
        with self._lock:
            self._speaking = False
            self._finished_at = time.monotonic()
