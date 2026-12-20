package com.lingyi.noveldl.ui.tasks

import com.lingyi.noveldl.R
import com.lingyi.noveldl.data.AddTaskRequest
import com.lingyi.noveldl.data.Api
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

/**
 * JVM tests for the "paste a book URL to download" flow: URL validation and
 * normalization, the `POST /api/v1/tasks` body (only `url` is sent), and the
 * wire request against a MockWebServer.
 */
class UrlDownloadInputTest {

    // Same configuration Api uses, so encoding matches the real request body.
    private val wireJson = Json {
        ignoreUnknownKeys = true
        explicitNulls = false
        encodeDefaults = false
    }

    // ---- validation ----

    @Test
    fun blankInputIsReportedAsEmpty() {
        assertEquals(UrlInputError.EMPTY, validateBookUrl("").error)
        assertEquals(UrlInputError.EMPTY, validateBookUrl("   \n\t ").error)
        assertEquals(UrlInputError.EMPTY, validateBookUrl("\uFEFF  ").error)
    }

    @Test
    fun nonHttpSchemesAreRejected() {
        listOf(
            "javascript:alert(1)",
            "ftp://example.com/book/1",
            "file:///etc/passwd",
            "data:text/html,hi",
            "example.com/book/1",
            "//example.com/book/1",
        ).forEach { raw ->
            assertEquals(
                "expected scheme error for $raw",
                UrlInputError.UNSUPPORTED_SCHEME,
                validateBookUrl(raw).error,
            )
        }
    }

    @Test
    fun malformedHttpUrlsAreRejected() {
        listOf(
            "http://",
            "https://",
            "http:///book/1",
            "https://exa mple.com/book/1",
            "https://example.com/book 1",
            "https://example.com/book\n1",
            "https://example.com/\u0000x",
        ).forEach { raw ->
            assertEquals(
                "expected invalid error for ${raw.replace("\n", "\\n")}",
                UrlInputError.INVALID,
                validateBookUrl(raw).error,
            )
        }
    }

    @Test
    fun urlsLongerThanTheCapAreRejectedAtTheBoundary() {
        val prefix = "https://example.com/"
        val atCap = prefix + "a".repeat(MAX_BOOK_URL_LENGTH - prefix.length)
        val overCap = prefix + "a".repeat(MAX_BOOK_URL_LENGTH - prefix.length + 1)

        assertEquals(MAX_BOOK_URL_LENGTH, atCap.length)
        assertTrue(validateBookUrl(atCap).isValid)
        assertEquals(UrlInputError.TOO_LONG, validateBookUrl(overCap).error)
    }

    @Test
    fun surroundingWhitespaceAndBomAreStripped() {
        val result = validateBookUrl("  \uFEFF https://example.com/book/123  \n")

        assertTrue(result.isValid)
        assertEquals("https://example.com/book/123", result.url)
    }

    @Test
    fun schemeCaseIsNormalizedAndHostIsLowercased() {
        val result = validateBookUrl("HTTPS://Example.COM/Book/123?from=share")

        assertTrue(result.isValid)
        assertEquals("https://example.com/Book/123?from=share", result.url)
    }

    @Test
    fun httpLinksAndPortsArePreserved() {
        val result = validateBookUrl("http://example.com:8080/book/9")

        assertTrue(result.isValid)
        assertEquals("http://example.com:8080/book/9", result.url)
    }

    @Test
    fun validResultCarriesNoErrorAndInvalidResultCarriesNoUrl() {
        val valid = validateBookUrl("https://example.com/book/1")
        assertNull(valid.error)
        assertTrue(valid.isValid)

        val invalid = validateBookUrl("not a url")
        assertNull(invalid.url)
        assertFalse(invalid.isValid)
    }

    // ---- request body ----

    @Test
    fun urlDownloadRequestSendsOnlyTheNormalizedUrl() {
        val result = urlDownloadRequest("  https://Example.com/book/42  ")

        val request = result.request
        assertNull(result.error)
        assertEquals("https://example.com/book/42", request!!.url)
        assertEquals("", request.site)
        assertEquals("", request.book_id)
        assertNull(request.title)
    }

