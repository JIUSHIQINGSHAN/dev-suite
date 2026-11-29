"""Bounded document discovery and explicit, source-bound review proposals.

Discovery is a reading map, never a claim that project intent was understood.
"""
from __future__ import annotations

import difflib
import hashlib
import json
from pathlib import Path
import re
import stat


ROLES = ('overview', 'development', 'tasks', 'rules')
KNOWN = {
    'overview': ('docs/project/OVERVIEW.md', 'README.md', 'README.MD', 'readme.md'),
    'development': ('docs/project/DEVELOPMENT.md', 'CONTRIBUTING.md', 'DEVELOPMENT.md'),
    'tasks': ('docs/project/TASKS.md', 'TASKS.md', 'TODO.md'),
    'rules': ('AGENTS.md', 'AGENTS.override.md', 'CLAUDE.md', 'AGENTS.local.md', 'CLAUDE.local.md', 'HERMES.md', '.hermes.md',
              '.claude/CLAUDE.md', '.cursorrules'),
}
SKIP = {'.git', '.venv', 'venv', 'node_modules', '__pycache__', 'dist', 'build', '.scratch'}
MAX_DOCUMENT = 512 * 1024
MAX_CANDIDATES = 256


class DocumentError(ValueError):
    pass


def digest(raw: bytes | None) -> str | None:
    return hashlib.sha256(raw).hexdigest() if raw is not None else None


def unique_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise DocumentError('资料审阅 JSON 包含重复字段。')
        obj[key] = value
    return obj


def read_relative(root: Path, relative: str) -> bytes | None:
    if not isinstance(relative, str) or not relative or '\\' in relative:
        raise DocumentError('资料路径须为项目内的相对路径，使用 / 分隔。')
    path = Path(relative)
    if (path.is_absolute() or ':' in relative or
            any(p.casefold() in ('', '.', '..', '.git') or p.endswith(('.', ' '))
                for p in relative.split('/'))):
        raise DocumentError('资料路径不能越出选定项目。')
    current = root
    for index, part in enumerate(path.parts):
        current /= part
        try:
            info = current.lstat()
        except FileNotFoundError:
            return None
        if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
            raise DocumentError('资料路径经过链接，须明确真实来源后再操作。')
        if index < len(path.parts) - 1 and not stat.S_ISDIR(info.st_mode):
            raise DocumentError('资料父路径不是普通目录。')
        if index == len(path.parts) - 1 and (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1):
            raise DocumentError('资料路径不是单链接普通文件。')
    with current.open('rb') as stream:
        raw = stream.read(MAX_DOCUMENT + 1)
    if len(raw) > MAX_DOCUMENT:
        raise DocumentError('资料超过只读检查上限。')
    return raw


def discover(root: Path) -> dict:
    roles = {role: [] for role in ROLES}
    candidates, issues, hashes, states = [], [], {}, {}
    pending = [(root, 0)]
    while pending and len(candidates) < MAX_CANDIDATES:
        directory, depth = pending.pop()
        try:
            children = sorted(directory.iterdir(), key=lambda item: item.name.casefold())
        except OSError:
            issues.append({'path': directory.relative_to(root).as_posix(), 'reason': 'unreadable'})
            continue
        for child in children:
            if child.name.casefold() in SKIP:
                continue
            try:
                info = child.lstat()
                if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
                    if child.suffix.casefold() == '.md' or child.name in ('docs', '.claude', '.cursor'):
                        issues.append({'path': child.relative_to(root).as_posix(), 'reason': 'redirect_unconfirmed'})
                    continue
                if stat.S_ISDIR(info.st_mode):
                    if depth < 3:
                        pending.append((child, depth + 1))
                    else:
                        issues.append({'path': child.relative_to(root).as_posix(), 'reason': 'depth_limit_unchecked'})
                    continue
                if child.suffix.casefold() != '.md' and child.name != '.cursorrules':
                    continue
                relative = child.relative_to(root).as_posix()
                raw = read_relative(root, relative)
                text = raw.decode('utf-8-sig')
                hashes[relative] = digest(raw)
                candidates.append(relative)
                states[relative] = ('empty' if not text.strip() else 'skeleton' if
                                    re.search(r'待补充|待记录|待拆分', text) else 'unreviewed')
            except (OSError, UnicodeError, DocumentError):
                issues.append({'path': child.relative_to(root).as_posix(), 'reason': 'unreadable_or_invalid'})
            if len(candidates) >= MAX_CANDIDATES:
                issues.append({'reason': 'scan_limit', 'limit': MAX_CANDIDATES})
                break
    for role, names in KNOWN.items():
        roles[role] = [name for name in names if name in hashes]
    mapped = {name for names in roles.values() for name in names}
    return {'roles': roles, 'candidates': sorted(candidates), 'unassigned': sorted(set(candidates) - mapped),
            'source_hashes': hashes, 'file_states': states, 'issues': issues,
            'coverage': 'selected_project_markdown_depth_4_limit_256',
            'semantic_review': 'not_performed', 'context_state': 'unreviewed',
            'pending': ['业务目标、资料冲突和验收条件尚未由助手核实。'], 'conflicts': []}


