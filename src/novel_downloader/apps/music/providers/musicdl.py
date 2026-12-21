"""musicdl 平台适配器：把 vendored 的 musicdl 客户端统一到我们的 MusicProvider。

v2.0 关键决策：
- 复用 musicdl 的 BaseMusicClient.search()（含 URL 拼接、多线程、直链有效性校验），
  不自己重写各平台协议；搜索时即解析好直链，download 阶段零额外请求
- 传一个空 Progress 替身，避免 vendored 库往终端刷进度条
- musicdl 无分页 offset 概念，「加载更多」对这些平台不适用（返回空）
- HLS(m3u8) 流暂不支持直链下载，明确给出原因而不是产出坏文件
"""

import importlib
import importlib.util
import math
import os
import shutil
import tempfile
import threading

import requests

from .base import MusicProvider, ResolveResult, Track
from .creds import get as get_cred

#: Vendored platform modules all import the shared ``..utils`` package and
#: ``.base``.  When aggregate search starts one thread per platform, two
#: threads importing those siblings at the same time can deadlock CPython's
#: per-module import locks (``_DeadlockError``) or observe a half-initialised
#: package (``ImportError: cannot import name ...``).  Serialising the import
#: here costs milliseconds once and makes concurrent searches reliable.
_IMPORT_LOCK = threading.RLock()

# 平台 key -> (显示名, 模块路径, 类名)
# 模块路径指向 vendored 的实现，惰性 import：选中哪个平台才加载哪个
_BASE = "novel_downloader.apps.music.providers._vendor.musicdl.modules.sources."
PLATFORMS = {
    "migu": ("咪咕音乐", _BASE + "migu", "MiguMusicClient"),
    "kuwo": ("酷我音乐", _BASE + "kuwo", "KuwoMusicClient"),
    "kugou": ("酷狗音乐", _BASE + "kugou", "KugouMusicClient"),
    "qianqian": ("千千音乐", _BASE + "qianqian", "QianqianMusicClient"),
    "fivesing": ("5sing", _BASE + "fivesing", "FiveSingMusicClient"),
    "bilibili": ("哔哩哔哩", _BASE + "bilibili", "BilibiliMusicClient"),
    "deezer": ("Deezer", _BASE + "deezer", "DeezerMusicClient"),
    "jamendo": ("Jamendo", _BASE + "jamendo", "JamendoMusicClient"),
    "audius": ("Audius", _BASE + "audius", "AudiusMusicClient"),
    "streetvoice": ("StreetVoice", _BASE + "streetvoice", "StreetVoiceMusicClient"),
    "jiosaavn": ("JioSaavn", _BASE + "jiosaavn", "JioSaavnMusicClient"),
    "fma": ("Free Music Archive", _BASE + "fma", "FMAMusicClient"),
    "ccmixter": ("ccMixter", _BASE + "ccmixter", "CCMixterMusicClient"),
    "opengameart": ("OpenGameArt", _BASE + "opengameart", "OpenGameArtMusicClient"),
    "wikimediacommons": (
        "Wikimedia Commons",
        _BASE + "wikimediacommons",
        "WikimediaCommonsMusicClient",
    ),
    "suno": ("Suno", _BASE + "suno", "SunoMusicClient"),
    "bodian": ("波点音乐", _BASE + "bodian", "BodianMusicClient"),
    "moov": ("MOOV", _BASE + "moov", "MOOVMusicClient"),
    "joox": ("JOOX", _BASE + "joox", "JooxMusicClient"),
    # 「中」档：鉴权较多，搜索/下载可能依赖平台账号 Cookie
    "qq": ("QQ音乐", _BASE + "qq", "QQMusicClient"),
    "qobuz": ("Qobuz", _BASE + "qobuz", "QobuzMusicClient"),
    "spotify": ("Spotify", _BASE + "spotify", "SpotifyMusicClient"),
    "tidal": ("TIDAL", _BASE + "tidal", "TIDALMusicClient"),
    "soda": ("汽水音乐", _BASE + "soda", "SodaMusicClient"),
}


def _deps_ok(needs):
    for dep in needs or ():
        if dep == "node":
            if not (shutil.which("node") or shutil.which("nodejs")):
                return False
        elif importlib.util.find_spec(dep) is None:
            return False
    return True


#: 轻档平台里仍依赖额外可选包的（其余依赖由 base 的公共依赖保证）。
#: TIDAL 的 vendor 模块在 import 时就 ``import aigpy``；缺包时如果照常注册，
#: 用户会在平台列表里看到它，一搜就得到一个「缺少可选依赖」的报错。
#: QQ 的 qqutils 在 import 时就 ``import orjson``；orjson 是编译扩展，
#: Chaquopy 仓库没有 Android wheel，所以 Android 上必须在这里把它挡掉，
#: 而不是让平台注册成功、搜索时才炸。
PLATFORM_DEPS = {
    "tidal": ("aigpy",),
    "qq": ("orjson",),
}


