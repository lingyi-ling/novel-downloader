#!/usr/bin/env python3
"""Static contract for the Android "paste a book URL to download" flow.

The behavioural rules (URL validation/normalization, the request body, the
MockWebServer round trip) live in ``UrlDownloadInputTest.kt``. What a JVM test
cannot see is the Compose glue around them: the tasks-page entry point, the
clipboard paste button, the localized error/status strings and the wire field
in ``AddTaskRequest``. Those are the places where a refactor can quietly drop
a guard while the unit tests keep passing, so they are pinned here against the
Kotlin sources and both string resource files.

Pure static scan: no Gradle, no Android SDK, no network.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JAVA_DIR = (
    ROOT / "android" / "app" / "src" / "main" / "java" / "com" / "lingyi" / "noveldl"
)
RES_DIR = ROOT / "android" / "app" / "src" / "main" / "res"

MODELS = JAVA_DIR / "data" / "Models.kt"
TASKS_SCREEN = JAVA_DIR / "ui" / "tasks" / "TasksScreen.kt"
URL_INPUT = JAVA_DIR / "ui" / "tasks" / "UrlDownloadInput.kt"
STRINGS_ZH = RES_DIR / "values" / "strings.xml"
STRINGS_EN = RES_DIR / "values-en" / "strings.xml"

REQUIRED_STRINGS = (
    "url_download_add",
    "url_download_dialog_title",
    "url_download_dialog_hint",
    "url_download_hint",
    "url_download_paste",
    "url_download_submitting",
    "url_download_added",
    "url_download_error_empty",
    "url_download_error_scheme",
    "url_download_error_invalid",
    "url_download_error_too_long",
)


def read(path: Path) -> str:
    assert path.is_file(), f"missing {path.relative_to(ROOT).as_posix()}"
    return path.read_text(encoding="utf-8")


def read_strings(path: Path) -> dict[str, str]:
    root = ET.parse(path).getroot()
    values: dict[str, str] = {}
    for element in root.findall("string"):
        name = element.get("name")
        assert name, f"unnamed string in {path.name}"
        values[name] = (element.text or "").strip()
    return values


def test_url_request_field_is_added_to_the_task_body() -> None:
    models = read(MODELS)
    body = re.search(r"data class AddTaskRequest\((?P<body>.*?)\n\)", models, re.S)
    assert body is not None, "AddTaskRequest not found"
    fields = body.group("body")
    assert re.search(r"val\s+url\s*:\s*String\?\s*=\s*null", fields), (
        "AddTaskRequest must carry an optional url field"
    )
    # The existing identity flow must keep working: site/book_id stay optional
    # defaults so a url-only body serializes without them.
    assert re.search(r"val\s+site\s*:\s*String\s*=\s*\"\"", fields)
    assert re.search(r"val\s+book_id\s*:\s*String\s*=\s*\"\"", fields)


def test_url_helpers_stay_android_free_and_bound_the_input() -> None:
    source = read(URL_INPUT)
    assert "import android." not in source, "URL rules must stay JVM-testable"
    assert "import com.chaquo" not in source
    assert "MAX_BOOK_URL_LENGTH" in source
    cap = int(re.search(r"MAX_BOOK_URL_LENGTH\s*:\s*Int\s*=\s*(\d+)", source).group(1))
    # Mirrors book_url_resolver._MAX_URL_LENGTH.
    assert cap == 8192
    for token in (
        "UrlInputError.EMPTY",
        "UrlInputError.UNSUPPORTED_SCHEME",
        "UrlInputError.INVALID",
        "UrlInputError.TOO_LONG",
        "http://",
        "https://",
        "toHttpUrlOrNull()",
    ):
        assert token in source, f"missing validation rule: {token}"


def test_url_only_request_omits_the_identity_fields() -> None:
    source = read(URL_INPUT)
    assert "fun urlDownloadRequest(" in source
    assert "AddTaskRequest(url = url)" in source
    # Never smuggle an identity alongside the URL: the server resolves it.
    assert "AddTaskRequest(site" not in source


def test_tasks_screen_has_the_entry_dialog_and_clipboard_paste() -> None:
    screen = read(TASKS_SCREEN)
    for token in (
        "R.string.url_download_add",
        "AddBookByUrlDialog(",
        "R.string.url_download_dialog_title",
        "R.string.url_download_paste",
        "LocalClipboardManager.current",
        "clipboard.getText()",
        "R.string.url_download_hint",
        "R.string.action_download",
        "validateBookUrl(",
        "urlDownloadRequest(",
    ):
        assert token in screen, f"TasksScreen is missing {token}"
    # The submission must go through the shared POST /api/v1/tasks call.
    assert "Api.service().addTask(" in screen
    # Local validation must run before submitting; the dialog disables the
    # button only for blank text, so invalid non-empty URLs rely on this.
    submit = screen[screen.index("fun AddBookByUrlDialog(") :]
    assert "validationMessage(url)" in submit
    assert "if (message == null) onSubmit(url)" in submit


def test_every_user_visible_string_exists_in_both_locales() -> None:
    zh = read_strings(STRINGS_ZH)
    en = read_strings(STRINGS_EN)
    for name in REQUIRED_STRINGS:
        assert name in zh, f"values/strings.xml is missing {name}"
        assert name in en, f"values-en/strings.xml is missing {name}"
        assert zh[name], f"values/strings.xml has a blank {name}"
        assert en[name], f"values-en/strings.xml has a blank {name}"
    # The overlong message carries the numeric cap in both locales.
    assert "%1$d" in zh["url_download_error_too_long"]
    assert "%1$d" in en["url_download_error_too_long"]
    # No Chinese leaked into the English copy.
    assert not re.search(r"[\u4e00-\u9fff]", " ".join(en[n] for n in REQUIRED_STRINGS))