def reviewed(root: Path, review_path: Path | None) -> tuple[dict, list[dict]]:
    result = discover(root)
    if review_path is None:
        return result, []
    if review_path.is_symlink() or not review_path.is_file():
        raise DocumentError('审阅文件须为普通本地 JSON 文件。')
    with review_path.open('rb') as stream:
        raw = stream.read(MAX_DOCUMENT + 1)
    if len(raw) > MAX_DOCUMENT:
        raise DocumentError('审阅文件超过读取上限。')
    review = json.loads(raw.decode('utf-8-sig'), object_pairs_hook=unique_object)
    if (not isinstance(review, dict) or review.get('schema') != 1 or
            review.get('project') != str(root)):
        raise DocumentError('资料审阅不属于选定项目或版本无效。')
    sources = review.get('sources', {})
    if not isinstance(sources, dict):
        raise DocumentError('审阅 sources 须为路径到 SHA256 的映射。')
    for relative, expected in sources.items():
        content = read_relative(root, relative)
        if content is None or digest(content) != expected:
            raise DocumentError(f'审阅来源已变化，请重新核对：{relative}')
    roles = review.get('roles', {})
    if not isinstance(roles, dict) or set(roles) - set(ROLES):
        raise DocumentError('资料角色无效。')
    for role, paths in roles.items():
        if not isinstance(paths, list) or any(not isinstance(p, str) or p not in sources for p in paths):
            raise DocumentError('角色引用必须包含可核对的来源哈希。')
        result['roles'][role] = paths
    for field in ('pending', 'conflicts'):
        value = review.get(field, [])
        if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
            raise DocumentError(f'{field} 须为字符串数组。')
        result[field] = value
    patches = review.get('patches', [])
    if not isinstance(patches, list):
        raise DocumentError('patches 须为补丁数组。')
    changes, seen = [], set()
    for patch in patches:
        if not isinstance(patch, dict) or not {'path', 'before_sha256', 'text', 'sources'} <= set(patch):
            raise DocumentError('每个补丁须含 path、before_sha256、text 和 sources。')
        relative = patch['path']
        if (not isinstance(relative, str) or relative.casefold() in seen or
                relative.casefold().startswith(('.git/', '.claude/', '.codex/', '.pi/'))):
            raise DocumentError('补丁只能修改项目资料，不可改客户端配置或重复目标。')
        if not relative.lower().endswith('.md'):
            raise DocumentError('资料补丁只接受 Markdown；代码或配置修改应另行执行。')
        before = read_relative(root, relative)
        if digest(before) != patch['before_sha256']:
            raise DocumentError(f'补丁目标已变化，请重新审阅：{relative}')
        after_text = patch['text']
        if not isinstance(after_text, str) or len(after_text.encode('utf-8')) > MAX_DOCUMENT:
            raise DocumentError('补丁正文无效或过大。')
        citations = patch['sources']
        if not isinstance(citations, list) or not citations:
            raise DocumentError('补丁须给出资料或代码的来源，不凭空补业务事实。')
        for citation in citations:
            if not isinstance(citation, dict):
                raise DocumentError('补丁来源无效。')
            name = citation.get('path')
            source = read_relative(root, name)
            lines = citation.get('lines')
            if (name not in sources or citation.get('sha256') != sources[name] or source is None or
                    not isinstance(lines, list) or len(lines) != 2 or
                    any(type(n) is not int for n in lines) or not 1 <= lines[0] <= lines[1] <= len(source.splitlines())):
                raise DocumentError('补丁引用的来源、行号或哈希无效。')
        after = after_text.encode('utf-8')
        seen.add(relative.casefold())
        if before != after:
            changes.append({'path': relative, 'before': before, 'after': after,
                            'sources': citations, 'diff': ''.join(difflib.unified_diff(
                                (before or b'').decode('utf-8-sig').splitlines(True), after_text.splitlines(True),
                                fromfile=relative, tofile=relative))})
    result['source_hashes'].update(sources)
    result['semantic_review'] = 'assistant_supplied_sources_not_independently_proven'
    result['context_state'] = 'conflicted' if result['conflicts'] else 'review_supplied_pending_confirmation'
    result['review_hash'] = digest(raw)
    inherited = review.get('inherited_rules', {})
    if not isinstance(inherited, dict) or any(not isinstance(k, str) or not isinstance(v, str)
                                              for k, v in inherited.items()):
        raise DocumentError('inherited_rules 须为上层规则路径到哈希的映射。')
    result['inherited_rules_acknowledged'] = inherited
    return result, changes
