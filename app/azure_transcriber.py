from __future__ import annotations

import asyncio
import audioop
import inspect
import json
import logging
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

import websockets
from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.conf import settings

from .vapi_config import resolve_vapi_credentials
from websockets import exceptions as ws_exceptions

try:
    import azure.cognitiveservices.speech as speechsdk
except ImportError:  # pragma: no cover - handled at runtime
    speechsdk = None  # type: ignore


logger = logging.getLogger(__name__)
try:
    _CONNECT_HEADER_PARAM = "extra_headers"
    connect_sig = inspect.signature(websockets.connect)
    if "additional_headers" in connect_sig.parameters:
        _CONNECT_HEADER_PARAM = "additional_headers"
except Exception:  # pragma: no cover - feature detection best effort
    _CONNECT_HEADER_PARAM = "extra_headers"

_channel_layer = None


def _get_channel_layer():
    global _channel_layer
    if _channel_layer is None:
        try:
            _channel_layer = get_channel_layer()
        except Exception:
            logger.exception("Failed to obtain channel layer for transcript broadcasting.")
            _channel_layer = None
    return _channel_layer


def _set_property_if_available(config: "speechsdk.SpeechConfig", property_name: str, value: str) -> bool:
    """
    Sets a Speech SDK property when present in the installed SDK build.
    Returns True when the property exists, otherwise False.
    """
    if speechsdk is None:
        return False
    pid = getattr(speechsdk.PropertyId, property_name, None)
    if pid is None:
        logger.debug("Speech SDK PropertyId.%s unavailable in this SDK version.", property_name)
        return False
    config.set_property(pid, value)
    return True


def start_realtime_transcription(
    listen_url: str,
    *,
    language_code: Optional[str] = None,
    call_id: Optional[str] = None,
    company_name: Optional[str] = None,
) -> None:
    """
    Starts a detached realtime transcription session for the provided monitor websocket.
    """
    if not listen_url:
        logger.warning("Skipped Azure transcription because listen_url is missing.")
        return

    if speechsdk is None:
        logger.error(
            "azure-cognitiveservices-speech is not installed. "
            "Install the dependency or disable Azure transcription."
        )
        return

    azure_key = getattr(settings, "AZURE_SPEECH_KEY", None)
    azure_region = getattr(settings, "AZURE_SPEECH_REGION", None)
    if not azure_key or not azure_region:
        logger.warning("Azure speech credentials are not configured; skipping transcription.")
        return

    resolved_locale = _resolve_locale(language_code)
    max_speakers = getattr(settings, "AZURE_SPEECH_MAX_SPEAKERS", 2)

    headers = {}
    vapi_credentials = resolve_vapi_credentials()
    if vapi_credentials.api_key:
        headers["Authorization"] = f"Bearer {vapi_credentials.api_key}"

    session = _CallTranscriptionSession(
        listen_url=listen_url,
        azure_key=azure_key,
        azure_region=azure_region,
        locale=resolved_locale,
        call_id=call_id,
        company_name=company_name or "",
        max_speakers=max_speakers,
        extra_headers=headers or None,
        max_connect_attempts=getattr(settings, "VAPI_MONITOR_MAX_ATTEMPTS", 5),
    )
    session.start()


def _resolve_locale(language_code: Optional[str]) -> str:
    """
    Converts generic language codes into Azure locales.
    Falls back to project default if no match is found.
    """
    default_locale = getattr(settings, "AZURE_SPEECH_LOCALE", "en-IN")
    if not language_code:
        return default_locale

    cleaned = language_code.strip()
    if not cleaned:
        return default_locale

    if "-" in cleaned:
        return cleaned

    mapping = {
        "en": "en-IN",
        "hi": "hi-IN",
        "bn": "bn-IN",
    }
    return mapping.get(cleaned.lower(), default_locale)


