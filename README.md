# 开发便携包

这是大哥的开发便携包公开入口。**要让 AI 使用它，直接把本仓库链接发给 AI：**

> https://github.com/JIUSHIQINGSHAN/dev-suite
>
> 请阅读这个仓库的 README，找到最新的便携包并按我的目标使用；不要凭空猜路径，不要自动执行有写入或联网影响的操作，先告诉我下一步。

## 下载与使用

- [下载最新便携包 ZIP](dist/dev-suite-1.3-easy-menu-20261128.zip)
- [SHA256 校验文件](dist/SHA256SUMS.txt)

解压后，**双击包内的 `开发包.cmd`**。随后会出现中文菜单，按数字选择即可，不需要记英文命令：

1. 查看项目进度
2. 读取项目记忆
3. 补齐项目基础文件
4. 接入 Claude Code、Codex、Pi 或 Hermes
5. 安装基础技能
0. 退出

如果 AI 需要查找本包，优先查找文件名 **`开发包.cmd`**，不要要求用户记住 Python 命令或参数。

## DSH 专用入口

DSH 不要把通用菜单包当成安装工具箱，也不要套用 Claude、Codex、Pi 或 Hermes 的项目钩子。请直接阅读 [DSH 最小使用说明](docs/DSH-最小使用.md)，按当前任务选择模块；需要便携包时使用 [DSH 定向包 ZIP](dist/dev-suite-1.3-dsh-minimal-20261128-r2.zip)。包内的 `python .\devsuite.py inventory` 只读检查 DSH 用户技能目录，优先使用 `DSH_PROFILE_DIR\skills`，未设置时回退到 `%USERPROFILE%\.dsh\skills`，不会检查其他客户端或修改 DSH 配置。

## 包含内容

| 内容 | 说明 |
|---|---|
| 项目基础资料 | 项目说明、开发约定、任务清单、工作记忆 |
| 项目接入 | Claude Code、Codex、Pi、Hermes 的项目入口 |
| 六项基础技能 | 随包携带，安装前先预览 |
| 兰台桥 | 只带程序，不带真实凭据 |
| Matt / MWG | 只保留个人 fork 引用，不重复打包正文 |

## 安全边界

- 默认只读或预览；涉及写入的动作必须明确确认。
- 不包含真实 Token、桥侧配置、登录态或 SSH 私钥。
- 不自动 clone、pull、运行 npx、上传项目资料或发布外部内容。
- 已有项目规则和文件不覆盖；不确定时先停下说明。

## 版本校验

当前最新包：`dev-suite-1.3-easy-menu-20261128.zip`

```text
SHA256: 28ec069f7d2e01b2e0f7c1e8a00f37f6100f0047fe20335ec1b3ef617a979f65
```

DSH 定向包：`dev-suite-1.3-dsh-minimal-20261128-r2.zip`

```text
SHA256: e4ac7b2e588a7c66f22ca03640d27c3056ef7c51a82e2fbebacb3df0c64f6c10
```

校验值也见同目录的 `SHA256SUMS.txt`。

包内完整说明在解压后的 `README.md` 和 `project/README.md`。本仓库是仓库引用版，不是所有远程技能的完整离线副本。
