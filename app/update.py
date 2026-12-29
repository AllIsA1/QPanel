"""Версия панели и проверка новых релизов GitHub (badge на «Обзоре»)."""
from __future__ import annotations

import json
import os
import re
import time
import urllib.request

SRC = os.environ.get("QPANEL_SRC") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO = "AllIsA1/QPanel"
CACHE_DIR = os.environ.get("QPANEL_CACHE", "/srv/qpanel/data")


def _local_version() -> str:
    try:
        with open(os.path.join(SRC, "VERSION")) as f:
            return f.read().strip() or "dev"
    except OSError:
        return "dev"


def _ver_tuple(v: str) -> tuple:
    try:
        return tuple(int(x) for x in v.split(".")[:3])
    except ValueError:
        return (0,)


def _fetch_latest() -> tuple[str, str]:
    """(tag, url) последнего релиза: GitHub API, при неудаче — atom-лента (без лимитов)."""
    try:
        req = urllib.request.Request(
            f"https://api.github.com/repos/{REPO}/releases/latest",
            headers={"User-Agent": "QPanel", "Accept": "application/vnd.github+json"})
        with urllib.request.urlopen(req, timeout=8) as r:
            d = json.load(r)
        tag, url = d.get("tag_name", ""), d.get("html_url", "")
        if tag:
            return tag, url
    except Exception:
        pass
    try:
        req = urllib.request.Request(f"https://github.com/{REPO}/releases.atom",
                                     headers={"User-Agent": "QPanel"})
        with urllib.request.urlopen(req, timeout=8) as r:
            feed = r.read().decode("utf-8", "replace")
        m = re.search(r"<id>tag:github\.com,2008:Repository/\d+/([^<]+)</id>", feed)
        if m:
            return m.group(1), f"https://github.com/{REPO}/releases"
    except Exception:
        pass
    return "", ""


def _latest_release(force: bool = False) -> tuple[str, str, str]:
    """(tag, html_url, ошибка). Кэш 10 минут; неудачи не кэшируются."""
    cache = os.path.join(CACHE_DIR, "release-check.json")
    if not force:
        try:
            with open(cache) as f:
                d = json.load(f)
            if time.time() - d.get("t", 0) < 600:
                return d.get("tag", ""), d.get("url", ""), ""
        except (OSError, ValueError):
            pass
    tag, url = _fetch_latest()
    if not tag:
        return "", "", "нет связи с GitHub"
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
        with open(cache, "w") as f:
            json.dump({"t": time.time(), "tag": tag, "url": url}, f)
    except OSError:
        pass
    return tag, url, ""


def status(force: bool = False) -> dict:
    v = _local_version()
    tag, url, err = _latest_release(force)
    latest = tag.lstrip("vV")
    up_to_date = True
    if latest and _ver_tuple(latest) > _ver_tuple(v):
        up_to_date = False
    return {"sha": v, "date": "", "up_to_date": up_to_date,
            "behind": 0, "subject": url or err, "latest": latest or v}


def apply() -> dict:
    """Обновление: маркер для хост-апдейтера + собственный апдейт (не зависит от него).

    host_update.py ставит последний тег из GitHub Releases сам: скачивает архив,
    перезаписывает файлы панели, обновляет зависимости и перезапускает сервис.
    Процесс detached — панель умрёт при рестарте сервиса, это нормально.
    """
    import subprocess
    import sys

    marker = os.environ.get("QPANEL_UPDATE_FILE", "/srv/qpanel/update.request")
    try:
        with open(marker, "w") as f:
            f.write(str(time.time()))
    except OSError:
        pass  # маркер не обязателен: собственный апдейт сработает независимо

    script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "host_update.py")
    try:
        subprocess.Popen([sys.executable, script], stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True, cwd=SRC)
    except OSError as exc:
        return {"ok": False, "message": f"Updater недоступен: {exc}"}
    return {"ok": True, "message": "Обновление запущено. Панель перезапустится через минуту — обновите страницу позже."}
