"""Generate project-local SessionStart configs for the portable suite."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shlex
from typing import Callable


CONFIG_PATHS = {
    "claude": ".claude/settings.local.json",
    "codex": ".codex/hooks.json",
    "pi": ".pi/extensions/suite-project-memory.ts",
}
EVENT = "SessionStart"
STATUS_MESSAGE = "Agent Suite: 读取项目记忆"
TIMEOUT_SECONDS = 10


def _path_argument(path: Path) -> str:
    value = str(path)
    if not path.is_absolute() or any(ord(char) < 32 for char in value):
        raise ValueError("钩子路径必须是无控制字符的绝对路径。")
    return value


def _unique_fields(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("JSON 存在重复字段。")
        result[key] = value
    return result


def _invalid_constant(_value: str) -> None:
    raise ValueError("JSON 数值必须是有限值。")


def _read_json(existing: bytes | None, path: str) -> dict:
    if existing is None:
        return {}
    try:
        config = json.loads(
            existing.decode("utf-8-sig"),
            object_pairs_hook=_unique_fields,
            parse_constant=_invalid_constant,
        )
    except (ValueError, RecursionError) as exc:
        raise ValueError(f"项目钩子配置不是有效的 UTF-8 JSON。{path}") from exc
    if not isinstance(config, dict):
        raise ValueError(f"项目钩子配置必须是 JSON 对象。{path}")
    return config


def _windows_command(argv: list[str]) -> str:
    # Codex 0.170 appends the declaration to cmd.exe /C with an outer quote pair.
    # Quoted arguments survive cmd metacharacters except for variable expansion.
    if any(any(char in value for char in '"%!') for value in argv):
        raise ValueError("Codex 原生 Windows 钩子的路径不能含有双引号、% 或 !。")
    return ' '.join(f'"{value}"' for value in argv)


def _command_handler(target: str, argv: list[str]) -> dict:
    handler = {"type": "command", "timeout": TIMEOUT_SECONDS, "statusMessage": STATUS_MESSAGE}
    if target == "claude":
        handler.update(command=argv[0], args=argv[1:])
    else:
        # Codex's release schema takes a shell string and has a Windows override.
        handler["command"] = shlex.join(argv)
        if os.name == "nt":
            handler["commandWindows"] = _windows_command(argv)
    return handler


def _suite_handler(handler: dict, expected: dict, target: str, script: str) -> bool:
    if handler.get("type") != "command":
        return False
    args = handler.get("args")
    if isinstance(args, list) and script in args and "hook" in args and "--project" in args:
        return True
    if target != "codex":
        return False
    for key in ("command", "commandWindows", "command_windows"):
        command = handler.get(key)
        if not isinstance(command, str):
            continue
        if key in expected and command == expected[key]:
            return True
        if (handler.get("statusMessage") == STATUS_MESSAGE and "project-memory.py" in command
                and "hook" in command and "--client" in command and "--project" in command):
            return True
    return False


def _activation_json(target: str, argv: list[str], existing: bytes | None, path: str) -> bytes:
    config = _read_json(existing, path)
    if target == "codex" and set(config) - {"hooks", "description"}:
        raise ValueError(f"Codex 项目钩子文件含未知的顶层字段。{path}")
    if target == "codex" and config.get("description") is not None and not isinstance(config["description"], str):
        raise ValueError(f"Codex 项目钩子文件的 description 必须是字符串。{path}")

    hooks = config.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        raise ValueError(f"hooks 必须是 JSON 对象。{path}")
    expected = _command_handler(target, argv)
    for event, groups in hooks.items():
        if not isinstance(groups, list):
            raise ValueError(f"钩子事件必须是数组。{path}")
        for group in groups:
            if not isinstance(group, dict) or not isinstance(group.get("hooks"), list):
                raise ValueError(f"钩子分组必须包含 hooks 数组。{path}")
            for handler in group["hooks"]:
                if not isinstance(handler, dict):
                    raise ValueError(f"钩子处理器必须是 JSON 对象。{path}")
                if not _suite_handler(handler, expected, target, argv[1]):
                    continue
                expected_event = event == EVENT
                if event == EVENT and handler == expected:
                    return existing
                if not expected_event:
                    raise ValueError(f"Agent Suite 钩子已登记到意外的事件。请核对现有项。{path}")
                raise ValueError(f"项目已有冲突或过期的 Agent Suite 钩子。请核对现有项。{path}")

    # Preserve unrelated registrations and append a dedicated hook group.
    hooks.setdefault(EVENT, []).append({"hooks": [expected]})
    try:
        return (json.dumps(config, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")
    except (ValueError, RecursionError) as exc:
        raise ValueError(f"项目钩子配置含无法保留的 JSON 值。{path}") from exc


_PI_EXTENSION = '''// Agent Suite project memory extension
import { spawnSync } from "node:child_process";
import { realpathSync } from "node:fs";
import { dirname, isAbsolute } from "node:path";

const PROJECT = __PROJECT__;
const INTERPRETER = __INTERPRETER__;
const ARGUMENTS = __ARGUMENTS__;
const TIMEOUT_MS = __TIMEOUT_MS__;
const SECTION = "suite_project_memory";

function actualDirectory(directory: string): string | undefined {
  if (typeof directory !== "string" || !isAbsolute(directory)) return;
  try {
    return realpathSync.native(directory);
  } catch {
    return;
  }
}

function belongsToProject(directory: string, root: string): boolean {
  for (let ancestor = directory; ; ancestor = dirname(ancestor)) {
    if (ancestor === root) return true;
    if (dirname(ancestor) === ancestor) return false;
  }
}

export default function suiteProjectMemory(pi: import("@earendil-works/pi-coding-agent").ExtensionAPI) {
  let active: { directory: string; context: string } | undefined;

  pi.on("session_start", (_event, ctx) => {
    active = undefined;
    const root = actualDirectory(PROJECT);
    const directory = actualDirectory(ctx.cwd);
    if (!root || !directory || !belongsToProject(directory, root)) return;

    try {
      const result = spawnSync(INTERPRETER, ARGUMENTS, {
        cwd: directory,
        input: JSON.stringify({ hook_event_name: "SessionStart", cwd: ctx.cwd }) + "\\n",
        encoding: "utf8",
        shell: false,
        windowsHide: true,
        timeout: TIMEOUT_MS,
        maxBuffer: 32 * 1024,
      });
      if (result.error || result.status !== 0) return;
      const response = JSON.parse(result.stdout);
      if (typeof response?.context !== "string" || response.context.length === 0) return;
      if (Buffer.byteLength(response.context, "utf8") > 8 * 1024) return;
      // Keep the pointer inside its own structured prompt section.
      const context = response.context.replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;");
      active = { directory, context };
    } catch {
      // The session remains available if the local initializer fails.
    }
  });

  pi.on("before_agent_start", (event, ctx) => {
    const sections = event.systemPromptOptions?.sections;
    if (!sections) return;
    delete sections[SECTION];
    if (!active) return;
    if (actualDirectory(ctx.cwd) !== active.directory ||
        actualDirectory(event.systemPromptOptions.cwd) !== active.directory) {
      active = undefined;
      return;
    }
    if (event.messageType === "user") sections[SECTION] = active.context;
  });

  pi.on("session_shutdown", () => { active = undefined; });
}
'''


def _pi_extension(argv: list[str]) -> bytes:
    substitutions = {
        "PROJECT": json.dumps(argv[-1]),
        "INTERPRETER": json.dumps(argv[0]),
        "ARGUMENTS": json.dumps(argv[1:]),
        "TIMEOUT_MS": str(TIMEOUT_SECONDS * 1000),
    }
    return re.sub(r"__(PROJECT|INTERPRETER|ARGUMENTS|TIMEOUT_MS)__", lambda m: substitutions[m[1]], _PI_EXTENSION).encode("utf-8")


def activation_files(
    target: str,
    interpreter: Path,
    script: Path,
    root: Path,
    read_existing: Callable[[str], bytes | None],
    *, profile: Path | None = None,
) -> dict[str, bytes]:
    """Return complete UTF-8 candidates. The caller owns all filesystem writes."""
    try:
        path = CONFIG_PATHS[target]
    except (KeyError, TypeError) as exc:
        raise ValueError("项目本地钩子支持 claude、codex 和 pi。") from exc
    argv = [
        _path_argument(interpreter), _path_argument(script), "hook",
        "--client", target,
    ]
    if profile is not None:
        argv += ['--profile', _path_argument(profile)]
    argv += ['--project', _path_argument(root)]
    existing = read_existing(path)
    if target == "pi":
        candidate = _pi_extension(argv)
        if existing is not None and existing != candidate:
            raise ValueError(f"项目已有不同的 Pi 扩展文件。请核对现有内容。{path}")
        return {path: candidate}
    return {path: _activation_json(target, argv, existing, path)}
