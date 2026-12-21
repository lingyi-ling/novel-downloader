package com.lingyi.noveldl.ui.music

import org.junit.Assert.assertEquals
import org.junit.Test

/** JVM tests for the file name the system DownloadManager shows for music. */
class DownloadManagerMusicSaverTest {

    @Test
    fun decodesPercentEncodedCjkFileNames() {
        assertEquals(
            "晴天 - 周杰伦.mp3",
            musicDownloadFileName(
                "/downloads/music/%E5%91%A8%E6%9D%B0%E4%BC%A6/%E5%8F%B6%E6%83%A0%E7%BE%8E/" +
                    "%E6%99%B4%E5%A4%A9%20-%20%E5%91%A8%E6%9D%B0%E4%BC%A6.mp3",
            ),
        )
    }

    @Test
    fun dropsQueryAndFragmentBeforeDecoding() {
        assertEquals(
            "a.mp3",
            musicDownloadFileName("/downloads/music/Artist/Album/a.mp3?token=1#frag"),
        )
    }

    @Test
    fun keepsPlainNamesAndToleratesMalformedEscapes() {
        assertEquals("a.mp3", musicDownloadFileName("/downloads/music/a.mp3"))
        assertEquals("bad%.mp3", musicDownloadFileName("/downloads/music/bad%.mp3"))
    }
}
