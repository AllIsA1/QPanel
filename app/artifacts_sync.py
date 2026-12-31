"""Загрузка Linux-ядер серверных частей: у каждого протокола свой репозиторий-источник."""

from __future__ import annotations

import gzip
import io
import json
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile

from app import core

DEFAULT_REPO = "yanisplugg/yptun"
GZ_ARTIFACT_RE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*-linux-(amd64|arm64)\.gz)$")

# Протокол панели -> ядро. kind: способ получения бинарников.
CORES = {
    "vless": {"label": "Xray (VLESS)", "artifact": "xray-server", "net": "tcp", "kind": "xray",
              "src": "github.com/XTLS/Xray-core"},
    "naive": {"label": "Sing-box", "artifact": "naive-server", "net": "tcp", "kind": "singbox",
              "src": "github.com/SagerNet/sing-box"},
    "mieru": {"label": "Mieru / Mita", "artifact": "mita", "net": "udp", "kind": "mieru",
              "src": "github.com/enfein/mieru"},
    "snolc": {"label": "Crossloom (snolc)", "artifact": "crossloom-server", "net": "tcp", "kind": "crosspool",
              "src": "github.com/crossloom/crossloom"},
    "masterdns": {"label": "MasterDNS", "artifact": "masterdns-server", "net": "udp", "kind": "masterdns",
                  "src": "github.com/masterking32/MasterDnsVPN"},
    "trusttunnel": {"label": "TrustTunnel", "artifact": "trusttunnel-endpoint", "net": "tcp+udp", "kind": "trusttunnel",
                    "src": "github.com/TrustTunnel/TrustTunnel"},
    "amneziawg": {"label": "AmneziaWG", "artifact": "amneziawg-server", "net": "udp", "kind": "amneziawg",
                  "src": "ypntun releases"},
    "openflux": {"label": "OpenFlux", "artifact": "openflux-server", "net": None, "kind": "openflux",
                 "src": "github.com/p1neappleXpress/OpenFlux"},
    "freeturn": {"label": "FreeTurn / VKTurn", "artifact": "freeturn-server", "net": "udp", "kind": "freetur",
                 "src": "github.com/hackdiaz-dev/free-turn-proxy"},
    "turnable": {"label": "Turnable", "artifact": "turnable-server", "net": "udp", "kind": "turnable",
                 "src": "github.com/theairblow/turnable"},
    "qwdtt": {"label": "QWDTT", "artifact": "wdtt-server", "net": "udp", "kind": "qwdt",
              "src": "github.com/yanisplugg/yptun (rust-core)"},
    "olcrtc": {"label": "OlcRTC", "artifact": "olcrtc", "net": None, "kind": "olcrtc",
               "src": "github.com/ghostlane-project/olcrtc"},
    "hysteria2": {"label": "Hysteria 2", "artifact": "hysteria-server", "net": "udp", "kind": "hysteria",
                  "src": "github.com/apernet/hysteria"},
    "shadowsocks": {"label": "Shadowsocks (rust)", "artifact": "shadowsocks-server", "net": "tcp+udp", "kind": "shadowsocks",
                    "src": "github.com/shadowsocks/shadowsocks-rust"},
}

_OLCRTC_TAG = "v0.22.0"
_MIERU_TAG = "v3.41.0"


def _panel_version() -> str:
    for candidate in (os.path.join(os.path.dirname(os.path.dirname(__file__)), "VERSION"), "/srv/VERSION"):
        if os.path.isfile(candidate):
            with open(candidate, "r", encoding="utf-8") as f:
                v = f.read().strip()
                if v:
                    return v
    return os.environ.get("QPANEL_PANEL_VERSION", "1.0.0").strip()


def _headers(token: str = "") -> dict:
    headers = {"User-Agent": f"QPanel/{_panel_version()}", "Accept": "application/vnd.github+json"}
    tok = (token or os.environ.get("GITHUB_TOKEN", "") or os.environ.get("QPANEL_GITHUB_TOKEN", "")).strip()
    if tok:
        headers["Authorization"] = f"Bearer {tok}"
    return headers


