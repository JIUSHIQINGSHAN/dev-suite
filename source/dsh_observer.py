"""Bounded, static DSH observations; never import plugins or start the harness."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys

sys.dont_write_bytecode = True
MAX_FILE = 512 * 1024
MAX_FILES = 2048
MAX_TOTAL = 16 * 1024 * 1024
MAX_ITEMS = 4096
MAX_DEPTH = 20
SKILL_NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*\Z")
PACKAGE_NAME = re.compile(r"(?:@[A-Za-z0-9_.-]+/)?[A-Za-z0-9_.-]+\Z")
SERVER_NAME = re.compile(r"[A-Za-z0-9_-]{1,32}\Z")
JS_TAG = "tag:yaml.org,2002:js"
CORE_TAG = "tag:yaml.org,2002:"
SKILL_PLUGIN = "@deepseek-ai/dsh-skill-filesystem"
MCP_PLUGIN = "@deepseek-ai/dsh-mcp-client"
INSTRUCTION_PLUGIN = "@deepseek-ai/dsh-agent-instructions"
PRESET_PLUGIN = "@deepseek-ai/dsh-agent-preset"
PRESET_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}\Z")


class _Invalid(ValueError):
    pass


class _Dynamic:
    """An expression whose contents must never be evaluated or returned."""


UNKNOWN = _Dynamic()


def _yaml(text: str):
    """Compose inert nodes, reject foreign tags, aliases with cycles and duplicate keys."""
    try:
        import yaml
        from yaml.nodes import MappingNode, ScalarNode, SequenceNode
    except ImportError as error:
        raise _Invalid() from error

    class JsonSchemaLoader(yaml.SafeLoader):
        pass

    JsonSchemaLoader.yaml_implicit_resolvers = {
        key: [(tag, pattern) for tag, pattern in values
              if tag not in (CORE_TAG + "bool", CORE_TAG + "timestamp", CORE_TAG + "merge")]
        for key, values in yaml.SafeLoader.yaml_implicit_resolvers.items()
    }
    JsonSchemaLoader.add_implicit_resolver(
        CORE_TAG + "bool", re.compile(r"^(?:true|True|TRUE|false|False|FALSE)$"), list("tTfF"))
    try:
        root = yaml.compose(text, Loader=JsonSchemaLoader)
        count = 0

        def convert(node, active: set[int], depth: int):
            nonlocal count
            count += 1
            if count > MAX_ITEMS * 4 or depth > MAX_DEPTH or id(node) in active:
                raise _Invalid()
            if node.tag == JS_TAG and isinstance(node, ScalarNode):
                return UNKNOWN
            if not node.tag.startswith(CORE_TAG):
                raise _Invalid()
            kind = node.tag[len(CORE_TAG):]
            if isinstance(node, ScalarNode):
                if kind == "str":
                    return node.value
                if kind == "null":
                    return None
                if kind == "bool" and node.value.lower() in ("true", "false"):
                    return node.value.lower() == "true"
                if kind in ("int", "float"):
                    value = node.value.replace("_", "")
                    try:
                        return int(value, 0) if kind == "int" and value.startswith(("0x", "0o", "0b")) else float(value) if kind == "float" else int(value)
                    except ValueError as error:
                        raise _Invalid() from error
                raise _Invalid()
            active = active | {id(node)}
            if isinstance(node, SequenceNode) and kind == "seq":
                return [convert(child, active, depth + 1) for child in node.value]
            if isinstance(node, MappingNode) and kind == "map":
                result = {}
                for key, value in node.value:
                    if not isinstance(key, ScalarNode) or key.tag != CORE_TAG + "str" or key.value in result:
                        raise _Invalid()
                    result[key.value] = convert(value, active, depth + 1)
                return result
            raise _Invalid()

        return None if root is None else convert(root, set(), 0)
    except (yaml.YAMLError, RecursionError, OverflowError) as error:
        raise _Invalid() from error


def _user_home() -> Path:
    return Path(os.environ.get("USERPROFILE") or Path.home()).resolve()


def _path(value, cwd: Path | None = None) -> Path:
    if not isinstance(value, str) or not value or len(value) > 4096 or any(
            token in value for token in ("\0", "\n", "\r", "${", "://")):
        raise _Invalid()
    if value == "~" or value.startswith(("~/", "~\\")):
        value = str(_user_home()) + value[1:]
    result = Path(value)
    if not result.is_absolute():
        if cwd is None:
            raise _Invalid()
        result = cwd / result
    try:
        return result.resolve()
    except (OSError, RuntimeError) as error:
        raise _Invalid() from error


def dsh_home() -> Path:
    value = os.environ.get("DSH_HOME", "")
    return _path(value, Path.cwd()) if value.strip() else _user_home() / ".dsh"


def _agents_home() -> Path:
    value = os.environ.get("DSH_AGENTS_HOME", "")
    return _path(value, Path.cwd()) if value.strip() else _user_home() / ".agents"


def candidates(home: Path | None = None) -> dict:
    result = {"status": "target_unconfirmed", "read_only": True, "candidates": []}
    try:
        root = (home or dsh_home()) / "profiles"
        children = sorted(root.iterdir(), key=lambda item: item.name.casefold())
        if len(children) > MAX_ITEMS:
            raise _Invalid()
        for child in children:
            if child.name.casefold() != "node_modules" and child.is_dir():
                result["candidates"].append({"client": "dsh", "profile": str(child.resolve()), "confirmed": False})
    except FileNotFoundError:
        pass
    except (OSError, ValueError, RuntimeError):
        result["coverage"] = {"uncovered": ["DSH 配置候选目录无法完整读取"]}
    return result


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise _Invalid()
        result[key] = value
    return result


def _sensitive(path: Path) -> bool:
    name = path.name.casefold()
    return (name == ".env" or name.startswith(".env.")
            or name.endswith((".conf", ".key", ".pem", ".p12", ".pfx"))
            or any(part in name for part in ("credential", "secret", "auth.json", "token.json")))


def _skill_hash(root: Path, digest):
    """Preflight aliases before handing public support files to the shared hasher."""
    base = root.resolve(strict=True)
    pending = [root]
    seen = set()
    count = 0
    while pending:
        folder = pending.pop()
        resolved = folder.resolve(strict=True)
        if resolved in seen or not resolved.is_relative_to(base):
            raise _Invalid()
        seen.add(resolved)
        for child in folder.iterdir():
            count += 1
            if count > MAX_ITEMS:
                raise _Invalid()
            if child.name.casefold() in {".git", "__pycache__", "node_modules", ".venv", ".pytest_cache"} or _sensitive(child):
                continue
            target = child.resolve(strict=True)
            if _sensitive(target) or not target.is_relative_to(base):
                raise _Invalid()
            if child.is_dir() and not (child / "SKILL.md").is_file():
                pending.append(child)
    return digest(root)


def _declaration_hash(config):
    def inert(value):
        if isinstance(value, _Dynamic):
            return {"__unresolved_expression__": True}
        if isinstance(value, dict):
            return {key: inert(item) for key, item in value.items()}
        if isinstance(value, list):
            return [inert(item) for item in value]
        return value
    return hashlib.sha256(json.dumps(inert(config), sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest()


class _Reader:
    def __init__(self, report):
        self.report = report
        self.count = self.total = 0

    def issue(self, message):
        values = self.report["coverage"]["uncovered"]
        if message not in values:
            values.append(message)

    def read(self, path: Path) -> bytes:
        self.count += 1
        if self.count > MAX_FILES or self.total > MAX_TOTAL:
            raise _Invalid()
        if _sensitive(path) or _sensitive(path.resolve(strict=True)):
            raise _Invalid()
        info = path.stat()
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_FILE:
            raise _Invalid()
        with path.open("rb") as stream:
            raw = stream.read(MAX_FILE + 1)
        self.total += len(raw)
        if len(raw) > MAX_FILE or self.total > MAX_TOTAL:
            raise _Invalid()
        return raw

    def document(self, path: Path, kind: str, optional=False):
        evidence = {"kind": kind, "path": str(path), "state": "absent", "fingerprint": None}
        try:
            raw = self.read(path)
            text = raw.decode("utf-8-sig")
            result = json.loads(text, object_pairs_hook=_unique) if path.suffix == ".json" else _yaml(text)
            evidence.update(state="parsed", fingerprint=hashlib.sha256(raw).hexdigest())
        except FileNotFoundError:
            if not optional:
                self.issue("所选 DSH 的配置来源缺失，静态组合不完整")
            result = UNKNOWN
        except (OSError, ValueError, UnicodeError, RecursionError, RuntimeError):
            evidence["state"] = "unreadable_or_invalid"
            self.issue("DSH 配置不可读、无效或超过只读盘点上限")
            result = UNKNOWN
        self.report["coverage"]["checked"].append(evidence)
        return result


def _runtime_root(explicit: Path | None) -> Path | None:
    if explicit is not None:
        return explicit.resolve()
    shim = shutil.which("dsh")
    if not shim:
        return None
    root = Path(shim).resolve().parent / "node_modules" / "@deepseek-ai" / "dsh"
    return root if (root / "package.json").is_file() else None


def _package(name: str, runtime: Path | None, profile: Path) -> Path | None:
    if not PACKAGE_NAME.fullmatch(name) or name in (".", ".."):
        return None
    for anchor in ([runtime] if runtime else []) + [profile]:
        for folder in (anchor, *anchor.parents):
            if folder.name == "node_modules":
                continue
            candidate = folder / "node_modules" / name
            if (candidate / "package.json").is_file():
                return candidate
    return None


def _safe_name(value, pattern=PACKAGE_NAME):
    return value if isinstance(value, str) and len(value) <= 256 and pattern.fullmatch(value) else None


class _Composition:
    def __init__(self, reader):
        self.reader = reader
        self.rows = []
        self.healthy = True
        self.count = 0

    def fail(self):
        self.healthy = False
        self.reader.issue("DSH 的配置组合含无法静态确定的条目或覆盖")

    def walk(self, rows=None, inherited=True, depth=0, disabled_source=None):
        if depth > MAX_DEPTH:
            self.fail()
            return
        for row in self.rows if rows is None else rows:
            own_enabled = _enabled(row.get("disabled"))
            enabled = _combine(inherited, own_enabled)
            source = row.get("_disabled_source") if own_enabled is not True else disabled_source
            row["_effective_disabled_source"] = source
            yield row, enabled
            if row.get("group") is True or row.get("name") == "cordis:group":
                children = row.get("config", [])
                if isinstance(children, list) and all(isinstance(item, dict) for item in children):
                    yield from self.walk(children, enabled, depth + 1, source)
                else:
                    self.fail()

    def entries(self, values, source, depth=0):
        if not isinstance(values, list) or depth > MAX_DEPTH:
            raise _Invalid()
        result = []
        for value in values:
            self.count += 1
            if not isinstance(value, dict) or self.count > MAX_ITEMS or not isinstance(value.get("name"), str):
                raise _Invalid()
            row = {**value, "_source": str(source), "_disabled_source": str(source) if "disabled" in value else None}
            if row.get("group") is True or row.get("name") == "cordis:group":
                row["config"] = self.entries(row.get("config", []), source, depth + 1)
            result.append(row)
        return result

    def patch_file(self, path, optional=False):
        patches = self.reader.document(path, "cordis_patch", optional)
        if isinstance(patches, _Dynamic):
            if not optional or path.exists():
                self.fail()
            return
        if not isinstance(patches, list):
            self.fail()
            return
        for patch in patches:
            try:
                if not isinstance(patch, dict):
                    raise _Invalid()
                identifier = patch.get("id")
                matches = [row for row, _ in self.walk() if identifier is not None and row.get("id") == identifier]
                if "insert" in patch:
                    entries = self.entries(patch["insert"], path)
                    if identifier is None:
                        self.rows.extend(entries)
                    elif len(matches) == 1 and matches[0].get("group") is True:
                        matches[0].setdefault("config", []).extend(entries)
                    else:
                        raise _Invalid()
                else:
                    if not isinstance(identifier, str) or len(matches) != 1:
                        raise _Invalid()
                    target = matches[0]
                    if patch.get("name") and patch["name"] != target.get("name"):
                        raise _Invalid()
                    for key in ("config", "disabled", "group", "inject", "isolate", "intercept"):
                        if key in patch:
                            target[key] = patch[key]
                    if "disabled" in patch:
                        target["_disabled_source"] = str(path)
                    if "config" in patch:
                        target["_source"] = str(path)
                        if target.get("group") is True or target.get("name") == "cordis:group":
                            target["config"] = self.entries(target["config"], path)
            except (ValueError, TypeError, RecursionError, AttributeError):
                self.fail()


def _enabled(disabled):
    if isinstance(disabled, _Dynamic):
        return "unknown"
    if disabled is None or disabled is False or disabled == 0 or disabled == "":
        return True
    return False


def _combine(left, right):
    return False if left is False or right is False else "unknown" if "unknown" in (left, right) else True


def _project_root(project: Path, markers=None) -> Path:
    for folder in (project, *project.parents):
        if any((folder / name).exists() for name in (markers if markers is not None else [".git"])):
            return folder
    return project


def _state(path: Path) -> str:
    try:
        return "present" if path.is_file() else "absent"
    except (OSError, RuntimeError):
        return "unknown"


def _roots(config, project, home, agents, enabled, reader):
    roots = []
    complete = True
    defaults = config.get("includeDefaultRoots", True)
    if type(defaults) is not bool:
        reader.issue("技能默认根开关需要运行时求值，根目录范围未知")
        return roots, False
    if defaults and project is not None:
        root = _project_root(project)
        roots.extend([(root / ".dsh" / "skills", "project-dsh", 100),
                      (root / ".agents" / "skills", "project-agents", 200)])
    elif defaults:
        reader.issue("未提供调用项目，项目技能与相对路径未检查")
        complete = False
    custom = config.get("customSkillDirs", [])
    if not isinstance(custom, list):
        reader.issue("自定义技能根目录声明无法静态确定")
        complete = False
        custom = []
    if len(custom) > MAX_ITEMS:
        reader.issue("自定义技能根目录超过只读盘点上限")
        complete = False
    for value in custom[:MAX_ITEMS]:
        try:
            roots.append((_path(value, project), "custom", 300))
        except (ValueError, OSError):
            reader.issue("相对或动态技能根需要明确调用目录，未猜测解析")
            complete = False
    if defaults:
        for value, fallback, source, rank in ((config.get("dshHome"), home, "user-dsh", 400),
                                              (config.get("agentsHome"), agents, "user-agents", 500)):
            try:
                root = fallback if value is None else _path(value, project)
                roots.append((root / "skills", source, rank))
            except (ValueError, OSError):
                reader.issue("用户技能根目录需要运行时解析")
                complete = False
    bundled = config.get("bundledSkillDir", os.environ.get("DSH_BUNDLED_SKILL_DIR") if defaults else None)
    if bundled is not None:
        try:
            roots.append((_path(bundled, project), "bundled", 600))
        except (ValueError, OSError):
            reader.issue("随包技能根目录无法静态确定")
            complete = False
    return [{"path": str(path), "source": source, "rank": rank, "enabled": enabled,
             "state": "static_root", "max_depth": 1, "discovery_complete": complete} for path, source, rank in roots], complete


def _invocation(value):
    if type(value) is bool:
        return value
    if type(value) is int and value in (0, 1):
        return bool(value)
    if isinstance(value, str) and value.lower() in ("true", "yes", "on", "1", "false", "no", "off", "0"):
        return value.lower() in ("true", "yes", "on", "1")
    raise _Invalid()


def _frontmatter(raw: bytes):
    text = raw.decode("utf-8-sig")
    lines = text.splitlines()
    if not lines or lines[0] != "---":
        raise _Invalid()
    end = next((index for index in range(1, len(lines)) if lines[index] == "---"), None)
    if end is None:
        raise _Invalid()
    data = _yaml("\n".join(lines[1:end]))
    if not isinstance(data, dict) or not _safe_name(data.get("name"), SKILL_NAME) or not isinstance(data.get("description"), str) or not data["description"]:
        raise _Invalid()
    if any(key in data for key in ("disableModelInvocation", "modelInvocable", "userInvocable")):
        raise _Invalid()
    return data["name"], not _invocation(data.get("disable-model-invocation", False)), _invocation(data.get("user-invocable", True))


def _scan(root, selected, found, incomplete, reader):
    path = Path(root["path"])
    if root["enabled"] is not True:
        return
    try:
        children = sorted(path.iterdir(), key=lambda child: child.name.casefold())
        if len(children) > MAX_ITEMS:
            raise _Invalid()
        for child in children:
            if root["source"] == "user-dsh" and child.name == ".system":
                continue
            directory = child.is_dir()
            file = child / "SKILL.md" if directory else child if child.is_file() and child.name.endswith(".md") else None
            if file is None:
                continue
            try:
                name, model, user = _frontmatter(reader.read(file))
                if name in selected:
                    found[name].append({"path": str(child), "source": root["source"], "rank": root["rank"],
                                        "model_invocable": model, "user_invocable": user, "_directory": directory})
            except FileNotFoundError:
                if child.name in selected:
                    incomplete[child.name].append(str(child))
            except (ValueError, OSError, UnicodeError, RuntimeError):
                root["discovery_complete"] = False
                reader.issue("部分技能条目不可读、元数据无效或超过盘点上限")
                if child.name in selected or child.stem in selected:
                    incomplete[child.name if child.name in selected else child.stem].append(str(child))
    except FileNotFoundError:
        root["state"] = "absent"
    except (OSError, ValueError, RuntimeError):
        root["state"] = "unreadable_or_incomplete"
        root["discovery_complete"] = False
        reader.issue("技能根目录未能完整读取")


def _instructions(config, project, home, agents, enabled, reader):
    paths = [home / "AGENTS.md", agents / "AGENTS.md"]
    if project is not None:
        markers = config.get("projectRootMarkers", [".git"])
        names = config.get("instructionFileCandidates", ["AGENTS.md", "CLAUDE.md"])
        local = config.get("localInstructionFileCandidates", ["AGENTS.local.md", "CLAUDE.local.md"])
        valid = lambda values: isinstance(values, list) and len(values) <= 128 and all(
            isinstance(value, str) and value not in ("", ".", "..") and not any(c in value for c in ("/", "\\", "\0", "\n", "\r")) for value in values)
        if not all(valid(values) for values in (markers, names, local)):
            reader.issue("项目规则候选配置无法静态确定")
        else:
            root = _project_root(project, markers)
            folders = []
            current = project
            while True:
                folders.append(current)
                if current == root or current.parent == current:
                    break
                current = current.parent
            paths.extend(folder / name for folder in reversed(folders) for name in names + local)
    return [{"path": str(path), "state": _state(path), "enabled": enabled,
             "loaded": "unknown", "content_read": False} for path in dict.fromkeys(paths)]


def inventory(profile: Path, project: Path | None, skills: set, mcp: set,
              package_root: Path, digest, runtime: Path | None = None, preset: str | None = None) -> dict:
    profile = profile.resolve()
    project = project.resolve() if project is not None else None
    if (profile / "profiles").is_dir() and not (profile / "package.json").is_file():
        return candidates(profile)
    environment_home = os.environ.get("DSH_HOME", "")
    home = dsh_home() if environment_home.strip() or profile.parent.name.casefold() != "profiles" else profile.parent.parent
    agents = _agents_home()
    identity = hashlib.sha256(os.path.normcase(str(profile)).encode("utf-8")).hexdigest()[:20]
    result = {"status": "observed", "read_only": True,
              "target": {"client": "dsh", "profile": str(profile), "instance_id": "dsh:" + identity,
                         "project": str(project) if project else None},
              "capabilities": {"skill_inventory": True, "mcp_inventory": True, "component_write": False,
                               "skill_write": False, "mcp_write": False, "live_session_verification": False},
              "coverage": {"checked": [], "uncovered": [
                  "静态文件观察不能确认宿主信任、当前会话加载或业务调用",
                  "CLI 临时覆盖、插件版本兼容、动态服务与运行时技能提供方未验证"]},
              "skills": [], "mcp": [],
              "dsh": {"home": str(home), "home_source": "environment" if environment_home.strip() else
                      "profile_parent_inferred" if profile.parent.name.casefold() == "profiles" else "default",
                      "agents_home": str(agents), "runtime": {"state": "unknown", "version": "unknown", "active": "unknown"},
                      "bundles": [], "plugins": [], "mcp_names": [], "skill_roots": [], "instruction_candidates": [],
                      "preset_candidates": [], "selected_preset": None, "preset_active": "unknown"}}
    reader = _Reader(result)
    runtime = _runtime_root(runtime)
    if runtime is not None:
        meta = reader.document(runtime / "package.json", "runtime_manifest")
        if isinstance(meta, dict) and meta.get("name") == "@deepseek-ai/dsh":
            version = meta.get("version")
            result["dsh"]["runtime"].update(path=str(runtime), state="static_candidate",
                version=version if isinstance(version, str) and re.fullmatch(r"[0-9][A-Za-z0-9.+-]{0,80}", version) else "unknown")
        else:
            runtime = None
    else:
        reader.issue("未定位到安装运行时，组合包来源可能不完整")
    composition = _Composition(reader)
    manifest = reader.document(profile / "package.json", "profile_manifest")
    try:
        bundles = manifest.get("dsh", {}).get("profile", {}).get("bundles", [])
        if not isinstance(bundles, list) or len(bundles) > 256 or any(not _safe_name(name) for name in bundles):
            raise _Invalid()
    except (ValueError, AttributeError):
        bundles = []
        composition.fail()
    for name in bundles:
        folder = _package(name, runtime, profile)
        summary = {"name": name, "state": "unknown"}
        result["dsh"]["bundles"].append(summary)
        if folder is None:
            composition.fail()
            continue
        summary["path"] = str(folder)
        meta = reader.document(folder / "package.json", "bundle_manifest")
        try:
            bundle = meta["dsh"]["bundle"]
            paths = bundle["patch"]
            paths = [paths] if isinstance(paths, str) else paths
            if not isinstance(paths, list) or len(paths) > 128 or any(not isinstance(path, str) for path in paths):
                raise _Invalid()
            platforms = bundle.get("platforms")
            platform = "win32" if os.name == "nt" else "darwin" if sys.platform == "darwin" else "linux"
            if platforms is not None and (not isinstance(platforms, list) or not platforms or not all(isinstance(value, str) for value in platforms)):
                raise _Invalid()
            if platforms is not None and platform not in platforms:
                summary["state"] = "platform_not_admitted_or_unknown"
                reader.issue("部分组合包的平台准入未满足或未验证")
                continue
            for relative in paths:
                path = _path(relative, folder)
                if not path.is_relative_to(folder.resolve()):
                    raise _Invalid()
                composition.patch_file(path)
            summary["state"] = "static_patches_read"
        except (KeyError, TypeError, ValueError):
            composition.fail()
    composition.patch_file(profile / "cordis.patch.yml", optional=True)
    if home != profile:
        composition.patch_file(home / "cordis.patch.yml", optional=True)
    host_rows = list(composition.walk())
    preset_rows = []
    registered_presets = []
    for row, enabled in host_rows:
        config = row.get("config")
        if row.get("name") != PRESET_PLUGIN:
            continue
        if not isinstance(config, dict) or not _safe_name(config.get("id"), PRESET_ID):
            reader.issue("存在无法静态确定名称的智能体预设声明")
            continue
        identifier = config["id"]
        valid = isinstance(config.get("plugins"), list)
        result["dsh"]["preset_candidates"].append({"id": identifier, "enabled": enabled,
            "source": row.get("_source"), "state": "static_declaration" if valid else "unresolved_plugins",
            "active": "unknown"})
        registered_presets.append((identifier, row, enabled, valid))
    if preset is not None:
        if not _safe_name(preset, PRESET_ID):
            raise ValueError("智能体预设名称无效")
        result["dsh"]["requested_preset"] = preset
        matches = [item for item in registered_presets if item[0] == preset]
        if len(matches) == 1 and matches[0][2] is True and matches[0][3]:
            _, row, enabled, _ = matches[0]
            selected = _Composition(reader)
            try:
                selected.rows = selected.entries(row["config"]["plugins"], row["_source"])
                preset_rows = list(selected.walk(inherited=enabled))
                if not selected.healthy:
                    composition.fail()
                result["dsh"]["selected_preset"] = preset
            except (ValueError, TypeError, RuntimeError):
                composition.fail()
                reader.issue("所选预设的插件树无效，未推断其组件可用性")
        else:
            reader.issue("所选预设缺失、重名、禁用或插件声明动态，未追加该预设的组件视图")
    roots = []
    roots_complete = True
    providers = 0
    all_mcp = []
    for row, enabled, scope in [(row, enabled, "host") for row, enabled in host_rows] + [
            (row, enabled, "selected_preset") for row, enabled in preset_rows]:
        name = _safe_name(row.get("name"))
        if row.get("name") in ("cordis:include", "@deepseek-ai/cordis-plugin-include"):
            reader.issue("嵌套 include 未展开，其插件和覆盖范围未知")
            composition.fail()
        if scope == "selected_preset" and row.get("name") == PRESET_PLUGIN:
            reader.issue("所选预设中的嵌套预设未展开")
            composition.fail()
        if name is None:
            continue
        result["dsh"]["plugins"].append({"name": name, "enabled": enabled, "source": row.get("_source"),
                                       "scope": scope, "disabled_by": row.get("_effective_disabled_source"), "loaded": "unknown"})
        config = row.get("config", {})
        if name == SKILL_PLUGIN:
            providers += 1
            if enabled == "unknown":
                roots_complete = False
            if isinstance(config, dict):
                provider_roots, provider_complete = _roots(config, project, home, agents, enabled, reader)
                if enabled is not False:
                    roots_complete = roots_complete and provider_complete
                for root in provider_roots:
                    root.update(provider=name, provider_source=row.get("_source"), provider_scope=scope,
                                disabled_by=row.get("_effective_disabled_source"))
                roots.extend(provider_roots)
            else:
                if enabled is not False:
                    roots_complete = False
                reader.issue("文件系统技能提供方的配置需要运行时求值")
        elif name == MCP_PLUGIN:
            if not isinstance(config, dict) or not _safe_name(config.get("serverName"), SERVER_NAME):
                reader.issue("存在无法静态确定名称或配置的 MCP 条目")
                continue
            server = config["serverName"]
            transport = config.get("transport")
            valid = transport == "stdio" and isinstance(config.get("command"), str) and bool(config["command"]) or transport == "streamable-http" and isinstance(config.get("url"), str) and bool(config["url"])
            all_mcp.append({"name": server, "source": row.get("_source"), "scope": scope,
                            "configured": bool(valid), "enabled": enabled,
                            "disabled_by": row.get("_effective_disabled_source"),
                            "declaration_fingerprint": _declaration_hash(config)})
        elif name == INSTRUCTION_PLUGIN:
            if isinstance(config, dict):
                budget = config.get("maxBytes")
                if not isinstance(budget, _Dynamic) and not (
                        type(budget) in (int, float) and 0 < budget <= sys.float_info.max):
                    enabled = False
                elif isinstance(budget, _Dynamic):
                    enabled = _combine(enabled, "unknown")
                instructions = _instructions(config, project, home, agents, enabled, reader)
                for item in instructions:
                    item["disabled_by"] = row.get("_effective_disabled_source")
                    item["scope"] = scope
                result["dsh"]["instruction_candidates"].extend(instructions)
            else:
                reader.issue("工作区规则提供方配置无法静态确定")
    result["dsh"]["mcp_names"] = sorted({item["name"] for item in all_mcp})
    result["dsh"]["mcp_declarations"] = all_mcp
    if not providers:
        reader.issue("未在已检查组合中证实文件系统技能提供方，未猜测默认技能可用")
    if any(root["enabled"] != True for root in roots):
        reader.issue("部分文件系统技能提供方已禁用或启用条件未知")
    found = {name: [] for name in skills}
    incomplete = {name: [] for name in skills}
    seen_roots = set()
    for root in roots:
        identity = (os.path.normcase(root["path"]), root["source"], str(root["enabled"]), root["provider_scope"])
        if identity in seen_roots:
            continue
        seen_roots.add(identity)
        result["dsh"]["skill_roots"].append(root)
        previous = {name: len(found[name]) for name in skills}
        _scan(root, skills, found, incomplete, reader)
        for name in skills:
            for item in found[name][previous[name]:]:
                item["scope"] = root["provider_scope"]
    static_complete = composition.healthy and roots_complete and all(
        root["discovery_complete"] for root in roots if root["enabled"] is True)
    for name in sorted(skills):
        observations = []
        try:
            expected = _skill_hash(package_root / "skills" / name, digest)
        except (OSError, ValueError, RuntimeError):
            expected = None
        winner = False
        seen = set()
        for item in sorted(found[name], key=lambda value: (value.get("scope") != "selected_preset", value["rank"])):
            try:
                key = (os.path.normcase(str(Path(item["path"]).resolve(strict=True))), item["source"], item.get("scope"))
            except (OSError, RuntimeError):
                key = (os.path.normcase(item["path"]), item["source"], item.get("scope"))
            if key in seen:
                continue
            seen.add(key)
            directory = item.pop("_directory")
            fingerprint = identity = None
            if directory:
                try:
                    fingerprint = _skill_hash(Path(item["path"]), digest)
                    identity = "same_content" if expected and fingerprint == expected else "conflict" if expected else "unknown"
                except (OSError, ValueError, RuntimeError):
                    pass
            item.update(identity=identity or "unknown", fingerprint=fingerprint, static_candidate=not winner and static_complete)
            winner = True
            observations.append(item)
        identities = {item["identity"] for item in observations}
        identity = "conflict" if "conflict" in identities or len(identities) > 1 else next(iter(identities), "unknown")
        result["skills"].append({"name": name, "presence": "found" if observations else "incomplete" if incomplete[name] else "unknown",
            "identity": identity, "observations": observations, "incomplete_paths": incomplete[name], "version": "unknown",
            "discovered_by_client": "unknown", "loaded": "unknown", "verified": "not_run", "compatibility": "not_verified"})
    for name in sorted(mcp):
        observations = [item for item in all_mcp if item["name"] == name]
        configured = any(item["configured"] for item in observations)
        enabled = observations[0]["enabled"] if len(observations) == 1 and composition.healthy else "unknown"
        result["mcp"].append({"name": name, "presence": "configured" if configured else "unknown",
            "configured": configured, "enabled": enabled, "effective": "declared_only" if len(observations) == 1 and composition.healthy else "unknown",
            "loaded": "unknown", "verified": "not_run", "identity": "unknown",
            "disabled_by": observations[0].get("disabled_by") if len(observations) == 1 else None, "observations": observations})
    return result
