"""Версия панели и проверка новых релизов GitHub (badge на «Обзоре»)."""
from __future__ import annotations

import json
import os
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


def _latest_release() -> tuple[str, str]:
    """(tag, html_url) последнего релиза GitHub, кэш 10 минут."""
    cache = os.path.join(CACHE_DIR, "release-check.json")
    try:
        with open(cache) as f:
            d = json.load(f)
        if time.time() - d.get("t", 0) < 600:
            return d.get("tag", ""), d.get("url", "")
    except (OSError, ValueError):
        pass
    tag = url = ""
    try:
        req = urllib.request.Request(
            f"https://api.github.com/repos/{REPO}/releases/latest",
            headers={"User-Agent": "QPanel", "Accept": "application/vnd.github+json"})
        with urllib.request.urlopen(req, timeout=8) as r:
            d = json.load(r)
        tag, url = d.get("tag_name", ""), d.get("html_url", "")
    except Exception:
        return tag, url
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
        with open(cache, "w") as f:
            json.dump({"t": time.time(), "tag": tag, "url": url}, f)
    except OSError:
        pass
    return tag, url


def status() -> dict:
    v = _local_version()
    tag, url = _latest_release()
    latest = tag.lstrip("vV")
    up_to_date = True
    if latest and _ver_tuple(latest) > _ver_tuple(v):
        up_to_date = False
    return {"sha": v, "date": "", "up_to_date": up_to_date,
            "behind": 0, "subject": url or "нет связи с GitHub", "latest": latest or v}


def apply() -> dict:
    """Запрос на обновление: хост-апдейтер подхватит файл и поставит новый релиз."""
    marker = os.environ.get("QPANEL_UPDATE_FILE", "/srv/qpanel/update.request")
    try:
        with open(marker, "w") as f:
            f.write(str(time.time()))
    except OSError as exc:
        return {"ok": False, "message": f"Updater недоступен: {exc}"}
    return {"ok": True, "message": "Обновление запущено. Панель перезапустится через минуту — обновите страницу позже."}
