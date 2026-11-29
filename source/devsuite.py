#!/usr/bin/env python3
"""Memorable command-line entry point for the portable development suite."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
PROJECT_TOOL = HERE / "project" / "project-memory.py"
SYNC_TOOL = HERE / "sync-suite.py"
INVENTORY_TOOL = HERE / "client_adapters.py"
CLIENTS = ("claude", "codex", "pi", "hermes")
ALL_CLIENTS = (*CLIENTS, "dsh", "workbuddy", "zcode")
DEFAULT_LINK_MODE = "junction" if sys.platform == "win32" else "symlink"


def project_path(value: str | None) -> str:
    return str(Path(value or Path.cwd()).expanduser().resolve())


def run_tool(script: Path, args: list[str]) -> int:
    return subprocess.run([sys.executable, "-B", str(script), *args], cwd=HERE).returncode


def preview_then_apply(script: Path, args: list[str], *, dry_run: bool = False) -> int:
    preview_args = [*args, "--dry-run"] if dry_run else args
    result = subprocess.run(
        [sys.executable, "-B", str(script), *preview_args], cwd=HERE,
        capture_output=True, text=True, encoding="utf-8",
    )
    if result.stdout:
        print(result.stdout, end="", flush=True)
    if result.stderr:
        print(result.stderr, end="", file=sys.stderr, flush=True)
    if result.returncode:
        return result.returncode
    try:
        plan_id = json.loads(result.stdout)["plan_id"]
    except (ValueError, KeyError, TypeError):
        print("预览没有有效的变更指纹，已停止写入。", file=sys.stderr)
        return 2
    if not isinstance(plan_id, str) or not plan_id:
        print("预览没有有效的变更指纹，已停止写入。", file=sys.stderr)
        return 2
    try:
        confirmed = input("\n请核对预览。确认写入以上范围？输入 y 确认：").strip().lower() == "y"
    except EOFError:
        confirmed = False
    if not confirmed:
        print("已取消，未执行写入。")
        return 0
    apply_args = [*args, "--plan-id", plan_id]
    if not dry_run:
        apply_args.append("--apply")
    return run_tool(script, apply_args)


def add_lifecycle_options(command: argparse.ArgumentParser) -> None:
    mode = command.add_mutually_exclusive_group()
    mode.add_argument("--runtime-dir", help="持久运行文件的稳定安装目录")
    mode.add_argument("--portable-reference", action="store_true", help="明确引用当前便携包；移动或删除后会失效")


def lifecycle_args(args) -> list[str]:
    if args.runtime_dir:
        return ["--runtime-dir", project_path(args.runtime_dir)]
    return ["--portable-reference"] if args.portable_reference else []


def parser() -> argparse.ArgumentParser:
    cli = argparse.ArgumentParser(prog="devsuite", description="开发便携包总入口。")
    commands = cli.add_subparsers(dest="action")
    for name in ("status", "context", "prepare", "tasks", "evidence"):
        command = commands.add_parser(name, help={"status": "查看项目状态", "context": "输出项目摘要", "prepare": "补齐项目文件",
                                                  "tasks": "只读列出任务，不自动接续", "evidence": "只读查看验证历史及适用条件"}[name])
        command.add_argument("--project", help="项目目录；省略时使用当前目录")
        if name == "prepare":
            command.add_argument("--apply", action="store_true", help="确认后写入")
            command.add_argument("--review", help="有来源的资料映射和候选补丁 JSON")
            command.add_argument("--plan-id", help="预览返回的变更指纹")
    inventory = commands.add_parser("inventory", help="盘点选定客户端配置中的组件（只读）")
    inventory.add_argument("--client", choices=ALL_CLIENTS)
    inventory.add_argument("--profile", help="选定客户端配置目录；DSH 须为 DSH 主目录下的 profiles/<name>；省略时仅展示候选")
    inventory.add_argument("--project", help="需要检查覆盖关系的项目目录")
    inventory.add_argument("--dsh-runtime", help="只读检查的 DSH 已安装运行目录；不启动 DSH 或 MCP")
    inventory.add_argument("--dsh-preset", help="明确观察的 DSH 预设 ID；仅静态盘点，不证明当前会话活动")
    inventory.add_argument("--skill", action="append", default=[])
    inventory.add_argument("--mcp", action="append", default=[])
    for name in ("enroll", "disable"):
        command = commands.add_parser(name, help="登记客户端项目入口" if name == "enroll" else "仅停用选定客户端配置与项目的接入")
        command.add_argument("--project", help="项目目录；省略时使用当前目录")
        command.add_argument("--client", choices=CLIENTS, required=True)
        command.add_argument("--profile", required=True, help="明确选择的客户端配置目录")
        command.add_argument("--apply", action="store_true", help="确认后写入")
        command.add_argument("--plan-id", help="预览返回的变更指纹")
        if name == "enroll":
            add_lifecycle_options(command)
            command.add_argument("--migrate-legacy", action="store_true", help="明确核对并迁移所选旧登记")
    hermes = commands.add_parser("launch-hermes", help="只读项目资料并启动一个 Hermes 子进程")
    hermes.add_argument("--project", help="项目目录；省略时使用当前目录")
    hermes.add_argument("--profile", required=True, help="明确选择的 Hermes 配置目录")
    hermes.add_argument("--prepare-only", action="store_true", help="兼容旧参数：只显示读取结果，不创建资料或启动")
    skills = commands.add_parser("skills", help="预览或补齐明确选定的技能")
    skills.add_argument("--target", choices=CLIENTS, required=True)
    skills.add_argument("--skill", action="append", required=True, help="只处理选定技能；可重复")
    skills.add_argument("--profile", required=True, help="选定客户端的明确配置目录")
    skills.add_argument("--apply", action="store_true", help="确认后安装；默认只预览")
    skills.add_argument("--link-mode", choices=("symlink", "junction"), default=DEFAULT_LINK_MODE)
    skills.add_argument("--plan-id", help="预览返回的变更指纹")
    add_lifecycle_options(skills)
    for name in ("task-update", "verify"):
        command = commands.add_parser(name, help="预览或更新指定任务" if name == "task-update" else "校验本地运行文件与钩子，另行保存证据")
        command.add_argument("--project", help="项目目录；省略时使用当前目录")
        command.add_argument("--apply", action="store_true", help="确认后写入选定记录")
        command.add_argument("--plan-id", help="预览返回的变更指纹")
        if name == "task-update":
            command.add_argument("--record", required=True, help="包含任务身份、期望版本和本次更新的 JSON")
        else:
            command.add_argument("--client", choices=CLIENTS, required=True)
            command.add_argument("--profile", required=True, help="明确选择的客户端配置目录")
    commands.add_parser("about", help="说明便携包用途")
    return cli


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8")
            except (OSError, ValueError):
                pass
    args = parser().parse_args()
    if not args.action:
        return menu()
    if args.action == "about":
        print("开发便携包：项目说明、任务清单、工作记忆、验证规矩和六项基础技能。")
        print("高频入口：devsuite status、devsuite context、devsuite prepare。")
        print("先预览；确认写入时携带 --apply 和预览返回的 --plan-id。")
        return 0
    if args.action == "inventory":
        forwarded = ["--client", args.client] if args.client else []
        for name in ("profile", "project"):
            if getattr(args, name):
                forwarded += ["--" + name, project_path(getattr(args, name))]
        if args.dsh_runtime:
            forwarded += ["--dsh-runtime", project_path(args.dsh_runtime)]
        if args.dsh_preset is not None:
            forwarded += ["--dsh-preset", args.dsh_preset]
        for name in ("skill", "mcp"):
            for value in getattr(args, name):
                forwarded += ["--" + name, value]
        return run_tool(INVENTORY_TOOL, forwarded)
    if args.action in {"status", "context", "prepare", "enroll", "disable", "launch-hermes",
                       "tasks", "task-update", "verify", "evidence"}:
        forwarded = [args.action, "--project", project_path(args.project)]
        if args.action in {"prepare", "enroll", "disable", "task-update", "verify"}:
            if args.apply:
                forwarded.append("--apply")
            if args.plan_id:
                forwarded += ["--plan-id", args.plan_id]
        if args.action == "prepare" and args.review:
            forwarded += ["--review", project_path(args.review)]
        if args.action in {"enroll", "disable", "verify"}:
            forwarded += ["--client", args.client, "--profile", project_path(args.profile)]
        if args.action == "enroll":
            forwarded += lifecycle_args(args)
            if args.migrate_legacy:
                forwarded.append("--migrate-legacy")
        if args.action == "launch-hermes":
            forwarded += ["--profile", project_path(args.profile)]
        if args.action == "launch-hermes" and args.prepare_only:
            forwarded.append("--prepare-only")
        if args.action == "task-update":
            forwarded += ["--record", project_path(args.record)]
        return run_tool(PROJECT_TOOL, forwarded)
    forwarded = ["--target", args.target, "--only", "skills", "--profile", project_path(args.profile)]
    for skill in args.skill:
        forwarded += ["--skill", skill]
    forwarded += lifecycle_args(args)
    if args.plan_id:
        forwarded += ["--plan-id", args.plan_id]
    if args.link_mode:
        forwarded += ["--link-mode", args.link_mode]
    if not args.apply:
        forwarded.append("--dry-run")
    return run_tool(SYNC_TOOL, forwarded)


def choose_client(*, all_clients: bool = False) -> str | None:
    choices = ALL_CLIENTS if all_clients else CLIENTS
    labels = {"claude": "Claude Code", "codex": "Codex", "pi": "Pi", "hermes": "Hermes",
              "dsh": "DSH", "workbuddy": "WorkBuddy", "zcode": "ZCode"}
    print("\n" + "\n".join(f"{index}. {labels[client]}" for index, client in enumerate(choices, 1)))
    selected = input("选择客户端：").strip()
    return next((client for index, client in enumerate(choices, 1) if str(index) == selected), None)


def choose_profile(client: str | None = None) -> list[str] | None:
    prompt = ("DSH 配置实例目录（应为 DSH 主目录下的 profiles/<name>；回车列出候选）："
              if client == "dsh" else "本次客户端配置目录（须明确选择；回车取消）：")
    value = input(prompt).strip()
    if not value:
        if client == "dsh":
            return []
        print("已取消，未选择客户端配置。")
        return None
    return ["--profile", project_path(value)]


def choose_runtime() -> list[str] | None:
    value = input("稳定运行目录（输入 portable 引用当前便携包；回车取消）：").strip()
    if not value:
        print("已取消，未选择运行文件位置。")
        return None
    if value.lower() == "portable":
        print("已选择引用当前便携包；移动或删除本包后接入会失效。")
        return ["--portable-reference"]
    return ["--runtime-dir", project_path(value)]


def pause_menu() -> None:
    try:
        input("\n操作结束。按回车关闭窗口……")
    except EOFError:
        pass


def menu() -> int:
    print("\n=== 开发便携包 ===")
    print("不用记命令，按数字选择：\n")
    print("1. 查看这个项目的进度")
    print("2. 读取项目记忆摘要")
    print("3. 给项目补齐基础文件")
    print("4. 接入一个 AI 客户端")
    print("5. 选择并补齐技能")
    print("6. 快速检查哪些模块已经存在")
    print("7. 停用一个客户端配置的项目接入")
    print("0. 退出")
    choice = input("\n请输入数字：").strip()
    if choice == "0":
        return 0
    if choice == "6":
        client = choose_client(all_clients=True)
        if not client:
            print("没有识别这个选择。")
            return 1
        profile = choose_profile(client)
        if profile is None:
            return 0
        if not profile:
            return run_tool(INVENTORY_TOOL, ["--client", client])
        forwarded = ["--client", client, *profile]
        if client == "dsh":
            preset = input("DSH 预设 ID（可选；回车仅检查宿主配置并列出候选）：").strip()
            if preset:
                forwarded += ["--dsh-preset", preset]
        project = input("项目目录（可选；回车仅检查客户端配置）：").strip()
        if project:
            forwarded += ["--project", project_path(project)]
        return run_tool(INVENTORY_TOOL, forwarded)
    if choice == "5":
        client = choose_client()
        if not client:
            print("没有识别这个选择。")
            return 1
        profile = choose_profile()
        if profile is None:
            return 0
        manifest = json.loads((HERE / "manifest.yaml").read_text(encoding="utf-8"))
        names = [item["name"] for item in manifest.get("skills", [])]
        print("\n可选技能：" + ", ".join(names))
        selected = list(dict.fromkeys(input("填写本次所选技能名（逗号或空格分隔；回车取消）：").replace(",", " ").split()))
        if not selected:
            print("已取消，未选择组件。")
            return 0
        if any(name not in names for name in selected):
            print("包含包内不存在的技能，未执行写入。", file=sys.stderr)
            return 2
        runtime = choose_runtime()
        if runtime is None:
            return 0
        forwarded = ["--target", client, "--only", "skills", "--link-mode", DEFAULT_LINK_MODE, *profile, *runtime]
        for name in selected:
            forwarded += ["--skill", name]
        code = preview_then_apply(SYNC_TOOL, forwarded, dry_run=True)
        pause_menu()
        return code
    if choice not in {"1", "2", "3", "4", "7"}:
        print("没有识别这个选择。")
        return 1
    project = input("项目目录（直接回车使用当前目录）：").strip() or str(Path.cwd())
    if choice == "1":
        code = run_tool(PROJECT_TOOL, ["status", "--project", project_path(project)])
    elif choice == "2":
        code = run_tool(PROJECT_TOOL, ["context", "--project", project_path(project)])
    elif choice == "3":
        code = preview_then_apply(PROJECT_TOOL, ["prepare", "--project", project_path(project)])
    else:
        client = choose_client()
        if not client:
            print("没有识别这个选择。")
            return 1
        profile = choose_profile()
        if profile is None:
            return 0
        action = "enroll" if choice == "4" else "disable"
        forwarded = [action, "--project", project_path(project), "--client", client, *profile]
        if choice == "4":
            runtime = choose_runtime()
            if runtime is None:
                return 0
            forwarded += runtime
        code = preview_then_apply(PROJECT_TOOL, forwarded)
    pause_menu()
    return code


if __name__ == "__main__":
    raise SystemExit(main())
