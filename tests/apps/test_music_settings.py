#!/usr/bin/env python3
"""Durability and size rules for the music settings file.

The desktop settings panel, the embedded engine and the REST music endpoints
all read this file (and the desktop writes it), so an oversized document must
not be loaded whole and a save must never truncate the previous file.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest

from novel_downloader.apps.music import settings as music_settings


@pytest.fixture()
def settings_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "music_settings.json"
    monkeypatch.setattr(music_settings, "settings_file", lambda: path)
    return path


def test_an_oversized_settings_file_is_ignored(settings_path: Path) -> None:
    settings_path.write_text(
        json.dumps({"level": "oversized", "padding": "x" * (300 * 1024)}),
        encoding="utf-8",
    )

    loaded = music_settings.load_settings()

    assert loaded["level"] == "exhigh"


def test_save_does_not_truncate_the_file_in_place(
    settings_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A save is a temp-file write followed by ``os.replace``."""
    settings_path.write_text(json.dumps({"level": "lossless"}), encoding="utf-8")

    def explode(*_args: object, **_kwargs: object) -> int:
        raise AssertionError("save_settings must not write the target in place")

    monkeypatch.setattr(Path, "write_text", explode)

    music_settings.save_settings({"level": "exhigh"})

    assert json.loads(settings_path.read_text(encoding="utf-8"))["level"] == "exhigh"


def test_embed_lyric_is_off_by_default(settings_path: Path) -> None:
    assert music_settings.load_settings()["embed_lyric"] is False


def test_embed_lyric_roundtrips_through_save_and_load(settings_path: Path) -> None:
    music_settings.save_settings({"embed_lyric": True})
    assert music_settings.load_settings()["embed_lyric"] is True

    music_settings.save_settings({"embed_lyric": False})
    assert music_settings.load_settings()["embed_lyric"] is False


@pytest.mark.parametrize("value", ["true", "false", 1, 0, None, [], {}])
def test_non_boolean_embed_lyric_falls_back_to_off(
    settings_path: Path, value: object
) -> None:
    """A hand-edited/junk value must never truthy-coerce the feature on."""
    settings_path.write_text(json.dumps({"embed_lyric": value}), encoding="utf-8")

    assert music_settings.load_settings()["embed_lyric"] is False


def test_a_corrupt_document_falls_back_to_embed_lyric_off(
    settings_path: Path,
) -> None:
    settings_path.write_text("{not json", encoding="utf-8")

    loaded = music_settings.load_settings()

    assert loaded["embed_lyric"] is False
    assert loaded["level"] == "exhigh"


def test_save_keeps_an_explicit_embed_lyric_bool(
    settings_path: Path,
) -> None:
    music_settings.save_settings({"embed_lyric": True})

    stored = json.loads(settings_path.read_text(encoding="utf-8"))

    assert stored["embed_lyric"] is True


def test_concurrent_saves_do_not_lose_updates(settings_path: Path) -> None:
    workers = 4
    barrier = threading.Barrier(workers)

    def save(index: int) -> None:
        barrier.wait()
        for _ in range(10):
            music_settings.save_settings({f"key_{index}": index})

    threads = [threading.Thread(target=save, args=(index,)) for index in range(workers)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    stored = json.loads(settings_path.read_text(encoding="utf-8"))
    assert {key: stored[key] for key in stored if key.startswith("key_")} == {
        f"key_{index}": index for index in range(workers)
    }


def test_an_unknown_level_falls_back_to_the_default(settings_path: Path) -> None:
    """A junk level would be forwarded to every provider's resolve call."""
    settings_path.write_text(json.dumps({"level": "ultra-max"}), encoding="utf-8")

    assert music_settings.load_settings()["level"] == "exhigh"


def test_level_is_normalized_to_lowercase(settings_path: Path) -> None:
    settings_path.write_text(json.dumps({"level": " Lossless "}), encoding="utf-8")

    assert music_settings.load_settings()["level"] == "lossless"


@pytest.mark.parametrize("value", ["", "   ", None, 42, []])
def test_a_blank_or_non_string_out_dir_falls_back_to_the_default(
    settings_path: Path, value: object
) -> None:
    """A blank out_dir made downloads land in the current working directory."""
    settings_path.write_text(json.dumps({"out_dir": value}), encoding="utf-8")

    assert (
        music_settings.load_settings()["out_dir"] == music_settings._DEFAULTS["out_dir"]
    )


@pytest.mark.parametrize(
    "key", ["embed_tags", "embed_cover", "save_lyric", "split_folder", "skip_existing"]
)
@pytest.mark.parametrize("value", ["false", "true", 1, 0, None, [], {}])
def test_non_boolean_switches_fall_back_to_their_defaults(
    settings_path: Path, key: str, value: object
) -> None:
    """``bool("false")`` is True: junk must not flip a switch or crash readers."""
    settings_path.write_text(json.dumps({key: value}), encoding="utf-8")

    loaded = music_settings.load_settings()

    assert loaded[key] is music_settings._DEFAULTS[key]


@pytest.mark.parametrize("value", [0, -3, 10_000, "many", None, True, 2.5])
def test_workers_is_normalised_to_a_bounded_integer(
    settings_path: Path, value: object
) -> None:
    settings_path.write_text(json.dumps({"workers": value}), encoding="utf-8")

    workers = music_settings.load_settings()["workers"]

    assert isinstance(workers, int) and not isinstance(workers, bool)
    assert 1 <= workers <= music_settings.MAX_WORKERS


def test_save_normalises_values_before_writing(settings_path: Path) -> None:
    music_settings.save_settings(
        {"embed_tags": "false", "workers": 999, "level": "LOSSY", "out_dir": "  "}
    )

    stored = json.loads(settings_path.read_text(encoding="utf-8"))
    assert stored["embed_tags"] is True
    assert stored["workers"] == music_settings.MAX_WORKERS
    assert stored["level"] == "exhigh"
    assert stored["out_dir"] == music_settings._DEFAULTS["out_dir"]
