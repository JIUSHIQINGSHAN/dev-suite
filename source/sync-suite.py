#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["tomlkit>=0.13.2,<1", "PyYAML>=6.0.2,<7"]
# ///
"""Agent Suite Sync: deliberate, incremental config and skill installation.

The manifest and values are JSON (also valid YAML 1.2). No network calls,
credential discovery, process launches of MCP servers, or automatic installs.
"""
from __future__ import annotations

import argparse
import copy
import csv
import hashlib
import io
import json
import ntpath
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
# Optional parser imports must not create bytecode during a zero-write preview.
sys.dont_write_bytecode = True
import tempfile
import time
import uuid
import zipfile
from dataclasses import dataclass, field
from typing import Any
import tomllib

VERSION = "1.2.0"
HERE = Path(__file__).resolve().parent
# Importlib callers do not automatically put the script directory on sys.path.
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,79}$")
PLACEHOLDER = re.compile(r"\$\{([A-Z][A-Z0-9_]*)\}")
SECRET_KEY = re.compile(r"(^|_)(secret|password|passwd|token|api_key|apikey|authorization|credential)(_|$)", re.I)
SKIP_DIRS = {".git", ".venv", "venv", "__pycache__", "node_modules", ".pytest_cache"}
MAX_FILE = 32 * 1024 * 1024
MAX_BUNDLE = 256 * 1024 * 1024


class SuiteError(Exception):
    """An intentionally content-free error safe to present in a shared log."""


def fail(message: str) -> None:
    raise SuiteError(message)


def duplicate_checked(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            fail("Duplicate object key; input rejected (values suppressed).")
        result[key] = value
    return result


def json_load(text: str) -> Any:
    try:
        return json.loads(text, object_pairs_hook=duplicate_checked,
                          parse_constant=lambda _: fail("Non-finite JSON number rejected."))
    except (ValueError, TypeError):
        fail("Invalid JSON input (content suppressed).")


def read_json(path: Path) -> dict:
    try:
        obj = json_load(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError):
        fail("Cannot read UTF-8 JSON input (content suppressed).")
    if not isinstance(obj, dict):
        fail("Expected a JSON object.")
    return obj


def require_name(value: Any) -> str:
    if not isinstance(value, str) or not NAME.fullmatch(value):
        fail("Entry names must be safe ASCII letters, numbers, underscores or hyphens.")
    return value


def validate_manifest(raw: dict) -> dict:
    if type(raw.get("version")) is not int or raw["version"] != 1:
        fail("Manifest version must be 1.")
    if set(raw) - {"version", "suite_name", "mcp_servers", "skills", "bundle"}:
        fail("Unknown manifest field; hooks and provider/auth settings are not supported.")
    require_name(raw.get("suite_name"))
    servers = raw.get("mcp_servers", {})
    if not isinstance(servers, dict):
        fail("mcp_servers must be an object.")
    for name, cfg in servers.items():
        require_name(name)
        if not isinstance(cfg, dict) or set(cfg) - {"type", "command", "args", "cwd"}:
            fail("Only credential-free stdio command, args and cwd are supported in manifest MCP entries.")
        if cfg.get("type", "stdio") != "stdio" or not isinstance(cfg.get("command"), str) or not cfg["command"]:
            fail("Manifest MCP entries require a stdio command.")
        if not isinstance(cfg.get("args", []), list) or any(not isinstance(v, str) for v in cfg.get("args", [])):
            fail("MCP args must be a string array.")
        if "cwd" in cfg and not isinstance(cfg["cwd"], str):
            fail("MCP cwd must be a string.")
        for text in [cfg["command"], *cfg.get("args", [])]:
            if re.search(r"(?i)(?:^|--|[-_])(?:api[-_]?key|password|token|secret)(?:\s|[=:]|$)", text) or re.search(r"\bsk-[A-Za-z0-9_-]{16,}", text):
                fail("Potential inline credential in manifest command/args; use a bridge-side private file.")
    skills = raw.get("skills", [])
    if not isinstance(skills, list):
        fail("skills must be an array.")
    seen = set()
    for item in skills:
        if not isinstance(item, dict) or not {"name", "source"} <= set(item) or set(item) - {"name", "source", "native_plugin"}:
            fail("Each skill requires name and source, with optional native_plugin.")
        require_name(item["name"])
        if "native_plugin" in item:
            require_name(item["native_plugin"])
        if item["name"].casefold() in seen or not isinstance(item["source"], str) or not item["source"]:
            fail("Duplicate skill name or invalid skill source.")
        seen.add(item["name"].casefold())
    bundle = raw.get("bundle", {})
    if not isinstance(bundle, dict) or set(bundle) - {"files", "secrets"}:
        fail("bundle accepts only files and explicit secrets path lists.")
    destinations = set()
    for category in ("files", "secrets"):
        if not isinstance(bundle.get(category, []), list):
            fail("Bundle files/secrets must be arrays.")
        for item in bundle.get(category, []):
            if not isinstance(item, dict) or set(item) != {"source", "destination"} or not isinstance(item["source"], str):
                fail("Bundle entries require source and destination paths only.")
            dest = safe_destination(item["destination"])
            if dest.casefold() in destinations or dest.split("/")[0].casefold() in {"skills", "manifest.yaml", "sync-suite.py", "requirements.txt", "readme.md", "bundle-index.json", "values.server.example.json"}:
                fail("Duplicate or reserved bundle destination.")
            destinations.add(dest.casefold())
            if category == "files" and (sensitive_filename(dest) or sensitive_filename(item["source"])):
                fail("Potential secret file must be declared in bundle.secrets, not bundle.files.")
    return raw


def load_values(path: Path | None) -> dict[str, str]:
    values = read_json(path) if path else {}
    for key, value in values.items():
        if not isinstance(key, str) or not re.fullmatch(r"[A-Z][A-Z0-9_]*", key) or not isinstance(value, str):
            fail("Values must map uppercase placeholder names to strings.")
        if SECRET_KEY.search(key):
            fail("Credential fields are forbidden in values; use bridge-side private files.")
    values.setdefault("SUITE_HOME", str(HERE))
    if path is None:
        values.setdefault("PYTHON", sys.executable)
        values.setdefault("BRIDGE_HOME", str(HERE / "bridge"))
        values.setdefault("SKILLS_HOME", str(HERE / "skills"))
    return values


def render(value: Any, values: dict, stack=()) -> Any:
    if isinstance(value, str):
        def substitute(match):
            name = match.group(1)
            if name in stack:
                fail("Cyclic placeholder reference.")
            if name not in values or not values[name]:
                fail("Missing placeholder: " + name)
            return render(values[name], values, stack + (name,))
        result = PLACEHOLDER.sub(substitute, value)
        if "${" in result:
            fail("Malformed or unresolved placeholder.")
        return result
    if isinstance(value, list):
        return [render(v, values, stack) for v in value]
    if isinstance(value, dict):
        return {k: render(v, values, stack) for k, v in value.items()}
    return value


def resolve_path(value: str, base: Path) -> Path:
    p = Path(value).expanduser()
    if os.name != "nt" and re.match(r"^[A-Za-z]:[\\/]", value):
        fail("Windows absolute path cannot be used on this platform.")
    return p.absolute() if p.is_absolute() else (base / p).absolute()


def yaml_module():
    try:
        import yaml
    except ImportError:
        fail("Hermes YAML requires PyYAML: use uv run --script sync-suite.py or install requirements with uv.")
    class UniqueLoader(yaml.SafeLoader):
        pass
    def mapping(loader, node, deep=False):
        if any(key.tag == "tag:yaml.org,2002:merge" for key, _ in node.value):
            fail("YAML merge keys are not supported; make MCP configuration explicit first.")
        result = {}
        for key_node, value_node in node.value:
            key = loader.construct_object(key_node, deep=deep)
            if not isinstance(key, str) or key in result:
                fail("Non-string or duplicate YAML key rejected (content suppressed).")
            result[key] = loader.construct_object(value_node, deep=deep)
        return result
    UniqueLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, mapping)
    return yaml, UniqueLoader


