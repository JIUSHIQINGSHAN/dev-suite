"""Immutable, content-addressed copies of public portable runtime files."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile

SKIP = {".git", "__pycache__", "node_modules", ".venv", ".pytest_cache"}
# project-init (https://github.com/JIUSHIQINGSHAN/project-init) keeps a copy of this module in
# source/runtime_support.py. Only the file-set rules differ; apply other fixes to both repositories.
ALLOWED_DIRS = {"skills", "bridge", "docs"}
ALLOWED_TOP = {"manifest.yaml", "requirements.txt", "README.md", "repositories.json",
               "values.server.example.json", "devsuite.cmd", "开发包.cmd", "开始.html"}
RECEIPT = ".suite-runtime.json"


def _hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _public(path: Path) -> bool:
    name = path.name.lower()
    return not (name.startswith(".env") or name.endswith((".conf", ".key", ".pem", ".p12", ".pfx", ".pyc"))
                or any(word in name for word in ("credential", "secret", "auth.json", "token.json")))


def public_content(data: bytes) -> bool:
    """Apply the same conservative credential screen to every public copy."""
    return not (re.search(rb"-----BEGIN (?:[A-Z ]+ )?PRIVATE KEY-----", data)
                or re.search(rb"\bsk-[A-Za-z0-9_-]{20,}", data)
                or re.search(rb'''(?i)["'](?:api_key|password|access_token|client_secret)["']\s*:\s*["'][^"']{4,}["']''', data))


def plan_runtime(source: Path, destination: Path) -> dict:
    source = source.expanduser().resolve(strict=True)
    destination = destination.expanduser().absolute()
    for parent in [destination, *destination.parents]:
        if parent.is_symlink() or (parent.exists() and getattr(parent.stat(), "st_file_attributes", 0) & 0x400):
            raise ValueError("稳定运行目录不能经过链接或交接点")
    if destination.is_relative_to(source):
        raise ValueError("稳定运行目录不能位于便携源文件内部")
    files = {}
    total = 0
    for path in sorted(source.rglob("*"), key=lambda p: p.as_posix()):
        relative = path.relative_to(source)
        if any(part.casefold() in SKIP or not _public(Path(part)) for part in relative.parts):
            continue
        if len(relative.parts) == 1:
            allowed = path.suffix == ".py" or path.name in ALLOWED_TOP
        else:
            allowed = relative.parts[0] in ALLOWED_DIRS
        if not allowed:
            continue
        info = path.lstat()
        if path.is_symlink() or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ValueError("运行文件必须为普通文件")
        if path.is_dir():
            continue
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("运行文件必须为普通文件")
        if info.st_size > 32 * 1024 * 1024:
            raise ValueError("运行文件超过上限")
        total += info.st_size
        if total > 256 * 1024 * 1024 or len(files) > 10000:
            raise ValueError("稳定运行副本超过上限")
        data = path.read_bytes()
        if not public_content(data):
            raise ValueError("公开运行副本检测到疑似凭据；未复制，文件内容已隐藏。")
        files[relative.as_posix()] = _hash(data)
    if not {"sync-suite.py", "client_adapters.py", "runtime_support.py"} <= set(files):
        raise ValueError("运行源不完整")
    identity = _hash(json.dumps(files, sort_keys=True, separators=(",", ":")).encode())
    root = destination / identity[:24]
    return {"source": str(source), "destination": str(destination), "root": str(root),
            "fingerprint": identity, "files": files, "mode": "stable_copy"}


def verify_runtime(root: Path, expected_fingerprint: str) -> dict:
    """Check a pinned immutable runtime locally without starting any program."""
    result = {"integrity": "failed", "files": 0, "reason": "运行副本与固定指纹不一致"}
    try:
        root = root.expanduser().absolute()
        if not root.is_dir() or root.is_symlink() or getattr(root.stat(), "st_file_attributes", 0) & 0x400:
            return result
        receipt_path = root / RECEIPT
        if receipt_path.stat().st_size > 2 * 1024 * 1024 or receipt_path.is_symlink():
            return result
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        if not isinstance(receipt, dict):
            return result
        files = receipt.get("files")
        if not isinstance(files, dict) or not files or len(files) > 10000:
            return result
        for name, digest in files.items():
            if (not isinstance(name, str) or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)
                    or "\\" in name or ":" in name or name.startswith("/")
                    or any(part in ("", ".", "..") for part in name.split("/"))):
                return result
        fingerprint = _hash(json.dumps(files, sort_keys=True, separators=(",", ":")).encode())
        if fingerprint != expected_fingerprint or receipt.get("fingerprint") != expected_fingerprint:
            return result
        actual = set()
        for path in root.rglob("*"):
            info = path.lstat()
            if path.is_symlink() or getattr(info, "st_file_attributes", 0) & 0x400:
                return result
            if path.is_file() and path.name != RECEIPT:
                actual.add(path.relative_to(root).as_posix())
        if actual != set(files):
            return result
        for name, digest in files.items():
            path = root / name
            if path.stat().st_size > 32 * 1024 * 1024 or _hash(path.read_bytes()) != digest:
                return result
        return {"integrity": "passed", "files": len(files), "reason": "固定指纹、文件清单及内容哈希一致"}
    except (OSError, ValueError, TypeError):
        return result


def _verified(root: Path, plan: dict) -> bool:
    return verify_runtime(root, plan["fingerprint"])["integrity"] == "passed"


def install_runtime(plan: dict) -> dict:
    source, destination, root = (Path(plan[key]) for key in ("source", "destination", "root"))
    if plan_runtime(source, destination) != plan:
        raise ValueError("运行源已改变，请重新预览")
    if root.exists():
        if not _verified(root, plan):
            raise ValueError("已有稳定运行副本与记录不一致；未覆盖")
        return {"root": str(root), "status": "unchanged", "fingerprint": plan["fingerprint"]}
    destination.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix=".suite-runtime-", dir=destination))
    try:
        for name, digest in plan["files"].items():
            data = (source / name).read_bytes()
            if _hash(data) != digest or not public_content(data):
                raise ValueError("运行源在复制期间改变，请重新预览")
            target = temporary / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        (temporary / RECEIPT).write_text(json.dumps({"fingerprint": plan["fingerprint"], "files": plan["files"]},
                                                   ensure_ascii=False, sort_keys=True), encoding="utf-8")
        if not _verified(temporary, plan):
            raise ValueError("稳定运行副本校验失败")
        try:
            os.rename(temporary, root)
        except FileExistsError:
            if not _verified(root, plan):
                raise ValueError("并发创建的运行副本不一致；未覆盖")
        if not _verified(root, plan):
            raise ValueError("稳定运行副本读回校验失败")
        return {"root": str(root), "status": "installed", "fingerprint": plan["fingerprint"]}
    finally:
        if temporary.exists():
            shutil.rmtree(temporary)
