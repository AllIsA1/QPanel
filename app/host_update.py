#!/usr/bin/env python3
"""Собственный апдейтер панели: ставит последний тег из GitHub Releases.

Запускается detached из app.update.apply() (python3 app/host_update.py).
Не зависит от systemd-апдейтера и его устаревших копий на хосте.
"""
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request

SRC = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO = "AllIsA1/QPanel"
SERVICE = os.environ.get("QPANEL_SERVICE", "qpanel.service")
LOG = "/var/log/qpanel-update.log"


def _log(msg: str) -> None:
    line = f"== {msg}\n"
    try:
        with open(LOG, "a") as f:
            f.write(line)
    except OSError:
        pass


def _latest_tag() -> str:
    try:
        import json
        req = urllib.request.Request(f"https://api.github.com/repos/{REPO}/releases/latest",
                                     headers={"User-Agent": "QPanel"})
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.load(r).get("tag_name", "")
    except Exception:
        pass
    try:  # fallback без лимитов API
        req = urllib.request.Request(f"https://github.com/{REPO}/releases.atom",
                                     headers={"User-Agent": "QPanel"})
        with urllib.request.urlopen(req, timeout=10) as r:
            feed = r.read().decode("utf-8", "replace")
        m = re.search(r"<id>tag:github\.com,2008:Repository/\d+/([^<]+)</id>", feed)
        return m.group(1) if m else ""
    except Exception:
        return ""


def _ver(v: str) -> tuple:
    try:
        return tuple(int(x) for x in v.lstrip("vV").split(".")[:3])
    except ValueError:
        return (0,)


def main() -> None:
    tag = _latest_tag()
    if not tag:
        _log("update: GitHub недоступен, пропуск")
        return
    try:
        cur = open(os.path.join(SRC, "VERSION")).read().strip()
    except OSError:
        cur = "0.0.0"
    _log(f"update: установлено {cur}, последний релиз {tag}")
    if _ver(tag) <= _ver(cur):
        _log("update: новой версии нет, пропуск")
        return
    tmp = tempfile.mkdtemp(prefix="qpanel-update-")
    try:
        urllib.request.urlretrieve(f"https://github.com/{REPO}/archive/refs/tags/{tag}.tar.gz",
                                   os.path.join(tmp, "src.tar.gz"))
        with tarfile.open(os.path.join(tmp, "src.tar.gz")) as t:
            t.extractall(tmp)
        root = os.path.join(tmp, f"QPanel-{tag.lstrip('vV')}")
        shutil.copytree(root, SRC, dirs_exist_ok=True)  # venv в архиве отсутствует — сохраняется
        pip = os.path.join(SRC, "venv", "bin", "pip")
        if os.path.exists(pip):
            subprocess.run([pip, "install", "--quiet", "-r", os.path.join(SRC, "requirements.txt")],
                           check=True)
        subprocess.run(["systemctl", "restart", SERVICE], check=True)
        _log(f"update: установлено {tag}, сервис перезапущен")
    except Exception as e:  # noqa: BLE001 — всё пишем в лог, процесс detached
        _log(f"update: ошибка {e!r}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())