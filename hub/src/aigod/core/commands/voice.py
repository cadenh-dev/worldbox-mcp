"""`aigod voice`: push-to-talk microphone client for the human god."""

from __future__ import annotations

import argparse
import asyncio
import os

from aigod.audience.voice.capture import Recorder, list_devices
from aigod.audience.voice.command import resolve_voice_llm
from aigod.audience.voice.hub_client import HumanApi
from aigod.audience.voice.transcribe import WhisperTranscriber
from aigod.audience.voice.ui import run_voice_ui
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core.commands._support import add_config_argument, fail, load_config_and_dir
from aigod.overlay.tokens import DASHBOARD_TOKEN_ENV


def _list_devices_command() -> int:
    try:
        devices = list_devices()
    except HubError as exc:
        return fail(exc)
    if not devices:
        print("No audio input devices found.")
        return 0
    for idx, device in enumerate(devices):
        if device.id == device.name:
            print(f"{idx}: {device.name}")
        else:
            print(f"{idx}: {device.name} ({device.id})")
    return 0


def _run_voice(args: argparse.Namespace) -> int:
    if args.list_devices:
        return _list_devices_command()

    token = os.environ.get(DASHBOARD_TOKEN_ENV, "").strip()
    if not token:
        return fail(
            HubError(
                HubErrorCode.UNAUTHORIZED,
                f"{DASHBOARD_TOKEN_ENV} is not set",
            )
        )

    try:
        config_dir, hub_config = load_config_and_dir(args)
        recorder = Recorder(device=args.device)
        recorder.ensure_ready()

        transcriber = WhisperTranscriber(
            model_size=args.whisper_model,
            device=args.whisper_device,
            language=args.language,
        )
        transcriber.load()

        llm, voice_model, refusal = resolve_voice_llm(
            args.voice_model,
            config_dir,
            hub_config,
        )
        base_url = f"http://{hub_config.hub.host}:{hub_config.hub.port}"
        api = HumanApi(base_url, token)

        asyncio.run(
            run_voice_ui(
                api=api,
                recorder=recorder,
                transcriber=transcriber,
                mode=args.mode,
                llm=llm,
                voice_model=voice_model,
                command_refusal=refusal,
            )
        )
    except HubError as exc:
        return fail(exc)
    except KeyboardInterrupt:
        return 0
    return 0


def register(subparsers: argparse._SubParsersAction) -> None:
    """Register the `voice` subcommand."""
    parser = subparsers.add_parser(
        "voice",
        help="push-to-talk microphone client for speaking or running human tools",
    )
    parser.add_argument(
        "--device",
        default=None,
        help="input audio device index or name/id (see --list-devices)",
    )
    parser.add_argument(
        "--list-devices",
        action="store_true",
        help="list audio input devices and exit",
    )
    parser.add_argument(
        "--mode",
        choices=("say", "command"),
        default="say",
        help="voice mode: say (speak) or command (LLM-planned tool call)",
    )
    parser.add_argument(
        "--whisper-model",
        default="base",
        help="faster-whisper model size or path (default: base)",
    )
    parser.add_argument(
        "--whisper-device",
        choices=("auto", "cpu", "cuda"),
        default="cpu",
        help="compute device for faster-whisper (default: cpu)",
    )
    parser.add_argument(
        "--voice-model",
        default=None,
        help="model id from models.toml for command mode",
    )
    parser.add_argument(
        "--language",
        default="en",
        help="spoken language code (default: en)",
    )
    add_config_argument(parser)
    parser.set_defaults(handler=_run_voice)