@dataclass
class _CallTranscriptionSession:
    listen_url: str
    azure_key: str
    azure_region: str
    locale: str
    call_id: Optional[str]
    company_name: str
    max_speakers: int = 2
    extra_headers: Optional[dict[str, str]] = None
    max_connect_attempts: int = 5

    def __post_init__(self) -> None:
        self._thread = threading.Thread(target=self._thread_entry, daemon=True)
        self._channels = 1
        self._sample_rate = 16000
        self._sequence = 0

    @property
    def _label(self) -> str:
        if not self.call_id:
            return "call"
        return f"call-{self.call_id[-6:]}"

    @property
    def _group_name(self) -> Optional[str]:
        if not self.call_id:
            return None
        return f"transcript_{self.call_id}"

    def start(self) -> None:
        logger.info("Starting Azure transcription for %s via %s", self._label, self.listen_url)
        self._thread.start()

    def _thread_entry(self) -> None:
        try:
            asyncio.run(self._run_session())
        except Exception:  # pragma: no cover - defensive
            logger.exception("Azure transcription session crashed for %s", self._label)

    async def _run_session(self) -> None:
        speech_config = self._build_speech_config()
        stream_format = speechsdk.audio.AudioStreamFormat(samples_per_second=16000, bits_per_sample=16, channels=1)
        push_stream = speechsdk.audio.PushAudioInputStream(stream_format)
        audio_config = speechsdk.audio.AudioConfig(stream=push_stream)
        transcriber = speechsdk.transcription.ConversationTranscriber(
            speech_config=speech_config,
            audio_config=audio_config,
        )

        loop = asyncio.get_running_loop()
        session_done = asyncio.Event()

        self._wire_handlers(transcriber, session_done)

        await loop.run_in_executor(None, lambda: transcriber.start_transcribing_async().get())

        try:
            await self._forward_audio(push_stream)
        finally:
            push_stream.close()
            await loop.run_in_executor(None, lambda: transcriber.stop_transcribing_async().get())
            try:
                await asyncio.wait_for(session_done.wait(), timeout=5)
            except asyncio.TimeoutError:
                logger.debug("Timed out waiting for Azure session stop for %s", self._label)

    def _build_speech_config(self) -> "speechsdk.SpeechConfig":
        speech_config = speechsdk.SpeechConfig(subscription=self.azure_key, region=self.azure_region)
        speech_config.speech_recognition_language = self.locale
        speech_config.output_format = speechsdk.OutputFormat.Detailed
        _set_property_if_available(speech_config, "SpeechServiceResponse_EnableDiarization", "true")
        _set_property_if_available(
            speech_config,
            "SpeechServiceResponse_RequestedSpeakerCount",
            str(max(1, min(self.max_speakers or 2, 10))),
        )
        _set_property_if_available(speech_config, "SpeechServiceResponse_DiarizeIntermediateResults", "true")
        _set_property_if_available(speech_config, "Speech_SegmentationStrategy", "Semantic")
        return speech_config

    def _wire_handlers(self, transcriber: "speechsdk.transcription.ConversationTranscriber", done_event: asyncio.Event) -> None:
        def _print_result(prefix: str, evt: "speechsdk.SessionEventArgs") -> None:
            if not evt or not evt.result:
                return
            text = evt.result.text or ""
            if not text.strip():
                return
            speaker = getattr(evt.result, "speaker_id", None) or evt.result.properties.get(
                speechsdk.PropertyId.SpeechServiceResponse_SpeakerId, "speaker"
            )
            print(f"[Azure-STT][{self._label}] {prefix} ({speaker}) {text}", flush=True)

        def _handle_transcribing(evt: "speechsdk.SessionEventArgs") -> None:
            _print_result("partial", evt)

        def _handle_transcribed(evt: "speechsdk.SessionEventArgs") -> None:
            _print_result("final", evt)
            self._broadcast_final_result(evt)

        def _handle_canceled(evt: "speechsdk.SessionEventArgs") -> None:
            reason = getattr(evt, "reason", None)
            details = getattr(evt, "error_details", "")
            logger.warning(
                "Azure transcription canceled for %s reason=%s details=%s", self._label, reason, details
            )
            done_event.set()

        def _handle_stopped(_: "speechsdk.SessionEventArgs") -> None:
            done_event.set()

        transcriber.transcribing.connect(_handle_transcribing)
        transcriber.transcribed.connect(_handle_transcribed)
        transcriber.canceled.connect(_handle_canceled)
        transcriber.session_stopped.connect(_handle_stopped)

    def _broadcast_final_result(self, evt: "speechsdk.SessionEventArgs") -> None:
        if not evt or not evt.result:
            return
        text = (evt.result.text or "").strip()
        if not text:
            return
        group = self._group_name
        if not group:
            return
        channel_layer = _get_channel_layer()
        if not channel_layer:
            return

        speaker = getattr(evt.result, "speaker_id", None) or evt.result.properties.get(
            speechsdk.PropertyId.SpeechServiceResponse_SpeakerId, "speaker"
        )
        offset_ms = int(getattr(evt.result, "offset", 0) / 10000)
        duration_ms = int(getattr(evt.result, "duration", 0) / 10000)
        self._sequence += 1
        payload = {
            "event": "transcription.final",
            "sequence": self._sequence,
            "call_id": self.call_id,
            "company": self.company_name,
            "speaker_label": speaker or "speaker",
            "text": text,
            "offset_ms": offset_ms,
            "duration_ms": duration_ms,
            "language": self.locale,
            "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        }
        print(f"[Azure-STT][{self._label}] websocket payload {json.dumps(payload, ensure_ascii=False)}", flush=True)
        try:
            async_to_sync(channel_layer.group_send)(
                group,
                {
                    "type": "transcript.message",
                    "payload": payload,
                },
            )
        except Exception:
            logger.exception("Failed to broadcast transcript update for %s", self._label)

    async def _forward_audio(self, push_stream: "speechsdk.audio.PushAudioInputStream") -> None:
        connect_kwargs = {
            "ping_interval": 20,
            "ping_timeout": 20,
            "max_size": None,
        }
        if self.extra_headers:
            connect_kwargs[_CONNECT_HEADER_PARAM] = self.extra_headers

        attempt = 0
        delay = 1.0
        while True:
            attempt += 1
            try:
                async with websockets.connect(self.listen_url, **connect_kwargs) as ws:
                    logger.info("Connected to monitor stream for %s", self._label)
                    async for message in ws:
                        if isinstance(message, bytes):
                            chunk = self._prepare_chunk(message)
                            if chunk:
                                push_stream.write(chunk)
                        else:
                            self._handle_control_frame(message)
                    logger.info("Monitor stream closed for %s", self._label)
                    return
            except Exception as exc:
                if not self._should_retry_connect(exc, attempt):
                    logger.warning("Audio forwarder ended for %s: %s", self._label, exc)
                    return

                wait_time = min(5.0, delay)
                logger.info(
                    "Monitor connect retry %s/%s for %s in %.1fs (%s)",
                    attempt,
                    self.max_connect_attempts,
                    self._label,
                    wait_time,
                    exc,
                )
                await asyncio.sleep(wait_time)
                delay *= 2

    def _should_retry_connect(self, exc: Exception, attempt: int) -> bool:
        if attempt >= self.max_connect_attempts:
            return False
        retryable = (
            asyncio.TimeoutError,
            ws_exceptions.InvalidStatusCode,
            ws_exceptions.InvalidURI,
            ConnectionError,
            OSError,
        )
        if isinstance(exc, asyncio.TimeoutError):
            return True
        if isinstance(exc, ws_exceptions.InvalidStatusCode):
            if exc.status_code in (401, 403):
                return False
            return True
        return isinstance(exc, retryable)

    def _handle_control_frame(self, payload: str) -> None:
        try:
            data = json.loads(payload)
        except json.JSONDecodeError:
            logger.debug("Non-JSON control frame on %s: %s", self._label, payload)
            return

        frame_type = data.get("type")
        if frame_type == "start":
            self._channels = data.get("channels", self._channels)
            self._sample_rate = data.get("sampleRate", self._sample_rate)
            logger.info(
                "Received monitor start for %s: %s Hz, %s channel(s)", self._label, self._sample_rate, self._channels
            )
        elif frame_type == "stop":
            logger.info("Monitor stream signaled stop for %s", self._label)

    def _prepare_chunk(self, chunk: bytes) -> bytes:
        if not chunk:
            return b""
        if self._channels == 1:
            return chunk
        try:
            return audioop.tomono(chunk, 2, 0.5, 0.5)
        except Exception:
            logger.exception("Failed to down-mix audio chunk for %s", self._label)
            return chunk
