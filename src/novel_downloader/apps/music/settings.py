#!/usr/bin/env python3
"""
novel_downloader.apps.music.settings
-------------------------------------

Load/save the music downloader preferences.

The file lives in :func:`novel_downloader.apps.music.paths.settings_file`;
unknown keys are preserved so older/newer clients do not clobber each other.

It is ordinary application state, not a trusted configuration input: the
desktop panel, the embedded engine and the REST music endpoints all read it,
so a corrupted (or absurdly large) file must degrade to the defaults instead
of being loaded whole.  Writes are serialized and atomic (temp file +
``os.replace``), so a crash or a concurrent save cannot leave a truncated
document behind.
"""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
import threading
from pathlib import Path
from typing import Any

from .paths import default_download_dir, settings_file

DEFAULT_WORKERS = 3

#: A settings document is a handful of scalar values.  Anything larger is
#: corruption (or a file this version does not understand), and reading it
#: would allocate an unbounded amount of memory.
MAX_SETTINGS_BYTES = 256 * 1024

#: Serializes the read-merge-write sequence inside one process.  Cross-process
#: writers still last-one-wins, but the atomic replace means neither can
#: observe a half-written document.
_WRITE_LOCK = threading.RLock()

_DEFAULTS: dict[str, Any] = {
    "out_dir": str(default_download_dir()),
    "level": "exhigh",
    "embed_tags": True,
    "embed_cover": True,
    "save_lyric": True,
    # Write the same lyrics into the audio tag as well (CLI ``--embed-lyric``).
    # Independent of ``save_lyric`` and off by default.
    "embed_lyric": False,
    "split_folder": True,
    "skip_existing": True,
    "workers": DEFAULT_WORKERS,
}


def _as_bool(value: Any, default: bool = False) -> bool:
    """Return *value* when it is a real JSON boolean, else *default*.

    Settings are ordinary application state and may have been hand-edited or
    written by a different client.  ``bool("false")`` is ``True``, so a
    non-boolean junk value must not silently switch a feature on.
    """
    return value if isinstance(value, bool) else default


def _read_stored(path: Path) -> dict[str, Any]:
    """Read the stored document, treating every defect as "no settings"."""
    try:
        with path.open("rb") as handle:
            raw = handle.read(MAX_SETTINGS_BYTES + 1)
    except OSError:
        return {}
    if len(raw) > MAX_SETTINGS_BYTES:
        return {}
    try:
        loaded = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return {}
    return loaded if isinstance(loaded, dict) else {}


#: Values accepted for ``level`` (NetEase quality names, the common subset).
AUDIO_LEVELS: tuple[str, ...] = (
    "hires",
    "lossless",
    "exhigh",
    "higher",
    "standard",
)


#: Boolean switches stored in the settings file.  Every one is normalized to a
#: real JSON boolean: a hand-edited ``"false"`` or ``1`` must not truthy-coerce
#: a feature on (``bool("false") is True``) or make a switch crash callers.
_BOOL_KEYS: tuple[str, ...] = (
    "embed_tags",
    "embed_cover",
    "save_lyric",
    "embed_lyric",
    "split_folder",
    "skip_existing",
)

#: Upper bound for ``workers``: each worker downloads one track concurrently;
#: a huge hand-edited value would open that many connections/sockets.
MAX_WORKERS = 16


def _normalize(data: dict[str, Any]) -> dict[str, Any]:
    """Coerce the known keys to their documented types; junk keeps defaults."""
    for key in _BOOL_KEYS:
        default = bool(_DEFAULTS[key])
        data[key] = _as_bool(data.get(key), default)
    level = str(data.get("level") or "").strip().lower()
    data["level"] = level if level in AUDIO_LEVELS else _DEFAULTS["level"]
    out_dir = data.get("out_dir")
    if not isinstance(out_dir, str) or not out_dir.strip():
        data["out_dir"] = _DEFAULTS["out_dir"]
    workers = data.get("workers")
    if isinstance(workers, bool):
        workers = None
    elif isinstance(workers, str):
        try:
            workers = int(workers.strip())
        except ValueError:
            workers = None
    elif isinstance(workers, float):
        workers = int(workers) if workers.is_integer() else None
    elif not isinstance(workers, int):
        workers = None
    data["workers"] = (
        max(1, min(workers, MAX_WORKERS)) if workers is not None else DEFAULT_WORKERS
    )
    return data


def load_settings() -> dict[str, Any]:
    """Return stored settings merged over the defaults.

    Every known key is normalized: booleans must be real booleans, ``level``
    must be one of :data:`AUDIO_LEVELS`, ``out_dir`` must be a non-blank string
    and ``workers`` must be an integer in ``1..MAX_WORKERS``.  A corrupted or
    hand-edited value degrades to its default instead of being forwarded to
    providers (a junk level would silently downgrade every track, a blank
    ``out_dir`` would write into the process working directory).
    """
    data: dict[str, Any] = dict(_DEFAULTS)
    path: Path = settings_file()
    if path.is_file():
        data.update(_read_stored(path))
    return _normalize(data)


def save_settings(values: dict[str, Any]) -> None:
    """Persist settings, keeping unknown keys from the previous file.

    The read-merge-write happens under a process-wide lock, and the payload is
    written to a sibling temporary file that is fsynced and then moved into
    place.  A failed or interrupted save therefore leaves the previous file
    intact instead of truncating it.  Known keys are normalized before writing
    so one client cannot persist a value every other reader has to defend
    against.
    """
    with _WRITE_LOCK:
        current = load_settings()
        current.update(values)
        current = _normalize(current)
        path = settings_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(current, ensure_ascii=False, indent=2) + "\n"
        fd, tmp_name = tempfile.mkstemp(
            prefix=f".{path.name}.",
            suffix=".tmp",
            dir=path.parent,
        )
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_path, path)
        except BaseException:
            with contextlib.suppress(OSError):
                tmp_path.unlink(missing_ok=True)
            raise
