"""Optional voice input/output for Superdive.

Voice is opt-in and off by default.  Input uses the local default microphone,
records 16 kHz mono PCM while the user is holding the button state, then asks
Qwen3-ASR-Flash (Aliyun Bailian) to transcribe it.  Output uses the built-in
Windows SAPI voice so it needs no extra service or package at runtime.
"""

from __future__ import annotations

import base64
import io
import os
import subprocess
import threading
import time
import wave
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

    def speak(self, text: str) -> None:
        text = (text or "").strip()
        if not text:
            return
        self.stop()
        thread = threading.Thread(target=self._run, args=(text,), daemon=True, name="superdive-tts")
        thread.start()

    def _run(self, text: str) -> None:
        env = os.environ.copy()
        env["SUPERDIVE_TTS_TEXT"] = text
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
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
                if self._proc is proc:
                    self._proc = None

    def stop(self) -> None:
        with self._lock:
            proc = self._proc
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass
