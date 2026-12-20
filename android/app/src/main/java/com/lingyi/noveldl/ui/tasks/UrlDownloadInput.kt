package com.lingyi.noveldl.ui.tasks

import androidx.annotation.StringRes
import com.lingyi.noveldl.R
import com.lingyi.noveldl.data.AddTaskRequest
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull

/**
 * Pure rules for the "add a book by pasting its page URL" flow.
 *
 * Kept out of the composable so the validation, normalization and request
 * body construction can be exercised by plain JVM tests. The length cap
 * mirrors `novel_downloader.infra.book_url_resolver._MAX_URL_LENGTH`: pasted
 * garbage beyond it is rejected before it reaches the server or its regexes.
 */
const val MAX_BOOK_URL_LENGTH: Int = 8192

/** Why a pasted book URL cannot be submitted. */
enum class UrlInputError {
    EMPTY,
    UNSUPPORTED_SCHEME,
    INVALID,
    TOO_LONG,
}

/** Outcome of validating one pasted URL: a normalized URL or an error. */
data class UrlInputValidation(
    val url: String? = null,
    val error: UrlInputError? = null,
) {
    val isValid: Boolean
        get() = url != null && error == null
}

/**
 * Validates [raw] as a book page URL and returns its normalized form.
 *
 * Only absolute `http://` / `https://` URLs with a host are accepted; the
 * scheme is lower-cased before parsing so `HTTPS://…` works like a browser.
 * Surrounding whitespace and a leading BOM (common in clipboard content) are
 * stripped, while control characters or embedded whitespace are rejected.
 */
fun validateBookUrl(raw: String): UrlInputValidation {
    val text = raw.trim().trimStart('\uFEFF').trim()
    if (text.isEmpty()) return UrlInputValidation(error = UrlInputError.EMPTY)
    if (text.length > MAX_BOOK_URL_LENGTH) {
        return UrlInputValidation(error = UrlInputError.TOO_LONG)
    }
    if (text.any { it.code < 0x20 || it.code == 0x7f || it.isWhitespace() }) {
        return UrlInputValidation(error = UrlInputError.INVALID)
    }
    val lower = text.lowercase()
    if (!lower.startsWith("http://") && !lower.startsWith("https://")) {
        return UrlInputValidation(error = UrlInputError.UNSUPPORTED_SCHEME)
    }
    val scheme = lower.substringBefore("://")
    val normalized = scheme + text.substring(scheme.length)
    // OkHttp is lenient about an empty authority (``http:///path`` parses with
    // the path's first segment as host), so require an explicit authority.
    val rest = normalized.substringAfter("://")
    val authorityEnd = rest.indexOfFirst { it == '/' || it == '?' || it == '#' }
    val authority = if (authorityEnd < 0) rest else rest.substring(0, authorityEnd)
    if (authority.isBlank() || authority.startsWith(":")) {
        return UrlInputValidation(error = UrlInputError.INVALID)
    }
    val parsed = normalized.toHttpUrlOrNull()
        ?: return UrlInputValidation(error = UrlInputError.INVALID)
    if (parsed.host.isBlank()) {
        return UrlInputValidation(error = UrlInputError.INVALID)
    }
    return UrlInputValidation(url = parsed.toString())
}

/** Result of turning pasted input into the `POST /api/v1/tasks` body. */
data class UrlDownloadRequest(
    val request: AddTaskRequest? = null,
    val error: UrlInputError? = null,
)

/**
 * Builds the task body for [raw], or reports the validation error.
 *
 * The URL flow sends only the `url` field; `site`/`book_id`/`title` stay at
 * their defaults and are omitted by the serializer, so the server resolves
 * the identity from the URL itself.
 */
fun urlDownloadRequest(raw: String): UrlDownloadRequest {
    val validation = validateBookUrl(raw)
    val url = validation.url ?: return UrlDownloadRequest(error = validation.error)
    return UrlDownloadRequest(request = AddTaskRequest(url = url))
}

/** Localized message resource for [error]. */
@StringRes
fun urlInputErrorRes(error: UrlInputError): Int = when (error) {
    UrlInputError.EMPTY -> R.string.url_download_error_empty
    UrlInputError.UNSUPPORTED_SCHEME -> R.string.url_download_error_scheme
    UrlInputError.INVALID -> R.string.url_download_error_invalid
    UrlInputError.TOO_LONG -> R.string.url_download_error_too_long
}