def _fetch_json(url: str, token: str = "") -> dict:
    req = urllib.request.Request(url, headers=_headers(token))
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _download(url: str, token: str = "", timeout: int = 300) -> bytes:
    headers = {"User-Agent": f"QPanel/{_panel_version()}"}
    if token and "api.github.com" in url:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def _release(repo: str, tag: str = "", token: str = "") -> dict:
    if tag:
        norm = tag if tag.startswith("v") else f"v{tag}"
        try:
            return _fetch_json(f"https://api.github.com/repos/{repo}/releases/tags/{norm}", token)
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise
    return _fetch_json(f"https://api.github.com/repos/{repo}/releases/latest", token)


def _asset(release: dict, needle: str) -> str:
    for a in release.get("assets") or []:
        if needle.lower() in (a.get("name") or "").lower():
            return a.get("browser_download_url") or ""
    raise RuntimeError(f"в релизе {release.get('tag_name', '?')} нет ассета с {needle}")


def _gz(data: bytes) -> bytes:
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb", mtime=0) as f:
        f.write(data)
    return buf.getvalue()


def _tar_member(data: bytes, member: str) -> bytes:
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tf:
        for m in tf.getmembers():
            if m.isfile() and (m.name == member or m.name.endswith("/" + member)):
                return tf.extractfile(m).read()
    raise RuntimeError(f"в tar.gz нет файла {member}")


def _zip_member(data: bytes, member: str) -> bytes:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        for n in zf.namelist():
            if n == member or n.endswith("/" + member):
                return zf.read(n)
    raise RuntimeError(f"в zip нет файла {member}")


def _elf(data: bytes) -> bytes:
    if data[:4] != b"\x7fELF":
        raise RuntimeError("сборка не дала ELF-файл")
    return _gz(data)