def _light_platforms():
    """只保留依赖已满足的轻档平台。"""
    return {
        key: value
        for key, value in PLATFORMS.items()
        if _deps_ok(PLATFORM_DEPS.get(key, ()))
    }


#: 注册表实际可用的轻档平台（导入时求值一次）。
LIGHT_PLATFORMS = _light_platforms()

# 需要额外条件（账号凭据 / 可访问性）才能出结果的平台 -> 界面提示语
PLATFORM_NOTES = {
    "qobuz": "Qobuz 需能访问 open.qobuz.com；当前网络不可达时会搜不到结果。",
    "soda": (
        "汽水音乐需配置设备 Cookie（点「平台凭据」粘贴 "
        '{"cookies": {...}}），否则可能长时间无响应。'
    ),
    "deezer": "Deezer 需能访问 deezer.com；当前网络不可达时会报错。",
    "suno": "Suno 需能访问 suno.com；当前网络不可达时会报错。",
    "moov": "MOOV 需能访问 moov.hk；当前网络不可达时会超时。",
    "joox": "JOOX 需能访问 joox.com；当前网络不可达时会超时。",
    "tidal": (
        "TIDAL 需在本平台配置账号凭据（token JSON，点「平台凭据」），否则搜索为空。"
    ),
    "spotify": (
        "Spotify 需能访问 open.spotify.com，且下载依赖第三方服务；当前环境通常不可达。"
    ),
    "apple": (
        "Apple Music 需账号；DRM 解密需要自备 CDM（.wvd 设备文件），"
        "本机还需能访问 music.apple.com。"
    ),
    "soundcloud": (
        "SoundCloud 搜索可用；DRM/HLS 下载需要自备 CDM（.wvd）与外部 N_m3u8DL-RE。"
    ),
    "youtube": (
        "YouTube Music 搜索走 ytmusicapi（已随安装包提供）；下载依赖第三方解析服务，"
        "当前网络可能不可达。"
    ),
}

# 「重」档：装了依赖才注册。needs 里 "node" 表示需要外部 Node 可执行文件。
HEAVY_PLATFORMS = {
    "apple": ("Apple Music", _BASE + "apple", "AppleMusicClient", ("pywidevine",)),
    "soundcloud": (
        "SoundCloud",
        _BASE + "soundcloud",
        "SoundCloudMusicClient",
        ("pywidevine",),
    ),
    "youtube": (
        "YouTube",
        _BASE + "youtube",
        "YouTubeMusicClient",
        # The vendored client searches through ytmusicapi; it never invokes
        # Node itself (the old "node" requirement kept it hidden for nothing).
        ("ytmusicapi",),
    ),
}

# 所有可构建的平台（重档也在内；是否注册由依赖可用性决定）
ALL_PLATFORMS = {**PLATFORMS, **{k: v[:3] for k, v in HEAVY_PLATFORMS.items()}}


def heavy_available():
    """返回依赖已满足的「重」档平台 [(key, 显示名), ...]。"""
    return [(k, v[0]) for k, v in HEAVY_PLATFORMS.items() if _deps_ok(v[3])]


# 平台分组：界面下拉按组归类、组内按显示名排序
_GROUP_OF = {
    "netease": "国内",
    "qq": "国内",
    "migu": "国内",
    "kuwo": "国内",
    "kugou": "国内",
    "qianqian": "国内",
    "fivesing": "国内",
    "bilibili": "国内",
    "bodian": "国内",
    "soda": "国内",
    "streetvoice": "国内",
    "moov": "国内",
    "joox": "国内",
    "apple": "国际",
    "spotify": "国际",
    "tidal": "国际",
    "qobuz": "国际",
    "deezer": "国际",
    "soundcloud": "国际",
    "youtube": "国际",
    "jamendo": "曲库",
    "audius": "曲库",
    "jiosaavn": "曲库",
    "fma": "曲库",
    "ccmixter": "曲库",
    "opengameart": "曲库",
    "wikimediacommons": "曲库",
    "suno": "曲库",
}
GROUP_ORDER = ["国内", "国际", "曲库"]


def group_of(key):
    return _GROUP_OF.get(key, "其它")


class _NullTask:
    def __init__(self):
        self.total = None
        self.completed = 0


def _to_duration_s(value):
    """各平台 duration_s 形态不一：int/float/"185"/"185.5"/"3:45"。

    解析失败（如 "3:45" 这种 mm:ss 形态）归 0——一行坏数据不能让整次
    搜索结果列表全军覆没。NaN/负无穷也归 0，否则序列化层会拿到非法值。
    """
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return 0
    if not math.isfinite(number) or number <= 0:
        return 0
    return int(number)


