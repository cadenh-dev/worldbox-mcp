"""`aigod record start|stop|status|recover` against FakeObs."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fakes.fake_obs import FakeObs

from aigod.core import cli
from aigod.core.episode import Episode
from aigod.studio.obs import ObsConnectionError
from aigod.studio.obs import controller as controller_module


def config_text(root: Path) -> str:
    """A `hub.toml` whose episode and data folders live under `root`."""
    episodes = (root / "episodes").as_posix()
    data = (root / "data").as_posix()
    return f"""\
[hub]
host = "127.0.0.1"
port = 8730
episodes_dir = "{episodes}"
data_dir = "{data}"

[bridge]
url = "http://127.0.0.1:8723"
token_env = "AIGOD_P02_TOKEN"

[game]
dir = "auto"
stats_db = "auto"

[events]
poll_interval_s = 1.0

[snapshots]
every_years = 25
keep = 12
pre_destructive = true

[obs]
enabled = true
url = "ws://127.0.0.1:4455"
password_env = "AIGOD_P02_OBS_PASSWORD"

[obs.scenes]
main = "Main"
map = "Map"
credits = "Credits"

[tts]
engine = "kokoro"
device = "auto"
live_playback = false

[images]
backend = "local_file"
"""


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A repo folder with only `config/hub.toml`."""
    root = tmp_path / "repo"
    (root / "config").mkdir(parents=True)
    (root / "config" / "hub.toml").write_text(config_text(root), encoding="utf-8")
    return root


@pytest.fixture
def episode(repo: Path) -> Episode:
    """The episode every command works on."""
    return Episode.create(repo / "episodes", "recording")


@pytest.fixture
def obs(repo: Path, monkeypatch: pytest.MonkeyPatch) -> FakeObs:
    """A fake OBS the CLI's real controller wiring connects to.

    `make_controller` builds its transport through this name, so replacing it
    keeps the CLI path (`build_controller`, the clock, the cue log, the
    `[obs.scenes]` presets) exactly as it ships.
    """
    fake = FakeObs(recorded_file=repo / "take-0001.mkv")
    monkeypatch.setattr(controller_module, "ObsWebsocketClient", lambda url, password_env: fake)
    return fake


def run_command(repo: Path, *arguments: str) -> int:
    """Run one `aigod record ...` command against the test config."""
    return cli.main(["record", *arguments, "--config-dir", str(repo / "config")])


def test_record_start_starts_the_recording(
    repo: Path, episode: Episode, obs: FakeObs, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run_command(repo, "start") == 0

    assert "recording started" in capsys.readouterr().out
    assert "StartRecord" in obs.request_names
    saved = Episode.open(episode.path).record.recording
    assert saved.started_wall is not None


def test_record_status_prints_the_episode_and_obs_state(
    repo: Path, episode: Episode, obs: FakeObs, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run_command(repo, "start") == 0
    capsys.readouterr()

    assert run_command(repo, "status") == 0

    report = json.loads(capsys.readouterr().out)
    assert report["episode_id"] == episode.record.episode_id
    assert report["recording"]["started_wall"] is not None
    assert report["obs"]["recording"] is True
    assert report["obs"]["chapters"] is True
    assert report["obs"]["scene"] == "Main"


def test_record_stop_stores_the_file_and_finishes_the_cue_log(
    repo: Path, episode: Episode, obs: FakeObs, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run_command(repo, "start") == 0
    capsys.readouterr()

    assert run_command(repo, "stop") == 0

    printed = capsys.readouterr().out.strip()
    expected = str(repo / "take-0001.mkv")
    assert printed == expected
    assert "StopRecord" in obs.request_names
    saved = Episode.open(episode.path).record.recording
    assert saved.file == expected
    assert (episode.path / "cues.closed.jsonl").is_file()


def test_record_stop_reports_a_save_failure(
    repo: Path,
    episode: Episode,
    obs: FakeObs,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail_save(self: Episode) -> None:
        raise OSError("disk unavailable")

    assert run_command(repo, "start") == 0
    capsys.readouterr()
    monkeypatch.setattr(Episode, "save", fail_save)

    assert run_command(repo, "stop") == 1

    output = capsys.readouterr()
    assert output.out == ""
    assert "INTERNAL" in output.err
    assert "could not save the recording path in episode.json: disk unavailable" in output.err
    assert obs.record_active is False
    assert Episode.open(episode.path).record.recording.file is None


def test_record_status_without_obs_reports_the_error(
    repo: Path,
    episode: Episode,
    obs: FakeObs,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def refuse() -> None:
        raise ObsConnectionError("connection refused")

    monkeypatch.setattr(obs, "connect", refuse)

    assert run_command(repo, "status") == 1

    report = json.loads(capsys.readouterr().out)
    assert "connection refused" in report["obs"]["error"]
    assert report["recording"]["file"] is None


def test_record_recover_marks_an_unfinished_recording_interrupted(
    repo: Path, episode: Episode, obs: FakeObs, capsys: pytest.CaptureFixture[str]
) -> None:
    episode.record.recording.started_wall = datetime.now(UTC) - timedelta(minutes=2)
    episode.save()

    assert run_command(repo, "recover") == 0

    report = json.loads(capsys.readouterr().out)
    assert report["action"] == "interrupted"
    assert Episode.open(episode.path).record.state["recording_interrupted"] is True


def test_record_start_needs_an_episode(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run_command(repo, "start") == 1

    assert "NOT_FOUND" in capsys.readouterr().err


def test_record_alone_prints_its_help(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["record"]) == 0

    assert "start" in capsys.readouterr().out