    @Test
    fun invalidInputProducesNoRequest() {
        val result = urlDownloadRequest("javascript:alert(1)")

        assertNull(result.request)
        assertEquals(UrlInputError.UNSUPPORTED_SCHEME, result.error)
    }

    @Test
    fun urlRequestBodyOmitsEmptyIdentityFields() {
        val request = urlDownloadRequest("https://example.com/book/42").request!!
        val body = wireJson.encodeToString(AddTaskRequest.serializer(), request)

        assertEquals("""{"url":"https://example.com/book/42"}""", body)
        assertFalse(body, body.contains("\"site\""))
        assertFalse(body, body.contains("\"book_id\""))
        assertFalse(body, body.contains("\"title\""))
    }

    @Test
    fun identityRequestOmitsTheUrlField() {
        val body = wireJson.encodeToString(
            AddTaskRequest.serializer(),
            AddTaskRequest(site = "qidian", book_id = "1"),
        )

        assertEquals("""{"site":"qidian","book_id":"1"}""", body)
        assertFalse(body, body.contains("\"url\""))
    }

    @Test
    fun everyErrorHasItsOwnLocalizedResource() {
        val resources = UrlInputError.entries.map(::urlInputErrorRes)

        assertEquals(UrlInputError.entries.size, resources.distinct().size)
        assertEquals(R.string.url_download_error_empty, urlInputErrorRes(UrlInputError.EMPTY))
        assertEquals(
            R.string.url_download_error_scheme,
            urlInputErrorRes(UrlInputError.UNSUPPORTED_SCHEME),
        )
        assertEquals(R.string.url_download_error_invalid, urlInputErrorRes(UrlInputError.INVALID))
        assertEquals(R.string.url_download_error_too_long, urlInputErrorRes(UrlInputError.TOO_LONG))
    }

    // ---- wire contract ----

    private lateinit var server: MockWebServer

    @Before
    fun startServer() {
        server = MockWebServer()
        server.start()
        resetService()
    }

    @After
    fun stopServer() {
        server.shutdown()
        resetService()
    }

    private fun baseUrl(): String = server.url("/").toString()

    private fun json(body: String, code: Int = 200): MockResponse =
        MockResponse()
            .setResponseCode(code)
            .setHeader("Content-Type", "application/json")
            .setBody(body)

    /** [Api] is a singleton; clear the cached Retrofit service between tests. */
    private fun resetService() {
        val field = Api::class.java.getDeclaredField("service")
        field.isAccessible = true
        field.set(Api, null)
    }

    private fun taskResponse(): String =
        """{"task_id":"t-url","title":"示例小说","site":"b520",""" +
            """"book_id":"8_8187","status":"queued","chapters_done":0,""" +
            """"chapters_total":0,"progress":0.0,"error":null,""" +
            """"exported_paths":{},"created_at":0.0,"finished_at":null}"""

    @Test
    fun urlRequestPostsTheUrlFieldToTasks() = runBlocking {
        server.enqueue(json(taskResponse()))
        Api.configure(baseUrl(), null)

        val target = urlDownloadRequest(" https://example.com/book/42 ").request!!
        val result = Api.call { Api.service().addTask(target) }

        assertTrue(result.isSuccess)
        val post = server.takeRequest()
        assertEquals("POST", post.method)
        assertEquals("/api/v1/tasks", post.path)
        assertTrue(post.getHeader("Content-Type")!!.startsWith("application/json"))
        val body = post.body.readUtf8()
        assertTrue("url missing in $body", body.contains("\"url\":\"https://example.com/book/42\""))
        assertFalse("empty site must stay off the wire: $body", body.contains("\"site\""))
        assertFalse("empty book_id must stay off the wire: $body", body.contains("\"book_id\""))
    }

    @Test
    fun urlRequestFailureCarriesTheServerDetail() = runBlocking {
        server.enqueue(json("""{"detail":"unsupported site"}""", 422))
        Api.configure(baseUrl(), null)

        val target = urlDownloadRequest("https://example.com/book/42").request!!
        val result = Api.call { Api.service().addTask(target) }

        assertTrue(result.isFailure)
        assertEquals("unsupported site", result.exceptionOrNull()?.message)
    }
}