class _NullProgress:
    """rich.Progress 的替身。

    musicdl 的 search/_search 会调用它，但界面不需要终端进度条。
    """

    def __init__(self):
        self.tasks = {}

    def add_task(self, *args, **kwargs):
        tid = len(self.tasks)
        self.tasks[tid] = _NullTask()
        return tid

    def update(self, task_id=None, **kwargs):
        t = self.tasks.get(task_id)
        if t is None:
            return
        if "total" in kwargs and kwargs["total"] is not None:
            t.total = kwargs["total"]
        if "completed" in kwargs and kwargs["completed"] is not None:
            t.completed = kwargs["completed"]

    def advance(self, task_id=None, advance=1):
        t = self.tasks.get(task_id)
        if t is not None:
            t.completed += advance


def _clamp_timeout(value, connect, read):
    """Return ``(connect, read)`` bounded by the configured aggregate budget.

    ``value`` may be ``None`` (vendor omitted it), a number (applies to both
    phases) or a ``(connect, read)`` tuple.  Anything unrecognised falls back
    to the bound instead of reaching ``requests``.
    """
    bound = (float(connect), float(read))
    if value is None:
        return bound
    if isinstance(value, (tuple, list)):
        if len(value) != 2:
            return bound
        first, second = value
        try:
            return (min(float(first), bound[0]), min(float(second), bound[1]))
        except (TypeError, ValueError):
            return bound
    try:
        number = float(value)
    except (TypeError, ValueError):
        return bound
    if number <= 0:
        return bound
    return (min(number, bound[0]), min(number, bound[1]))


