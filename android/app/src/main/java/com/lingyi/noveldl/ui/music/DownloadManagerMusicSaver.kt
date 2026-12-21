package com.lingyi.noveldl.ui.music

import android.content.Context
import com.lingyi.noveldl.data.HistoryDownloader
import com.lingyi.noveldl.data.HistoryFile
import com.lingyi.noveldl.data.MusicJobResult
import java.net.URLDecoder

/**
 * File name to show in the public Downloads folder for a music result.
 *
 * The engine percent-encodes every path segment (CJK titles become
 * ``%E6%99%B4...``), so the raw URL leaf cannot be used as a display name.
 * Decode the last segment, dropping any query/fragment first; malformed
 * escapes fall back to the raw leaf instead of throwing.
 */
internal fun musicDownloadFileName(downloadUrl: String): String {
    val leaf = downloadUrl
        .substringBefore('?')
        .substringBefore('#')
        .substringAfterLast('/')
    return runCatching { URLDecoder.decode(leaf, "UTF-8") }.getOrDefault(leaf)
}

/**
 * Saves an engine-produced track through the system DownloadManager, i.e. into
 * the public Downloads folder (or the user's chosen directory on the other
 * path used by the history screen).
 *
 * Kept as an interface in the runner so job orchestration can be tested on a
 * plain JVM; this implementation is the Android side of the hand-off.
 */
class DownloadManagerMusicSaver(private val context: Context) : MusicFileSaver {

    override fun save(result: MusicJobResult): Result<Unit> {
        val name = musicDownloadFileName(result.download_url)
        return HistoryDownloader.enqueue(
            context,
            HistoryFile(
                name = name,
                ext = name.substringAfterLast('.', ""),
                download_url = result.download_url,
            ),
        ).map { Unit }
    }
}