def parse_config(data: bytes, kind: str) -> dict:
    try:
        text = data.decode("utf-8-sig")
        if kind == "toml":
            result = tomllib.loads(text)
        elif kind == "yaml":
            yaml, loader = yaml_module()
            result = yaml.load(text, Loader=loader)
        else:
            result = json_load(text)
    except SuiteError:
        raise
    except Exception:
        fail("Invalid client configuration; parser details suppressed to protect credentials.")
    if not isinstance(result, dict):
        fail("Client configuration must be an object/table, including empty configs.")
    # Reject recursive YAML aliases rather than recursing while comparing/copying.
    def check(obj, parents):
        if isinstance(obj, (dict, list)):
            if id(obj) in parents:
                fail("Recursive configuration aliases are not supported.")
            parents = parents | {id(obj)}
            for v in (obj.values() if isinstance(obj, dict) else obj):
                check(v, parents)
    check(result, set())
    return result


def canonical(cfg: Any) -> Any:
    if not isinstance(cfg, dict):
        return cfg
    cfg = copy.deepcopy(cfg)
    if cfg.get("type") == "stdio":
        cfg.pop("type")
    for key in ("env", "args"):
        if cfg.get(key) in ({}, [], None):
            cfg.pop(key, None)
    def normalize(value):
        if isinstance(value, str) and (re.match(r"^[A-Za-z]:[\\/]", value) or value.startswith("/")):
            return ntpath.normcase(ntpath.normpath(value)) if re.match(r"^[A-Za-z]:", value) else os.path.normpath(value)
        if isinstance(value, list):
            return [normalize(v) for v in value]
        return value
    return {k: normalize(v) for k, v in cfg.items()}


def native_server(cfg: dict, target: str) -> dict:
    result = copy.deepcopy(cfg)
    result.pop("type", None)
    if target == "claude":
        result["type"] = "stdio"
    return result


