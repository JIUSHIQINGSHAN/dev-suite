"""Read-only, explicitly scoped component observations for agent clients.

An adapter describes inspected configuration, not the state of a live session.
No command, plugin, MCP server or project code is executed by this module.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import sys

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
MAX_FILE = 512 * 1024
SKIP = {".git", "__pycache__", "node_modules", ".venv", ".pytest_cache"}


# project-init (https://github.com/JIUSHIQINGSHAN/project-init) has a verbatim copy of
# Adapter, ADAPTERS, default_profile, profile_paths and instance_id in source/client_paths.py.
# Neither repository's tests can see the other copy: change both together.
@dataclass(frozen=True)
class Adapter:
    config_name: str | None
    kind: str | None
    key: str | None
    skills: bool
    project_config: str | None = None
    component_write: bool = False


ADAPTERS = {
    "claude": Adapter(".claude.json", "json", "mcpServers", True, ".mcp.json", True),
    "codex": Adapter("config.toml", "toml", "mcp_servers", True, ".codex/config.toml", True),
    "hermes": Adapter("config.yaml", "yaml", "mcp_servers", True, None, True),
    "pi": Adapter("mcp.json", "json", "mcpServers", True, None, True),
    "dsh": Adapter(None, None, None, True),
    "workbuddy": Adapter(None, None, None, False),
    "zcode": Adapter(None, None, None, False),
}


def default_profile(client: str) -> Path:
    home = Path(os.environ.get("USERPROFILE") or Path.home())
    options = {
        "claude": ("CLAUDE_CONFIG_DIR", home / ".claude"),
        "codex": ("CODEX_HOME", home / ".codex"),
        "hermes": ("HERMES_HOME", Path(os.environ["LOCALAPPDATA"]) / "hermes"
                   if os.name == "nt" and "LOCALAPPDATA" in os.environ else home / ".hermes"),
        "pi": ("PI_CODING_AGENT_DIR", home / ".pi" / "agent"),
        "dsh": ("DSH_HOME", home / ".dsh"),
        "workbuddy": ("WORKBUDDY_PROFILE_DIR", home / ".workbuddy"),
        "zcode": ("ZCODE_PROFILE_DIR", home / ".zcode"),
    }
    variable, fallback = options[client]
    return Path(os.environ.get(variable) or fallback).expanduser().resolve()


def profile_paths(client: str, profile: Path) -> dict:
    adapter = ADAPTERS[client]
    profile = profile.expanduser().resolve()
    config = profile / adapter.config_name if adapter.config_name else None
    # Claude's default user MCP file sits beside its default settings directory.
    home = Path(os.environ.get("USERPROFILE") or Path.home()).resolve()
    if client == "claude" and profile == home / ".claude":
        config = home / ".claude.json"
    skills = profile / "skills" if adapter.skills else None
    if client == "codex":
        skills = home / ".agents" / "skills"
    return {"config": config, "skills": skills,
            "kind": adapter.kind, "key": adapter.key}


def instance_id(client: str, profile: Path) -> str:
    normalized = os.path.normcase(str(profile.expanduser().resolve()))
    return client + ":" + hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:20]


def _sync():
    name = "_suite_sync_readonly"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, HERE / "sync-suite.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]


def _read(path: Path) -> bytes:
    with path.open("rb") as stream:
        data = stream.read(MAX_FILE + 1)
    if len(data) > MAX_FILE:
        raise ValueError("文件超过读取上限")
    return data


def skill_digest(root: Path) -> str:
    """Hash a bounded skill and support files; nested independent skills excluded."""
    digest = hashlib.sha256()
    base = root.resolve(strict=True)
    pending = [root]
    seen = set()
    count = total = 0
    while pending:
        folder = pending.pop()
        resolved = folder.resolve(strict=True)
        if resolved in seen or not resolved.is_relative_to(base):
            raise ValueError("技能支持目录存在循环或越界链接")
        seen.add(resolved)
        for child in sorted(folder.iterdir(), key=lambda p: p.name.casefold()):
            if child.name.casefold() in SKIP or _sync().sensitive_filename(child.name):
                continue
            if child.is_dir():
                if (child / "SKILL.md").is_file():
                    continue
                pending.append(child)
            elif child.is_file():
                if not child.resolve().is_relative_to(base):
                    raise ValueError("技能支持文件越界")
                data = _read(child)
                count += 1
                total += len(data)
                if count > 4096 or total > 16 * 1024 * 1024:
                    raise ValueError("技能超过盘点上限")
                digest.update(child.relative_to(root).as_posix().encode("utf-8") + b"\0")
                digest.update(hashlib.sha256(data).digest())
            else:
                raise ValueError("技能含非普通文件")
    return digest.hexdigest()


def scan_skills(root: Path, names: set[str]) -> tuple[dict[str, list[Path]], dict[str, list[Path]], list[str]]:
    found = {name: [] for name in names}
    incomplete = {name: [] for name in names}
    issues = []
    stack = [(root, 0)]
    visited = set()
    count = 0
    while stack:
        folder, depth = stack.pop()
        try:
            if not folder.exists():
                if folder.is_symlink():
                    issues.append(str(folder))
                continue
            identity = os.path.normcase(str(folder.resolve(strict=True)))
            if identity in visited:
                continue
            visited.add(identity)
            for child in sorted(folder.iterdir(), key=lambda p: p.name.casefold()):
                count += 1
                if count > 8192:
                    issues.append(str(root))
                    return found, incomplete, issues
                if child.name.casefold() in SKIP:
                    continue
                if not child.is_dir():
                    if child.name in names:
                        incomplete[child.name].append(child)
                    continue
                entry = child / "SKILL.md"
                if child.name in names:
                    if entry.is_file():
                        text = _read(entry).decode("utf-8-sig")
                        declared = re.search(r"^name:\s*[\"']?([A-Za-z0-9_-]+)[\"']?\s*$", text, re.M)
                        if text.strip() and (not declared or declared[1] == child.name):
                            found[child.name].append(child)
                        else:
                            incomplete[child.name].append(child)
                    else:
                        incomplete[child.name].append(child)
                if depth < 5 and not child.is_symlink():
                    stack.append((child, depth + 1))
                elif not entry.is_file():
                    issues.append(str(child))
        except (OSError, UnicodeError, ValueError):
            issues.append(str(folder))
    return found, incomplete, issues


def _native_skills(profile: Path, names: set[str]) -> tuple[dict[str, list[Path]], list[str]]:
    result = {name: [] for name in names}
    issues = []
    settings = profile / "settings.json"
    if not settings.exists():
        return result, issues
    try:
        cfg = _sync().parse_config(_read(settings), "json")
        enabled = cfg.get("enabledPlugins", {})
        if not isinstance(enabled, dict):
            raise ValueError("插件配置无效")
        active = {key for key, value in enabled.items() if value is True}
        if not active:
            return result, issues
        registry = _sync().parse_config(_read(profile / "plugins" / "installed_plugins.json"), "json")
        entries = registry.get("plugins", {})
        for identifier in active:
            installs = entries.get(identifier, []) if isinstance(entries, dict) else []
            if isinstance(installs, dict):
                installs = [installs]
            verified = False
            for entry in installs if isinstance(installs, list) else []:
                if not isinstance(entry, dict) or not isinstance(entry.get("installPath"), str):
                    continue
                root = Path(entry["installPath"]).expanduser().resolve(strict=True)
                metadata = _sync().parse_config(_read(root / ".claude-plugin" / "plugin.json"), "json")
                if metadata.get("name") != identifier.partition("@")[0]:
                    continue
                directories = metadata.get("skills")
                if not isinstance(directories, list):
                    continue
                verified = True
                for relative in directories:
                    if not isinstance(relative, str):
                        raise ValueError("插件技能声明无效")
                    directory = (root / relative).resolve(strict=True)
                    if not directory.is_relative_to(root):
                        raise ValueError("插件技能越界")
                    document = _read(directory / "SKILL.md").decode("utf-8-sig")
                    match = re.search(r"^name:\s*[\"']?([A-Za-z0-9_-]+)[\"']?\s*$", document, re.M)
                    if match and match[1] in names:
                        result[match[1]].append(directory)
            if not verified:
                issues.append("已启用的原生插件安装来源未核实")
    except (OSError, UnicodeError, ValueError, _sync().SuiteError):
        issues.append("原生插件覆盖范围未核实")
    return result, issues


def _claude_controls(profile: Path, project: Path | None) -> tuple[dict[str, str], list[dict]]:
    controls = {}
    evidence = []
    paths = [profile / "settings.json"]
    if project:
        paths.extend([project / ".claude" / "settings.json", project / ".claude" / "settings.local.json"])
    for path in paths:
        try:
            data = _read(path)
            cfg = _sync().parse_config(data, "json")
            disabled = cfg.get("disabledMcpjsonServers", [])
            if not isinstance(disabled, list) or any(not isinstance(name, str) for name in disabled):
                raise ValueError("禁用声明无效")
            for name in disabled:
                controls[name] = str(path)
            evidence.append({"kind": "mcp_controls", "path": str(path), "state": "parsed",
                             "fingerprint": hashlib.sha256(data).hexdigest()})
        except FileNotFoundError:
            continue
        except (OSError, UnicodeError, ValueError, _sync().SuiteError):
            evidence.append({"kind": "mcp_controls", "path": str(path), "state": "unreadable_or_invalid"})
    return controls, evidence


def inventory(client: str | None, profile: Path | None, project: Path | None = None,
              skills: list[str] | None = None, mcp: list[str] | None = None,
              dsh_runtime: Path | None = None, dsh_preset: str | None = None) -> dict:
    if (dsh_runtime is not None or dsh_preset is not None) and client != "dsh":
        raise ValueError("DSH 运行时和预设选项只用于 DSH 盘点")
    if client == "dsh" and profile is None:
        from dsh_observer import candidates
        return candidates()
    if client is None or profile is None:
        selected = [client] if client else list(ADAPTERS)
        candidates = []
        for name in selected:
            if name == "dsh":
                from dsh_observer import candidates as dsh_candidates
                candidates.extend(dsh_candidates()["candidates"])
            else:
                candidates.append({"client": name, "profile": str(default_profile(name)), "confirmed": False})
        return {"status": "target_unconfirmed", "read_only": True,
                "candidates": candidates}
    adapter = ADAPTERS[client]
    profile = profile.expanduser().resolve()
    project = project.expanduser().resolve() if project else None
    paths = profile_paths(client, profile)
    manifest = _sync().validate_manifest(_sync().read_json(HERE / "manifest.yaml"))
    packaged = {item["name"]: item for item in manifest.get("skills", [])}
    chosen_skills = set(packaged if skills is None else skills)
    chosen_mcp = set(manifest.get("mcp_servers", {}) if mcp is None else mcp)
    if chosen_skills - set(packaged) or chosen_mcp - set(manifest.get("mcp_servers", {})):
        raise ValueError("所选组件不在包清单内")
    if client == "dsh":
        from dsh_observer import inventory as dsh_inventory
        return dsh_inventory(profile, project, chosen_skills, chosen_mcp, HERE, skill_digest,
                             dsh_runtime, dsh_preset)
    result = {"status": "observed", "read_only": True,
              "target": {"client": client, "profile": str(profile),
                         "instance_id": instance_id(client, profile),
                         "project": str(project) if project else None},
              "capabilities": {"skill_inventory": adapter.skills, "mcp_inventory": adapter.kind is not None,
                               "component_write": adapter.component_write,
                               "skill_write": adapter.component_write and client != "codex",
                               "mcp_write": adapter.component_write,
                               "live_session_verification": False},
              "coverage": {"checked": [], "uncovered": ["宿主信任、当前会话加载和业务调用未检查"]},
              "skills": [], "mcp": []}
    skill_root = paths["skills"]
    found = {name: [] for name in chosen_skills}
    incomplete = {name: [] for name in chosen_skills}
    issues = []
    if skill_root is not None:
        found, incomplete, issues = scan_skills(skill_root, chosen_skills)
        result["coverage"]["checked"].append({"kind": "user_skills", "path": str(skill_root), "max_depth": 5})
        if client == "codex":
            result["coverage"]["checked"][-1]["scope"] = "shared_user_skills"
            result["coverage"]["uncovered"].append("用户技能目录在配置实例之间共享；不能按单配置实例写入")
            legacy, legacy_incomplete, legacy_issues = scan_skills(profile / "skills", chosen_skills)
            for name, roots in legacy.items():
                found[name].extend(roots)
                incomplete[name].extend(legacy_incomplete[name])
            issues.extend(legacy_issues)
            result["coverage"]["checked"].append({"kind": "profile_skill_candidates", "path": str(profile / "skills"),
                                                  "scope": "profile", "discovery": "version_dependent", "max_depth": 5})
        if client == "claude":
            native, native_issues = _native_skills(profile, chosen_skills)
            for name, roots in native.items():
                found[name].extend(roots)
            issues.extend(native_issues)
        else:
            result["coverage"]["uncovered"].append("原生插件未纳入本适配器的确定性覆盖")
    else:
        issues.append("该客户端技能发现规则未核实")
    result["coverage"]["uncovered"].extend(issues)
    for name in sorted(chosen_skills):
        observations = []
        package_root = HERE / "skills" / name
        try:
            expected_hash = skill_digest(package_root)
        except (OSError, ValueError):
            expected_hash = None
        for directory in found[name]:
            try:
                digest = skill_digest(directory)
                identity = "same_content" if expected_hash and digest == expected_hash else "conflict" if expected_hash else "unknown"
            except (OSError, ValueError):
                digest, identity = None, "unknown"
            observations.append({"path": str(directory), "identity": identity, "fingerprint": digest})
        identities = {entry["identity"] for entry in observations}
        identity = ("conflict" if "conflict" in identities or len(identities) > 1 else next(iter(identities), "unknown"))
        presence = ("found" if observations else "incomplete" if incomplete[name] else
                    "unknown" if issues else "not_found_in_checked_scope")
        result["skills"].append({"name": name, "presence": presence, "identity": identity,
                                 "observations": observations, "incomplete_paths": list(map(str, incomplete[name])),
                                 "version": "unknown", "discovered_by_client": "unknown", "loaded": "unknown",
                                 "verified": "not_run", "compatibility": "not_verified"})
    layers = []
    config = paths["config"]
    if config is not None:
        candidates = [("profile", config)]
        if project and adapter.project_config:
            candidates.append(("project", project / adapter.project_config))
        for scope, path in candidates:
            evidence = {"scope": scope, "path": str(path), "state": "absent", "fingerprint": None}
            try:
                raw = _read(path)
                cfg = _sync().parse_config(raw, adapter.kind)
                servers = cfg.get(adapter.key, {})
                if not isinstance(servers, dict):
                    raise ValueError("MCP声明无效")
                evidence.update(state="parsed", fingerprint=hashlib.sha256(raw).hexdigest())
                layers.append((evidence, servers))
            except FileNotFoundError:
                layers.append((evidence, {}))
            except (OSError, UnicodeError, ValueError, _sync().SuiteError):
                evidence["state"] = "unreadable_or_invalid"
                layers.append((evidence, None))
            result["coverage"]["checked"].append(evidence)
    controls, control_evidence = _claude_controls(profile, project) if client == "claude" else ({}, [])
    result["coverage"]["checked"].extend(control_evidence)
    for name in sorted(chosen_mcp):
        observations = []
        malformed = config is None or any(item["state"] == "unreadable_or_invalid" for item in control_evidence)
        for evidence, servers in layers:
            if servers is None:
                malformed = True
            elif name in servers:
                item = servers[name]
                valid = isinstance(item, dict)
                flags_valid = valid and all(key not in item or type(item[key]) is bool for key in ("disabled", "enabled"))
                enabled = (False if flags_valid and (item.get("disabled") is True or item.get("enabled") is False
                                                     or (evidence["scope"] == "project" and name in controls)) else
                           True if flags_valid else "unknown")
                observations.append({"source": evidence["path"], "scope": evidence["scope"],
                                     "configured": valid, "enabled": enabled,
                                     "declaration_fingerprint": hashlib.sha256(json.dumps(item, sort_keys=True).encode()).hexdigest()})
                malformed |= not valid
        configured = bool(observations) and any(item["configured"] for item in observations)
        enabled = observations[-1]["enabled"] if observations else "unknown"
        effective = "unknown" if malformed or len(observations) > 1 else "declared_only"
        result["mcp"].append({"name": name, "presence": "configured" if configured else "unknown" if malformed else "not_found_in_checked_scope",
                              "configured": configured, "enabled": enabled, "effective": effective,
                              "loaded": "unknown", "verified": "not_run", "identity": "unknown",
                              "disabled_by": controls.get(name), "observations": observations})
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description="选定客户端配置的组件盘点；只读、不联网、不启动组件。")
    parser.add_argument("--client", choices=ADAPTERS)
    parser.add_argument("--profile", type=Path)
    parser.add_argument("--project", type=Path)
    parser.add_argument("--dsh-runtime", type=Path, help="只读检查已安装的 DSH 运行时目录；不启动或安装")
    parser.add_argument("--dsh-preset", help="显式观察 DSH 预设 ID；不证明当前会话正在使用它")
    parser.add_argument("--skill", action="append")
    parser.add_argument("--mcp", action="append")
    args = parser.parse_args()
    try:
        data = inventory(args.client, args.profile, args.project, args.skill, args.mcp,
                         args.dsh_runtime, args.dsh_preset)
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0
    except (OSError, ValueError, KeyError):
        print("无法安全盘点所选配置；未启动组件或写入文件。", file=sys.stderr)
        return 2


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    raise SystemExit(main())
