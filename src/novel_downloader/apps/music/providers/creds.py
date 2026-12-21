"""平台凭据存储。

v2.1 关键决策：
- 只存「平台 key -> 原始 dict」，不解释语义——各平台需要的字段不同
  （TIDAL 要 token 字段的 JSON，汽水音乐要 {"cookies": {...}}），由用户按提示粘贴
- 落盘在项目根目录 platform_creds.json，纯文本便于用户自查
"""

import contextlib
import json
import os
import threading

from ..paths import creds_file

_FILE = str(creds_file())

#: Credentials are a handful of small JSON blobs; anything larger is corruption.
MAX_CREDS_BYTES = 256 * 1024

#: Serialises read-merge-write within one process: two concurrent saves used
#: to share one ``.tmp`` name and could replace the file with a truncated
#: blend of both payloads.
_WRITE_LOCK = threading.RLock()


def load():
    """Read the credential map; any defect degrades to ``{}``.

    The document is bounded like the music settings file: a huge or
    non-object file is treated as absent instead of being loaded whole.
    """
    try:
        with open(_FILE, "rb") as f:
            raw = f.read(MAX_CREDS_BYTES + 1)
    except OSError:
        return {}
    if len(raw) > MAX_CREDS_BYTES:
        return {}
    try:
        data = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


def get(key):
    return load().get(key) or {}


def set(key, data):
    """写入或清除某平台凭据（data 为空则清除）。

    凭据是敏感数据：写入失败时清掉 ``.tmp`` 残留，避免半截明文留在盘上。
    读-改-写全程持有进程内锁，临时文件带进程/线程标识，并发保存不会互相
    覆盖同一个 ``.tmp``。
    """
    with _WRITE_LOCK:
        all_ = load()
        if data:
            all_[key] = data
        else:
            all_.pop(key, None)
        tmp = _FILE + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(all_, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            # 里面存着平台登录凭据（TIDAL token、站点 cookies），落盘前收紧到
            # 仅属主可读写——与 weapi.save_cookies / cookie_io.write_cookie_items
            # 保持一致（Windows 上 chmod 只能尽力而为，失败不影响保存）。
            with contextlib.suppress(OSError):
                os.chmod(tmp, 0o600)
            os.replace(tmp, _FILE)
        finally:
            # os.replace 成功后 tmp 已不存在；失败时把半截明文清掉
            with contextlib.suppress(OSError):
                if os.path.exists(tmp):
                    os.remove(tmp)


def clear(key):
    set(key, {})