class MusicdlProvider(MusicProvider):
    """由 vendored musicdl 客户端驱动的通用 provider。"""

    requires_login = False
    supports_playlists = False
    #: musicdl has no paging concept: ``search(offset>0)`` answers an empty
    #: list, so the search response advertises ``supports_offset: false``.
    supports_offset = False

    def __init__(
        self, key, work_dir=None, search_size=15, max_retries=2, timeout=(10, 45)
    ):
        if key not in ALL_PLATFORMS:
            raise KeyError(f"未移植的平台：{key}")
        display, module_path, cls_name = ALL_PLATFORMS[key]
        self.key = key
        self.display_name = display
        self._module_path = module_path
        self._cls_name = cls_name
        self._search_size = int(search_size)
        self._max_retries = max(1, int(max_retries))
        # (连接, 读取) 超时：海外不可达的平台不必干等到天荒地老，正常平台几乎无感
        self._timeout = tuple(timeout) if timeout else None
        self._work_dir = work_dir or os.path.join(tempfile.gettempdir(), "nydl_musicdl")
        self._client = None

    # ---------- 内部 ----------

    def reload(self):
        """丢弃已建客户端；下次搜索会用最新凭据重建。"""
        self._client = None

    def _get_client(self):
        if self._client is None:
            # Only the import is serialised: vendor constructors may perform
            # network work (or raise on missing credentials) and must stay
            # independent per platform.
            with _IMPORT_LOCK:
                module = importlib.import_module(self._module_path)
            cls = getattr(module, self._cls_name)
            cookies = get_cred(self.key) or None
            client = cls(
                search_size_per_source=self._search_size,
                search_size_per_page=self._search_size,
                work_dir=self._work_dir,
                disable_print=True,
                max_retries=self._max_retries,
                default_search_cookies=cookies,
                default_parse_cookies=cookies,
                default_download_cookies=cookies,
            )
            self._install_default_timeout(client)
            self._client = client
        return self._client

    def _install_default_timeout(self, client):
        """Apply the (connect, read) timeout bound on every session request.

        Passing ``timeout`` in ``request_overrides`` collided with vendor
        calls that pass their own ``timeout=10`` and spread ``**kwargs`` over
        it (``TypeError: got multiple values for keyword argument 'timeout'``),
        which silently turned those platforms into "0 results" / 30-second
        hangs.  Wrapping the session's ``request`` instead fills the timeout
        when the vendor call did not supply one, and clamps an explicit
        vendor timeout (10/20/30 seconds) to the configured bound: a single
        slow third-party parse call otherwise outlives the aggregate search
        budget and keeps its worker thread blocked long after the result was
        abandoned.
        """
        timeout = self._timeout
        if not timeout or not hasattr(client, "_initsession"):
            return
        connect, read = timeout
        original = client._initsession

        def patched() -> None:
            original()
            session = getattr(client, "session", None)
            if session is None:
                return
            real_request = session.request

            def request(method, url, **kwargs):
                kwargs["timeout"] = _clamp_timeout(kwargs.get("timeout"), connect, read)
                return real_request(method, url, **kwargs)

            session.request = request

        client._initsession = patched
        patched()

    def _to_track(self, info):
        # Vendor fields are external data: a platform may return ``None``, a
        # number or an object where a string is expected.  Coerce every text
        # field so one odd row cannot fail ``track_dict``/``Track`` handling
        # for the whole search response.
        identifier = getattr(info, "identifier", None)
        song_name = getattr(info, "song_name", None)
        singers = getattr(info, "singers", None)
        album = getattr(info, "album", None)
        cover_url = getattr(info, "cover_url", None)
        ext = getattr(info, "ext", None)
        return Track(
            provider=self.key,
            id=str(identifier or song_name or ""),
            name=str(song_name) if song_name else "未知歌曲",
            artists=str(singers) if singers else "未知歌手",
            album=str(album) if album else "未知专辑",
            duration_s=_to_duration_s(getattr(info, "duration_s", None)),
            cover_url=str(cover_url) if cover_url else "",
            ext=str(ext).lstrip(".") if ext else "",
            extra={"info": info},
        )

    # ---------- 统一接口 ----------

    def search(self, keyword, limit=None, offset=0):
        if offset:
            return [], 0  # musicdl 不支持分页偏移
        try:
            # 客户端构造/平台模块导入也纳入异常归纳：某个平台的依赖
            # （如 pathvalidate）缺失时只影响该平台，且给出可读原因。
            client = self._get_client()
            wanted = None if limit is None else max(1, int(limit))
            if wanted is not None:
                size = min(self._search_size, wanted)
                client.search_size_per_source = size
                client.search_size_per_page = size
            infos = client.search(
                keyword=keyword,
                num_threadings=5,
                main_process_context=_NullProgress(),
                main_progress_id=None,
            )
        except ModuleNotFoundError as e:
            # 平台模块的可选依赖（如 pathvalidate）缺失：点名平台，别让
            # 整个引擎看起来都不可用
            raise RuntimeError(
                f"{self.display_name} 缺少可选依赖：{e.name or e}"
            ) from e
        except AssertionError as e:
            # 凭据型平台（TIDAL / Deezer / SoundCloud 等）在凭据缺失或不完整
            # 时会用断言拒绝构造客户端；原文是英文，换成界面能直接展示的
            # 提示。不同 vendor 模块的措辞不一样（"cookies are not
            # configured"、"arl should be configured"……），统一按
            # “未配置”关键字识别。
            message = str(e)
            lowered = message.lower()
            if "not configured" in lowered or "should be configured" in lowered:
                raise RuntimeError(
                    f"{self.display_name} 需要先在「平台凭据」里配置账号信息"
                ) from e
            raise
        except Exception as e:
            # 超时不是“接口已变更”，单独给一句可操作的提示，别让用户去
            # 怀疑平台失效。
            if isinstance(e, (TimeoutError, requests.exceptions.Timeout)):
                raise RuntimeError(
                    f"{self.display_name} 搜索超时（请求超过时限），请稍后重试"
                ) from e
            # 平台接口不可达/变更时，把底层晦涩异常包成可读信息，界面直接可见
            raise RuntimeError(
                f"{self.display_name} 搜索失败（接口不可达或已变更）："
                f"{type(e).__name__} {str(e)[:80]}"
            ) from e
        tracks = [self._to_track(i) for i in infos]
        if limit is not None:
            tracks = tracks[: max(1, int(limit))]
        return tracks, len(tracks)

    def resolve(self, track, level=None):
        # extra 可能为 None（如外部手工构造的 Track），别让 .get 直接炸
        info = (track.extra or {}).get("info")
        if info is None:
            return ResolveResult(reason="缺少平台解析数据")
        if isinstance(info, dict):
            # 搜索结果可能经过 JSON 往返（桌面桥 / REST），SongInfo 会退化成
            # 普通 dict；这种情况下拿不到 ``with_valid_download_url``。
            # 明确提示重新搜索，而不是抛 AttributeError 让整批下载崩掉。
            return ResolveResult(reason="搜索结果已失效，请重新搜索后再下载")
        if str(getattr(info, "protocol", "HTTP")).upper() == "HLS":
            return ResolveResult(reason="HLS 流暂不支持直链下载")
        if not info.with_valid_download_url:
            return ResolveResult(reason="该平台未返回可下载直链")
        url = info.download_url
        if not isinstance(url, str) or not url:
            # 平台标了 with_valid_download_url 却给出非字符串/空直链
            # （vendor 个别源确实如此）：拦下来，别让 requests 在拼接时崩
            return ResolveResult(reason="该平台返回的直链不是有效 URL")
        return ResolveResult(
            url=url,
            ext=(info.ext or "").lstrip("."),
            http_headers=dict(info.default_download_headers or {}),
        )

    def lyric(self, track):
        info = (track.extra or {}).get("info")
        return ((info.lyric or "") if info is not None else ""), ""