def _go_build(repo: str, ref: str, pkg: str, out: str, env_extra: dict | None = None, sub: str = "") -> dict:
    """Клонирует и собирает бинарь для amd64+arm64; {arch: gz}. sub - подкаталог с go.mod."""
    go = shutil.which("go") or next((p for p in ("/usr/local/go/bin/go", "/usr/lib/go/bin/go") if os.path.isfile(p)), None)
    if not go:
        raise RuntimeError("нужен Go на панели: поставьте go >= 1.26 (для crosspool - 1.27)")
    with tempfile.TemporaryDirectory() as td:
        cmd = ["git", "clone", "--depth", "1"]
        if ref:
            cmd += ["--branch", ref]
        cmd += [f"https://github.com/{repo}", td]
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        env = dict(os.environ, CGO_ENABLED="0")
        if env_extra:
            env.update(env_extra)
        res = {}
        cwd = os.path.join(td, sub) if sub else td
        for arch in ("amd64", "arm64"):
            e = dict(env, GOOS="linux", GOARCH=arch)
            target = os.path.join(td, f"{out}-{arch}")
            r = subprocess.run([go, "build", "-trimpath", "-ldflags", "-s -w", "-o", target, pkg],
                               cwd=cwd, env=e, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            if r.returncode:
                raise RuntimeError(f"сборка {repo} ({arch}) не удалась: {(r.stderr or r.stdout)[-800:]}")
            res[arch] = _elf(open(target, "rb").read())
        return res


def fetch_core(key: str, arch: str = "all") -> dict:
    """Скачивает ядро протокола из его источника и кладёт в каталог артефактов.
    arch: "all" - обе архитектуры, иначе только указанная."""
    spec = CORES[key]
    kind, artifact = spec["kind"], spec["artifact"]
    if kind == "xray":
        rel = _release("XTLS/Xray-core")
        out = {}
        for a, name in (("amd64", "Xray-linux-64.zip"), ("arm64", "Xray-linux-arm64-v8a.zip")):
            if arch not in ("all", a):
                continue
            out[a] = _gz(_zip_member(_download(_asset(rel, name)), "xray"))
    elif kind == "singbox":
        rel = _release("SagerNet/sing-box")
        tag = (rel.get("tag_name") or "").lstrip("v")
        out = {arch: _gz(_tar_member(_download(_asset(rel, f"sing-box-{tag}-linux-{arch}.tar.gz")), "sing-box"))
               for arch in ("amd64", "arm64")}
    elif kind == "mieru":
        rel = _release("enfein/mieru", _MIERU_TAG)
        base = _MIERU_TAG.lstrip("v")
        out = {arch: _gz(_tar_member(_download(_asset(rel, f"mieru_{base}_linux_{arch}.tar.gz")), "mieru"))
               for arch in ("amd64", "arm64")}
        # клиентский бинарник каскада (exit-узел ходит через локальный mieru)
        core.save_artifact("mieru-linux-amd64.gz", _gz(_tar_member(_download(_asset(rel, f"mieru_{base}_linux_amd64.tar.gz")), "mieru")))
        core.save_artifact("mieru-linux-arm64.gz", _gz(_tar_member(_download(_asset(rel, f"mieru_{base}_linux_arm64.tar.gz")), "mieru")))
    elif kind == "crosspool":
        out = _crosspool_build()
    elif kind == "masterdns":
        rel = _release("masterking32/MasterDnsVPN")
        out = {}
        for a, name in (("amd64", "MasterDnsVPN_Server_Linux_AMD64.tar.gz"), ("arm64", "MasterDnsVPN_Server_Linux_ARM64.tar.gz")):
            with tarfile.open(fileobj=io.BytesIO(_download(_asset(rel, name))), mode="r:gz") as tf:
                m = next(m for m in tf.getmembers() if m.isfile() and m.name.split("/")[-1].startswith("MasterDnsVPN_Server"))
                out[a] = _gz(tf.extractfile(m).read())
    elif kind == "trusttunnel":
        rel = _release("TrustTunnel/TrustTunnel")
        tag = (rel.get("tag_name") or "").lstrip("v")
        out = {arch: _gz(_tar_member(_download(_asset(rel, f"trusttunnel-v{tag}-linux-{suffix}.tar.gz")), "trusttunnel_endpoint"))
               for arch, suffix in (("amd64", "x86_64"), ("arm64", "aarch64"))}
    elif kind == "amneziawg":
        # бинарники лежат только в архиве релизов YPtun
        rel = _release("yanisplugg/yptun")
        blob = _download(_asset(rel, "yptun-panel-artifacts-linux"))
        out = {}
        with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as tf:
            for m in tf.getmembers():
                base = m.name.split("/")[-1]
                if m.isfile() and base.startswith("amneziawg-go-linux-") and base.endswith(".gz"):
                    out[base.removeprefix("amneziawg-go-linux-").removesuffix(".gz")] = tf.extractfile(m).read()
        if not out:
            raise RuntimeError("в архиве YPtun нет amneziawg-go")
    elif kind == "openflux":
        out = _go_build("p1neappleXpress/OpenFlux", "", ".", "openflux")
    elif kind == "freetur":
        rel = _release("hackdiaz-dev/free-turn-proxy")
        out = {arch: _gz(_download(_asset(rel, f"server-linux-{arch}"))) for arch in ("amd64", "arm64")}
    elif kind == "turnable":
        rel = _release("theairblow/turnable")
        out = {arch: _gz(_download(_asset(rel, f"turnable-linux-{arch}"))) for arch in ("amd64", "arm64")}
    elif kind == "qwdt":
        out = _go_build("yanisplugg/yptun", "rust-core", ".", "wdtt-server", sub="wdtt-server")
    elif kind == "olcrtc":
        out = _go_build("ghostlane-project/olcrtc", _OLCRTC_TAG, "./cmd/olcrtc", "olcrtc")
    elif kind == "hysteria":
        rel = _release("apernet/hysteria")
        out = {arch: _gz(_download(_asset(rel, f"hysteria-linux-{arch}"))) for arch in ("amd64", "arm64")}
    elif kind == "shadowsocks":
        rel = _release("shadowsocks/shadowsocks-rust")
        ver = (rel.get("tag_name") or "").lstrip("v")
        out = {}
        for arch, target in (("amd64", "x86_64-unknown-linux-gnu"), ("arm64", "aarch64-unknown-linux-gnu")):
            data = _download(_asset(rel, f"shadowsocks-v{ver}.{target}.tar.xz"))
            with tarfile.open(fileobj=io.BytesIO(data), mode="r:xz") as tf:
                m = next(m for m in tf.getmembers() if m.isfile() and m.name.endswith("/ssserver"))
                out[arch] = _gz(tf.extractfile(m).read())
    else:
        raise RuntimeError(f"неизвестный тип ядра: {kind}")
    if arch in ("amd64", "arm64"):
        picked = {a: d for a, d in out.items() if a == arch}
        if not picked:
            raise RuntimeError(f"для {artifact} нет сборки {arch}")
        out = picked
    saved = []
    for arch, data in out.items():
        name = f"{artifact}-linux-{arch}.gz"
        core.save_artifact(name, data)
        saved.append(name)
    return {"saved": saved}


def _crosspool_build() -> dict:
    # crossloom: go.work с вложенными модулями; собираем cmd/crossloom из корня воркспейса
    return _go_build("crossloom/crossloom", "", "./cmd/crossloom", "crossloom")


# --- фоновые загрузки -------------------------------------------------------

_jobs: dict = {}
_jobs_lock = threading.Lock()


def job_status() -> dict:
    with _jobs_lock:
        return {k: dict(v) for k, v in _jobs.items()}


def start_download(key: str, arch: str = "all") -> str:
    if key not in CORES:
        raise KeyError(key)
    if arch not in ("all", "amd64", "arm64"):
        arch = "all"
    job_id = f"{key}-{arch}-{int(time.time())}"
    with _jobs_lock:
        # отдельная запись на архитектуру, иначе параллельные загрузки затрут друг друга в UI
        _jobs[f"{key}:{arch}"] = {"id": job_id, "state": "running", "error": "", "saved": [], "started": time.time()}

    def run():
        try:
            res = fetch_core(key, arch)
            with _jobs_lock:
                _jobs[f"{key}:{arch}"].update(state="done", saved=res["saved"])
        except Exception as exc:  # noqa: BLE001
            with _jobs_lock:
                _jobs[f"{key}:{arch}"].update(state="error", error=str(exc)[:300])

    threading.Thread(target=run, daemon=True).start()
    return job_id


# --- старая синхронизация из YPtun-релиза (автозагрузка при пустом каталоге) ---

def latest_repo_tag(repo: str = "") -> str:
    repo = (repo or os.environ.get("QPANEL_GITHUB_REPO", DEFAULT_REPO)).strip()
    now = time.time()
    if _LATEST_CACHE["tag"] and now - _LATEST_CACHE["t"] < 600:
        return _LATEST_CACHE["tag"]
    try:
        rel = _fetch_json(f"https://api.github.com/repos/{repo}/releases/latest")
        tag = (rel.get("tag_name") or "").strip()
        if tag:
            _LATEST_CACHE.update(t=now, tag=tag)
            return tag
    except Exception:
        pass
    return _LATEST_CACHE["tag"]


_LATEST_CACHE = {"t": 0.0, "tag": ""}
latest_tag = latest_repo_tag
panel_version = _panel_version


def sync_from_github(conn, actor: str, tag: str = "", arch_filter: str = "all", repo: str = "", token: str = "") -> tuple[str, list[str]]:
    """Полный набор ядер из релиза YPtun (yptun-panel-artifacts-linux.tar.gz + *-linux-*.gz)."""
    repo = (repo or os.environ.get("QPANEL_GITHUB_REPO", DEFAULT_REPO)).strip()
    arch_filter = (arch_filter or "all").strip().lower()
    if arch_filter not in ("all", "amd64", "arm64"):
        arch_filter = "all"
    release = _release(repo, tag, token)
    rel_tag = release.get("tag_name") or tag or f"v{panel_version()}"
    saved: list[str] = []
    bundle = next((a for a in release.get("assets") or []
                   if re.match(r"^yptun-panel-artifacts-linux.*\.tar\.gz$", a.get("name", ""))), None)
    if bundle:
        raw = _download(bundle["browser_download_url"], token, timeout=300)
        with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as tf:
            for member in tf.getmembers():
                if not member.isfile():
                    continue
                base = os.path.basename(member.name)
                m = GZ_ARTIFACT_RE.match(base)
                if not m or (arch_filter != "all" and m.group(2) != arch_filter):
                    continue
                extracted = tf.extractfile(member)
                if extracted is None:
                    continue
                core.save_artifact(base, extracted.read())
                saved.append(base)
    for asset in release.get("assets") or []:
        name = asset.get("name", "")
        m = GZ_ARTIFACT_RE.match(name)
        if not m or name in saved:
            continue
        if arch_filter != "all" and m.group(2) != arch_filter:
            continue
        core.save_artifact(name, _download(asset["browser_download_url"], token, timeout=180))
        saved.append(name)
    return rel_tag, saved