def merge_config(before: bytes | None, kind: str, key: str, servers: dict, replacements: set[str], target: str):
    old = parse_config(before, kind) if before is not None else {}
    current = old.get(key, {})
    if not isinstance(current, dict):
        fail("Existing MCP server section must be an object/table.")
    expected = copy.deepcopy(old)
    actions = []
    new_servers = copy.deepcopy(current)
    for name, cfg in servers.items():
        cfg = native_server(cfg, target)
        if name in current and canonical(current[name]) == canonical(cfg):
            actions.append({"entry": name, "action": "unchanged"})
            continue
        if name in current and name not in replacements:
            fail("MCP entry conflict: " + name + "; pass --replace " + name + " to manage that entry explicitly.")
        new_servers[name] = cfg
        actions.append({"entry": name, "action": "replace" if name in current else "add"})
    if new_servers == current:
        return before, old, actions
    expected[key] = new_servers
    if kind == "toml":
        try:
            import tomlkit
        except ImportError:
            fail("Codex TOML requires tomlkit: use uv run --script sync-suite.py or install requirements with uv.")
        try:
            document = tomlkit.parse(before.decode("utf-8-sig")) if before else tomlkit.document()
            if key not in document:
                document[key] = tomlkit.table()
            for item in actions:
                if item["action"] != "unchanged":
                    document[key][item["entry"]] = new_servers[item["entry"]]
            output = tomlkit.dumps(document).encode("utf-8")
        except Exception:
            fail("TOML incremental merge failed (content suppressed).")
    elif kind == "yaml":
        yaml, _ = yaml_module()
        try:
            output = yaml.safe_dump(expected, allow_unicode=True, sort_keys=False).encode("utf-8")
        except Exception:
            fail("YAML serialization failed (content suppressed).")
    else:
        output = (json.dumps(expected, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")
    if parse_config(output, kind) != expected:
        fail("Configuration preservation check failed; no writes made.")
    return output, expected, actions


def is_link(path: Path) -> bool:
    return path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction())


def lexists(path: Path) -> bool:
    return os.path.lexists(path)


def link_snapshot(path: Path) -> str | None:
    if not lexists(path):
        return None
    if not is_link(path):
        fail("Existing real skill file/directory is protected: " + path.name)
    return str(path.resolve(strict=False))


def require_private(path: Path) -> None:
    """Make credential-bearing files owner-only before writing any contents."""
    os.chmod(path, 0o600)
    if os.name == "nt":
        try:
            who = subprocess.run(["whoami", "/user", "/fo", "csv", "/nh"], capture_output=True,
                                 check=True, timeout=10)
            sid_match = re.search(rb"S-1-\d+(?:-\d+)+", who.stdout)
            if not sid_match:
                fail("Cannot establish current user SID for private file ACL.")
            sid = sid_match.group().decode("ascii")
            subprocess.run(["icacls", str(path), "/inheritance:r", "/grant:r", "*" + sid + ":F"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=10)
        except (OSError, subprocess.SubprocessError, IndexError, StopIteration):
            fail("Cannot restrict private output ACL; operation stopped.")


def atomic_write(path: Path, data: bytes) -> None:
    fd, temporary = tempfile.mkstemp(prefix=".suite-", suffix=".tmp", dir=path.parent)
    temp = Path(temporary)
    try:
        os.close(fd)
        require_private(temp)
        with temp.open("wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        if temp.exists():
            temp.unlink()


def make_link(source: Path, destination: Path, mode: str) -> None:
    if mode == "junction" and os.name != "nt":
        fail("Junctions require Windows; select symlink on this platform.")
    if mode == "junction":
        # PowerShell provides native NTFS junction creation. Paths are passed
        # through the environment, never interpolated as shell syntax.
        env = os.environ.copy()
        env["SUITE_LINK_SOURCE"] = str(source)
        env["SUITE_LINK_DEST"] = str(destination)
        result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                                 "New-Item -ItemType Junction -Path $env:SUITE_LINK_DEST -Target $env:SUITE_LINK_SOURCE -ErrorAction Stop | Out-Null"], env=env,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if result.returncode:
            fail("Could not create skill junction.")
    else:
        try:
            destination.symlink_to(source, target_is_directory=True)
        except OSError:
            fail("Could not create skill symlink; on Windows use --link-mode junction or enable Developer Mode.")


def remove_link(path: Path) -> None:
    if not is_link(path):
        fail("Refusing to remove a path that is no longer a skill link.")
    if path.is_symlink():
        path.unlink()
    else:
        path.rmdir()  # NTFS junction: rmdir removes the link, never its target.


@dataclass
class LinkChange:
    destination: Path
    source: Path
    original: str | None
    action: str
    provider: str | None = None


@dataclass
class InstallPlan:
    target: str
    config: Path
    skills_dir: Path
    kind: str
    before: bytes | None
    after: bytes | None
    expected: dict | None
    config_actions: list[dict] = field(default_factory=list)
    links: list[LinkChange] = field(default_factory=list)

    def summary(self):
        return {"target": self.target, "config": str(self.config), "skills_dir": str(self.skills_dir),
                "configuration_changed": self.after != self.before,
                "mcp": self.config_actions,
                "skills": [{"entry": x.destination.name, "action": x.action,
                            **({"provided_by": x.provider} if x.provider else {})} for x in self.links]}


def defaults(target: str, home: Path):
    if target == "claude":
        return home / ".claude.json", home / ".claude" / "skills", "json", "mcpServers"
    if target == "codex":
        root = Path(os.environ.get("CODEX_HOME", str(home / ".codex")))
        return root / "config.toml", home / ".agents" / "skills", "toml", "mcp_servers"
    if target == "hermes":
        default = Path(os.environ["LOCALAPPDATA"]) / "hermes" if os.name == "nt" and "LOCALAPPDATA" in os.environ else home / ".hermes"
        root = Path(os.environ.get("HERMES_HOME", str(default)))
        return root / "config.yaml", root / "skills", "yaml", "mcp_servers"
    if target == "pi":
        root = Path(os.environ.get("PI_CODING_AGENT_DIR", str(home / ".pi" / "agent")))
        return root / "mcp.json", root / "skills", "json", "mcpServers"
    fail("WorkBuddy/DSH adapters are not verified; configuration writes are explicitly unsupported.")


def verify_pi_package(package: Path | None) -> None:
    candidates = [package] if package else []
    executable = shutil.which("pi")
    if executable:
        root = Path(executable).parent / "node_modules"
        candidates.extend([root / "@earendil-works" / "pi-coding-agent", root / "@mariozechner" / "pi-coding-agent"])
    for candidate in candidates:
        if candidate is None:
            continue
        try:
            package_json = read_json(candidate / "package.json")
            docs = (candidate / "docs" / "mcp.md").read_text(encoding="utf-8")
            if package_json.get("name") in {"@earendil-works/pi-coding-agent", "@mariozechner/pi-coding-agent"} and "~/.pi/agent/mcp.json" in docs and '"mcpServers"' in docs:
                return
        except (SuiteError, OSError, UnicodeError):
            continue
    fail("Pi MCP schema not proven by an installed native package; use --only skills or --pi-package PATH to a verified installation.")


def claude_native_skill(home: Path, plugin_name: str, skill_name: str) -> Path | None:
    """Resolve an enabled native plugin without installing it or executing code."""
    settings_path = home / ".claude" / "settings.json"
    if not settings_path.is_file():
        return None
    settings = read_json(settings_path)
    enabled = settings.get("enabledPlugins", {})
    if not isinstance(enabled, dict):
        fail("Claude enabledPlugins must be an object.")
    ids = [key for key, value in enabled.items()
           if value is True and isinstance(key, str) and key.partition("@")[0] == plugin_name]
    if not ids:
        return None
    roots = []
    marketplaces = settings.get("extraKnownMarketplaces", {})
    for identifier in ids:
        market = identifier.partition("@")[2]
        entry = marketplaces.get(market, {}) if isinstance(marketplaces, dict) else {}
        source = entry.get("source", {}) if isinstance(entry, dict) else {}
        if isinstance(source, dict) and source.get("source") == "directory" and isinstance(source.get("path"), str):
            root = Path(source["path"]).expanduser().resolve()
            roots.append(root)
            index = root / ".claude-plugin" / "marketplace.json"
            if index.is_file():
                for plugin in read_json(index).get("plugins", []):
                    if isinstance(plugin, dict) and plugin.get("name") == plugin_name and isinstance(plugin.get("source"), str):
                        candidate = (root / plugin["source"]).resolve()
                        if candidate.is_relative_to(root):
                            roots.append(candidate)
    registry = home / ".claude" / "plugins" / "installed_plugins.json"
    if registry.is_file():
        entries = read_json(registry).get("plugins", {})
        if isinstance(entries, dict):
            for identifier in ids:
                installs = entries.get(identifier, [])
                if isinstance(installs, dict):
                    installs = [installs]
                if isinstance(installs, list):
                    for install in installs:
                        if isinstance(install, dict) and isinstance(install.get("installPath"), str):
                            roots.append(Path(install["installPath"]).expanduser().resolve())
    verified_plugin = False
    for root in dict.fromkeys(roots):
        metadata = root / ".claude-plugin" / "plugin.json"
        if not metadata.is_file():
            continue
        plugin = read_json(metadata)
        if plugin.get("name") != plugin_name:
            continue
        paths = plugin.get("skills", [])
        if not isinstance(paths, list):
            fail("Native plugin skills must be an explicit directory list.")
        verified_plugin = True
        for relative in paths:
            if not isinstance(relative, str):
                fail("Invalid native plugin skill path.")
            directory = (root / relative).resolve()
            if not directory.is_relative_to(root):
                fail("Native plugin skill escapes its installation root.")
            document = directory / "SKILL.md"
            if not document.is_file():
                fail("Enabled native plugin has a missing published skill file.")
            match = re.search(r"^name:\s*[\"']?([A-Za-z0-9_-]+)[\"']?\s*$",
                              document.read_text(encoding="utf-8-sig"), re.M)
            if match and match.group(1) == skill_name:
                return directory
    if not verified_plugin:
        fail("Cannot verify enabled native plugin installation: " + plugin_name)
    return None


def build_install_plan(manifest: dict, values: dict, target: str, *, config: Path | None = None,
                       skills_dir: Path | None = None, only="all", replacements=None,
                       home: Path | None = None, pi_package: Path | None = None,
                       runtime_root: Path | None = None, profile: Path | None = None,
                       runtime_files: dict[str, str] | None = None) -> InstallPlan:
    validate_manifest(manifest)
    replacements = set(replacements or ())
    names = set(manifest.get("mcp_servers", {})) | {s["name"] for s in manifest.get("skills", [])}
    if replacements - names:
        fail("--replace must name an entry explicitly present in this manifest.")
    cfg, skills, kind, key = defaults(target, home or Path.home())
    config, skills_dir = (config or cfg).absolute(), (skills_dir or skills).absolute()
    servers = render(manifest.get("mcp_servers", {}), values) if only != "skills" else {}
    if target == "pi" and servers:
        verify_pi_package(pi_package)
    if servers:
        resources = [resolve_path(render(item["source"], values), HERE)
                     for item in manifest.get("bundle", {}).get("files", [])]
        for cfg in servers.values():
            command = cfg["command"]
            if Path(command).is_absolute() and not Path(command).is_file():
                fail("MCP interpreter/command path does not exist.")
            if "cwd" in cfg and not resolve_path(cfg["cwd"], HERE).is_dir():
                fail("MCP working directory does not exist.")
            arguments = {os.path.normcase(str(resolve_path(arg, HERE).resolve()))
                         for arg in cfg.get("args", []) if Path(arg).is_absolute()}
            for resource in resources:
                if os.path.normcase(str(resource.resolve())) in arguments and not resource.is_file():
                    fail("MCP resource registered in manifest is missing; configuration was not written.")
    if runtime_root:
        def relocate(value):
            if isinstance(value, str) and Path(value).is_absolute():
                path = Path(os.path.abspath(value))
                if not path.is_relative_to(HERE):
                    path = path.resolve()
                if path.is_relative_to(HERE):
                    relative = path.relative_to(HERE)
                    name = relative.as_posix()
                    covered = bool(runtime_files) and (name in runtime_files or
                              (path.is_dir() and (name == "." or
                               any(item.startswith(name + "/") for item in runtime_files))))
                    if not covered:
                        fail("持续依赖未纳入稳定副本；请使用包外的持久解释器或受支持的包内运行文件，未写入。")
                    return str(runtime_root / relative)
            if isinstance(value, list):
                return [relocate(item) for item in value]
            if isinstance(value, dict):
                return {key: relocate(item) for key, item in value.items()}
            return value
        servers = relocate(servers)
    if config.is_symlink() or (lexists(config) and not config.is_file()):
        fail("Client config must be a regular file; linked configs require an explicit resolved --config path.")
    try:
        before = config.read_bytes() if config.exists() else None
    except OSError:
        fail("Cannot read client configuration.")
    after, expected, actions = (merge_config(before, kind, key, servers, replacements, target)
                                if servers else (before, None, []))
    links = []
    if only != "mcp":
        from client_adapters import scan_skills, skill_digest, _native_skills
        selected_names = {item["name"] for item in manifest.get("skills", [])}
        known, incomplete, issues = scan_skills(skills_dir, selected_names)
        if target == "claude" and profile:
            native, native_issues = _native_skills(profile, selected_names)
            for name, roots in native.items():
                known[name].extend(roots)
            issues.extend(native_issues)
        if issues:
            fail("技能盘点范围不完整；请先核对无法读取的目录或原生插件，未写入。")
        for item in render(manifest.get("skills", []), values):
            source = resolve_path(item["source"], HERE).resolve()
            if not source.is_dir() or not (source / "SKILL.md").is_file():
                fail("Skill source missing directory or SKILL.md: " + item["name"])
            destination = skills_dir / item["name"]
            if incomplete[item["name"]]:
                explicit_link_repair = (item["name"] in replacements and
                                        all(path == destination and is_link(path) for path in incomplete[item["name"]]))
                if not explicit_link_repair:
                    fail("同名技能入口不完整，不能按缺失补装：" + item["name"])
            observations = known[item["name"]]
            if observations:
                try:
                    same = all(skill_digest(root) == skill_digest(source) for root in observations)
                except (OSError, ValueError):
                    fail("技能内容身份未核实：" + item["name"])
                if same:
                    for root in observations:
                        links.append(LinkChange(root, root.resolve(), str(root.resolve()), "unchanged"))
                    continue
                if item["name"] not in replacements:
                    fail("同名技能内容冲突；未覆盖已有技能：" + item["name"])
            if target == "claude" and item.get("native_plugin"):
                native = claude_native_skill(home or Path.home(), item["native_plugin"], item["name"])
                if native is not None:
                    if lexists(destination):
                        fail("Native plugin and file skill are duplicated: " + item["name"] + "; preserve the confirmed duplicate before retrying.")
                    links.append(LinkChange(native, native, str(native), "unchanged", item["native_plugin"]))
                    continue
            if target == "hermes" and source.is_relative_to(skills_dir.resolve()):
                # Hermes discovers category directories recursively: do not add
                # duplicate top-level aliases into its own existing source tree.
                links.append(LinkChange(source, source, str(source), "unchanged"))
                continue
            # Installing into the source library itself is a genuine no-op.
            if destination.exists() and destination.resolve() == source:
                links.append(LinkChange(destination, source, str(source), "unchanged"))
                continue
            original = link_snapshot(destination)
            if original is not None and item["name"] not in replacements:
                fail("Skill link conflict: " + item["name"] + "; --replace may replace links only, never real directories.")
            persistent_source = source
            if runtime_root:
                if not source.is_relative_to(HERE):
                    fail("稳定安装只支持包内技能来源；外部来源须单独确认。")
                persistent_source = Path(relocate(str(source)))
                if not runtime_files or (source.relative_to(HERE) / "SKILL.md").as_posix() not in runtime_files:
                    fail("技能入口未纳入稳定副本；未写入。")
            links.append(LinkChange(destination, persistent_source, original, "replace" if original else "add"))
    return InstallPlan(target, config, skills_dir, kind, before, after, expected, actions, links)


def ensure_directory(path: Path, created: list[Path]) -> None:
    missing = []
    current = path
    while not current.exists():
        missing.append(current)
        current = current.parent
    if not current.is_dir():
        fail("Target parent is not a directory.")
    for directory in reversed(missing):
        directory.mkdir()
        created.append(directory)


def apply_install(plan: InstallPlan, link_mode: str = "symlink") -> dict:
    changed_links = [x for x in plan.links if x.action != "unchanged"]
    config_changed = plan.after != plan.before
    summary = plan.summary()
    if not config_changed and not changed_links:
        return {**summary, "status": "unchanged", "backup": None}
    created = []
    applied = []
    backup = None
    wrote_config = False
    owned_locks = []
    locks = []
    if config_changed:
        locks.append(plan.config.parent / (plan.config.name + ".suite.lock"))
    if changed_links:
        locks.append(plan.skills_dir.parent / ".suite-skills.lock")
    try:
        # Combined installs take the same skill lock as --only skills; otherwise
        # a failed concurrent installer could remove another installer's link.
        for lock in sorted(set(locks), key=str):
            ensure_directory(lock.parent, created)
            try:
                descriptor = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            except FileExistsError:
                fail("Another suite transaction or a stale suite lock exists; inspect it before retrying.")
            os.close(descriptor)
            owned_locks.append(lock)
        if config_changed:
            if plan.config.is_symlink() or (plan.config.read_bytes() if plan.config.exists() else None) != plan.before:
                fail("Client configuration changed since planning; no overwrite performed.")
            if plan.before is not None:
                backup = plan.config.with_name(plan.config.name + ".bak-suite-" + time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:8])
                atomic_write(backup, plan.before)
        for change in changed_links:
            if link_snapshot(change.destination) != change.original:
                fail("Skill destination changed since planning.")
            ensure_directory(change.destination.parent, created)
            if change.original is not None:
                remove_link(change.destination)
            applied.append(change)
            make_link(change.source, change.destination, link_mode)
        if config_changed:
            # Re-check after link work as clients may modify their config concurrently.
            if (plan.config.read_bytes() if plan.config.exists() else None) != plan.before:
                fail("Client configuration changed during installation; links will be rolled back.")
            atomic_write(plan.config, plan.after)
            wrote_config = True
            if parse_config(plan.config.read_bytes(), plan.kind) != plan.expected:
                fail("Post-write configuration verification failed.")
        for change in changed_links:
            if not change.destination.is_dir() or change.destination.resolve() != change.source:
                fail("Post-write skill link verification failed.")
        return {**summary, "status": "installed", "backup": str(backup) if backup else None}
    except BaseException as error:
        rollback_errors = []
        if wrote_config:
            try:
                if plan.config.read_bytes() != plan.after:
                    fail("Concurrent config change prevents automatic rollback.")
                if plan.before is None:
                    plan.config.unlink()
                else:
                    atomic_write(plan.config, plan.before)
            except Exception:
                rollback_errors.append("configuration")
        for change in reversed(applied):
            try:
                if lexists(change.destination):
                    if not is_link(change.destination) or change.destination.resolve() != change.source:
                        fail("Concurrent skill change prevents automatic rollback.")
                    remove_link(change.destination)
                if change.original is not None:
                    make_link(Path(change.original), change.destination, link_mode)
            except Exception:
                rollback_errors.append("skill link")
        if rollback_errors:
            fail("Installation failed; rollback incomplete for " + ", ".join(rollback_errors) + ". Inspect private backups before proceeding.")
        if isinstance(error, (SuiteError, KeyboardInterrupt, SystemExit)):
            raise
        fail("Installation failed; transaction rolled back (details suppressed).")
    finally:
        for lock in reversed(owned_locks):
            lock.unlink(missing_ok=True)
        for directory in reversed(created):
            try:
                directory.rmdir()
            except OSError:
                pass


def safe_destination(value: Any) -> str:
    if not isinstance(value, str) or not value or "\\" in value or ":" in value:
        fail("Bundle destinations must be relative POSIX paths.")
    p = PurePosixPath(value)
    if p.is_absolute() or any(part in {"..", ".", ""} for part in value.split("/")):
        fail("Unsafe archive destination rejected.")
    return str(p)


def sensitive_filename(value: str) -> bool:
    name = PurePosixPath(value.replace("\\", "/")).name.lower()
    return (name == ".env" or name.startswith(".env.") or name.endswith((".conf", ".key", ".pem", ".p12", ".pfx"))
            or any(x in name for x in ("credential", "secret", "auth.json", "token.json")))


def public_content(data: bytes) -> bool:
    from runtime_support import public_content as check
    return check(data)


def skill_files(root: Path):
    real_root = root.resolve()
    visited = set()
    def walk(path, relative):
        resolved = path.resolve()
        if not resolved.is_relative_to(real_root):
            fail("Nested skill link escapes its skill root; refusing to bundle external files.")
        if resolved.is_dir():
            if resolved in visited:
                fail("Recursive or duplicate skill directory link rejected.")
            visited.add(resolved)
            for child in sorted(path.iterdir(), key=lambda p: p.name.casefold()):
                if child.name.casefold() in SKIP_DIRS or sensitive_filename(child.name) or child.name.lower() == "secrets":
                    continue
                if child.is_dir() and (child / "SKILL.md").is_file():
                    # A category may itself contain a skill; its independently
                    # registered child skills are not this skill's support files.
                    continue
                yield from walk(child, relative / child.name)
        elif resolved.is_file():
            yield path, relative.as_posix()
        else:
            fail("Unsupported special file in skill source.")
    yield from walk(root, PurePosixPath())


@dataclass
class BundlePlan:
    output: Path
    manifest: dict
    values: dict
    files: list[tuple[Path, str, bool]]
    excluded_secrets: int

    def summary(self):
        return {"target": "server", "output": str(self.output), "files": len(self.files),
                "skills": len(self.manifest.get("skills", [])),
                "includes_explicit_secrets": any(secret for _, _, secret in self.files),
                "excluded_explicit_secrets": self.excluded_secrets}


def build_bundle_plan(manifest: dict, values: dict, output: Path, include_secrets=False) -> BundlePlan:
    validate_manifest(manifest)
    expanded = render(manifest, values)
    # These helpers are mandatory even for a minimal user-supplied manifest.
    declared = expanded.setdefault("bundle", {}).setdefault("files", [])
    for name in ("client_adapters.py", "dsh_observer.py", "runtime_support.py"):
        source = (HERE / name).resolve()
        if any(item["destination"].casefold() == name.casefold()
               for item in expanded["bundle"].get("secrets", [])):
            fail("Mandatory public runtime helper conflicts with a private bundle destination.")
        matching = [item for item in declared if item["destination"].casefold() == name.casefold()]
        if matching:
            if len(matching) != 1 or resolve_path(matching[0]["source"], HERE).resolve() != source:
                fail("Mandatory runtime helper destination conflicts with bundle manifest.")
        else:
            declared.append({"source": str(source), "destination": name})
    packaged = copy.deepcopy(manifest)
    files = []
    destinations = set()
    source_mapping = {}
    directory_mapping = {}
    def add(source, destination, secret=False):
        destination = safe_destination(destination)
        if destination.casefold() in destinations:
            fail("Archive path collision.")
        source = source.resolve()
        if not source.is_file():
            fail("Bundle source missing or not a regular file (contents suppressed).")
        if source.stat().st_size > MAX_FILE:
            fail("Bundle file exceeds 32 MiB safety limit.")
        destinations.add(destination.casefold())
        files.append((source, destination, secret))
    for item in expanded.get("bundle", {}).get("files", []):
        source = resolve_path(item["source"], HERE)
        add(source, item["destination"])
        source_mapping[str(source.resolve())] = "${SUITE_HOME}/" + item["destination"]
        parent, dest_parent = str(source.resolve().parent), str(PurePosixPath(item["destination"]).parent)
        if parent in directory_mapping and directory_mapping[parent] != "${SUITE_HOME}/" + dest_parent:
            fail("Ambiguous bundle directory mapping.")
        directory_mapping[parent] = "${SUITE_HOME}/" + dest_parent
    for item in expanded.get("bundle", {}).get("secrets", []):
        source = resolve_path(item["source"], HERE)
        source_mapping[str(source.resolve())] = "${SUITE_HOME}/" + item["destination"]
        if include_secrets:
            add(source, item["destination"], True)
    for index, skill in enumerate(expanded.get("skills", [])):
        source = resolve_path(skill["source"], HERE)
        if not (source / "SKILL.md").is_file():
            fail("Skill source missing SKILL.md: " + skill["name"])
        for path, rel in skill_files(source):
            add(path, "skills/" + skill["name"] + "/" + rel)
        packaged["skills"][index]["source"] = "${SUITE_HOME}/skills/" + skill["name"]
        directory_mapping[str(source.resolve())] = "${SUITE_HOME}/skills/" + skill["name"]
    def portable(text):
        is_absolute = Path(text).is_absolute() or bool(re.match(r"^[A-Za-z]:[\\/]", text))
        if is_absolute:
            # Resolve separator/case differences before matching Windows paths.
            resolved_text = str(resolve_path(text, HERE).resolve())
            normalized = os.path.normcase(resolved_text)
            for source, destination in source_mapping.items():
                if normalized == os.path.normcase(source):
                    return destination
            for original in sorted(directory_mapping, key=len, reverse=True):
                prefix = os.path.normcase(original).rstrip("/\\")
                if normalized == prefix or normalized.startswith(prefix + os.sep):
                    return directory_mapping[original] + resolved_text[len(prefix):].replace("\\", "/")
            fail("Unmapped machine-local path in bundled MCP entry; register its file in bundle.files first.")
        if re.search(r"[A-Za-z]:[\\/]", text) or re.search(r"(?:^|=)/", text):
            fail("Unmapped machine-local path in bundled MCP entry; register its file in bundle.files first.")
        return text
    for name, cfg in expanded.get("mcp_servers", {}).items():
        result = dict(cfg)
        original = manifest["mcp_servers"][name]
        if "${PYTHON}" in original["command"]:
            result["command"] = "${PYTHON}"
        else:
            result["command"] = portable(cfg["command"])
        result["args"] = [portable(arg) for arg in cfg.get("args", [])]
        if "cwd" in result:
            result["cwd"] = portable(result["cwd"])
        packaged["mcp_servers"][name] = result
    # Re-bundling on another machine must use only paths inside this extracted package.
    packaged["bundle"] = {"files": [], "secrets": []}
    for category in ("files", "secrets"):
        for item in expanded.get("bundle", {}).get(category, []):
            packaged["bundle"][category].append({"source": "${SUITE_HOME}/" + item["destination"], "destination": item["destination"]})
    total = sum(path.stat().st_size for path, _, _ in files)
    if total > MAX_BUNDLE:
        fail("Bundle exceeds 256 MiB safety limit.")
    for source, _, secret in files:
        if not secret and not public_content(source.read_bytes()):
            fail("Potential credential detected in public bundle content; file values suppressed.")
    output = output.absolute()
    if lexists(output):
        fail("Bundle output already exists; choose a new file name.")
    return BundlePlan(output, packaged, {"PYTHON": "/usr/bin/python3", "BRIDGE_HOME": "${SUITE_HOME}/bridge", "SKILLS_HOME": "${SUITE_HOME}/skills"}, files,
                      0 if include_secrets else len(expanded.get("bundle", {}).get("secrets", [])))


def write_bundle(plan: BundlePlan) -> dict:
    created = []
    ensure_directory(plan.output.parent, created)
    descriptor, temporary = tempfile.mkstemp(prefix=".suite-bundle-", suffix=".zip", dir=plan.output.parent)
    temp = Path(temporary)
    os.close(descriptor)
    try:
        require_private(temp)
        def put(archive, name, data):
            info = zipfile.ZipInfo(safe_destination(name))
            info.create_system = 3
            info.external_attr = (stat.S_IFREG | 0o600) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, data)
        with zipfile.ZipFile(temp, "w") as archive:
            index = []
            import hashlib
            for source, destination, secret in plan.files:
                data = source.read_bytes()
                if len(data) > MAX_FILE or (not secret and not public_content(data)):
                    fail("Bundle source changed or contains a potential credential; output aborted.")
                put(archive, destination, data)
                index.append({"path": destination, "sha256": hashlib.sha256(data).hexdigest(), "private": secret})
            for name in ("sync-suite.py", "requirements.txt", "README.md"):
                put(archive, name, (HERE / name).read_bytes())
            put(archive, "manifest.yaml", (json.dumps(plan.manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
            put(archive, "values.server.example.json", (json.dumps(plan.values, indent=2) + "\n").encode("utf-8"))
            put(archive, "bundle-index.json", (json.dumps({"version": VERSION, "files": index}, indent=2) + "\n").encode("utf-8"))
        with temp.open("r+b") as stream:
            stream.flush()
            os.fsync(stream.fileno())
        # No replacement of an existing archive, including a concurrent writer.
        os.link(temp, plan.output)
        return {**plan.summary(), "status": "packaged"}
    except SuiteError:
        raise
    except Exception:
        fail("Bundle creation failed (contents suppressed).")
    finally:
        temp.unlink(missing_ok=True)
        for directory in reversed(created):
            try:
                directory.rmdir()
            except OSError:
                pass


def parser():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--version", action="version", version=VERSION)
    p.add_argument("--target", required=True, choices=["claude", "codex", "hermes", "pi", "server", "workbuddy", "dsh"])
    p.add_argument("--manifest", type=Path, default=HERE / "manifest.yaml")
    p.add_argument("--values", type=Path)
    p.add_argument("--config", type=Path, help="Explicit client configuration path")
    p.add_argument("--skills-dir", type=Path)
    p.add_argument("--profile", type=Path, help="Explicitly selected client configuration directory")
    p.add_argument("--skill", action="append", default=[], metavar="NAME", help="Select one bundled skill; repeat per skill")
    p.add_argument("--mcp", action="append", default=[], metavar="NAME", help="Select one bundled MCP; repeat per MCP")
    p.add_argument("--all-components", action="store_true", help="Explicitly select every component within --only scope")
    lifecycle = p.add_mutually_exclusive_group()
    lifecycle.add_argument("--runtime-dir", type=Path, help="Copy public runtime into an immutable stable directory")
    lifecycle.add_argument("--portable-reference", action="store_true", help="Explicitly retain dependency on this extracted portable package")
    p.add_argument("--plan-id", help="Apply only the exact plan fingerprint returned by a previous preview")
    p.add_argument("--only", choices=["all", "skills", "mcp"], default="all")
    p.add_argument("--replace", action="append", default=[], metavar="ENTRY", help="Explicitly replace this manifest entry; repeat per entry")
    p.add_argument("--link-mode", choices=["symlink", "junction"], default="symlink")
    p.add_argument("--pi-package", type=Path, help="Installed native Pi package directory used to verify its MCP schema")
    p.add_argument("--dry-run", action="store_true", help="Validate and preview entirely in memory; zero filesystem writes")
    p.add_argument("--output", type=Path, help="New server zip path (never overwritten)")
    p.add_argument("--include-secrets", action="store_true", help="Include ONLY explicitly declared private paths; archive is private, not encrypted")
    return p


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8")
            except (OSError, ValueError):
                pass
    args = parser().parse_args(argv)
    try:
        raw = validate_manifest(read_json(args.manifest))
        values = load_values(args.values)
        if args.target == "server":
            if (args.output is None or args.config or args.skills_dir or args.replace or args.only != "all"
                    or args.profile or args.skill or args.mcp or args.all_components
                    or args.runtime_dir or args.portable_reference or args.plan_id):
                fail("Server packaging requires --output and cannot combine install-only options.")
            plan = build_bundle_plan(raw, values, args.output, args.include_secrets)
            result = {**plan.summary(), "status": "dry-run"} if args.dry_run else write_bundle(plan)
        else:
            if args.output or args.include_secrets:
                fail("--output and --include-secrets apply only to --target server.")
            if args.all_components and (args.skill or args.mcp):
                fail("--all-components 不能与 --skill 或 --mcp 混用。")
            if not (args.all_components or args.skill or args.mcp):
                fail("请用 --skill 或 --mcp 明确选择组件；全量选择须显式使用 --all-components。")
            if args.skill or args.mcp:
                skill_names = {item["name"] for item in raw.get("skills", [])}
                if set(args.skill) - skill_names or set(args.mcp) - set(raw.get("mcp_servers", {})):
                    fail("所选组件不在包清单内；未写入。")
                if (args.only == "skills" and args.mcp) or (args.only == "mcp" and args.skill):
                    fail("组件选择与 --only 范围不一致。")
                raw = copy.deepcopy(raw)
                raw["skills"] = [item for item in raw.get("skills", []) if item["name"] in args.skill]
                raw["mcp_servers"] = {name: cfg for name, cfg in raw.get("mcp_servers", {}).items() if name in args.mcp}
            if args.profile:
                if args.config or args.skills_dir:
                    fail("--profile 不能与独立的 --config 或 --skills-dir 混用。")
                from client_adapters import profile_paths
                paths = profile_paths(args.target, args.profile)
                args.config, args.skills_dir = paths["config"], paths["skills"]
                if args.config is None or args.skills_dir is None:
                    fail("该客户端的配置写入格式未核实；仅支持只读盘点。")
                if args.target == "codex" and args.only != "mcp" and raw.get("skills"):
                    fail("Codex 用户技能目录为共享范围，不能隔离到所选配置实例；请单独确认共享技能目标，未写入。")
            elif not (args.config or args.skills_dir):
                fail("客户端配置实例未确认；请明确 --profile 或目标配置路径。")
            runtime = None
            runtime_root = None
            if args.runtime_dir:
                from runtime_support import plan_runtime
                runtime = plan_runtime(HERE, args.runtime_dir)
                runtime_root = Path(runtime["root"])
            plan = build_install_plan(raw, values, args.target, config=args.config, skills_dir=args.skills_dir,
                                      only=args.only, replacements=args.replace, pi_package=args.pi_package,
                                      runtime_root=runtime_root, profile=args.profile,
                                      runtime_files=runtime["files"] if runtime else None)
            from client_adapters import skill_digest
            observed = []
            for change in plan.links:
                digest = skill_digest(change.destination) if change.action == "unchanged" else None
                observed.append({"destination": str(change.destination), "source": str(change.source),
                                 "action": change.action, "original": change.original, "content": digest})
            packaged_skills = {item["name"]: skill_digest(resolve_path(render(item["source"], values), HERE))
                               for item in raw.get("skills", []) if args.only != "mcp"}
            mcp_resources = {}
            if args.only != "skills":
                for cfg in render(raw.get("mcp_servers", {}), values).values():
                    for argument in [cfg["command"], *cfg.get("args", [])]:
                        path = Path(argument)
                        if path.is_absolute() and path.is_file():
                            if path.stat().st_size > MAX_FILE:
                                fail("MCP 运行文件超过可核验上限；未写入。")
                            mcp_resources[str(path)] = hashlib.sha256(path.read_bytes()).hexdigest()
            identity = {"summary": plan.summary(), "config_before": hashlib.sha256(plan.before or b"").hexdigest(),
                        "config_exists": plan.before is not None, "config_after": hashlib.sha256(plan.after or b"").hexdigest(),
                        "links": observed, "package_skills": packaged_skills, "link_mode": args.link_mode,
                        "mcp_resources": mcp_resources,
                        "runtime": runtime, "portable_reference": args.portable_reference}
            plan_id = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
            lifecycle_summary = {"mode": "stable_copy", "root": runtime["root"], "fingerprint": runtime["fingerprint"]} if runtime else {
                "mode": "portable_reference" if args.portable_reference else "unconfirmed", "root": str(HERE),
                "warning": "移动或删除此便携目录会令持续依赖失效。"}
            if args.dry_run:
                result = {**plan.summary(), "status": "dry-run", "plan_id": plan_id,
                          "profile": str(args.profile.resolve()) if args.profile else None,
                          "runtime": lifecycle_summary, "confirmation_group": "components",
                          "active_verification": "not_run"}
            else:
                if not args.runtime_dir and not args.portable_reference:
                    fail("请先明确稳定运行目录 --runtime-dir 或便携目录依赖 --portable-reference，再预览。")
                if not args.plan_id or args.plan_id != plan_id:
                    fail("预览与当前状态不一致或尚未确认，请重新预览并使用 --plan-id。")
                runtime_result = None
                if runtime:
                    from runtime_support import install_runtime
                    runtime_result = install_runtime(runtime)
                result = {**apply_install(plan, args.link_mode), "plan_id": plan_id,
                          "runtime": {**lifecycle_summary, **(runtime_result or {})},
                          "active_verification": "not_run", "reload": "required_or_unknown"}
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except SuiteError as error:
        print("ERROR: " + str(error), file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("ERROR: Interrupted; inspect private backups before retrying.", file=sys.stderr)
        return 130
    except Exception:
        print("ERROR: Operation failed; details suppressed to protect configuration contents.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
