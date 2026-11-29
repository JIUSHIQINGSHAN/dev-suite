# 开发便携包

## 当前实施分支

客户端适配与项目初始化的源码在 [source/README.md](source/README.md)，验收范围与实施记录见 [docs/implementation-plan.md](docs/implementation-plan.md)。开发入口为 `source/开发包.cmd`。DSH 适配后已执行 154 项隔离本地测试：153 项通过，1 项因宿主缺少文件符号链接权限跳过，无失败。现行 [DSH 本地适配包](dist/dev-suite-dsh-local-adapted.zip) 已异地解压验收，首轮本地验收包仅在本机保留，不随云端同步。真实客户端的信任、会话加载和 MCP 业务调用尚未验收。下面标明历史的菜单包、DSH 定向包及其版本校验值均为历史发布记录。

这是大哥的开发便携包公开入口。**要让 AI 使用它，直接把本仓库链接发给 AI：**

> https://github.com/JIUSHIQINGSHAN/dev-suite
>
> 请阅读这个仓库的 README，先区分当前源码与历史发布包，再按我的目标选择入口；不要凭空猜路径，不要自动执行有写入或联网影响的操作，先告诉我下一步。

## 下载与使用

- [现行 DSH 本地适配包 ZIP](dist/dev-suite-dsh-local-adapted.zip)
- [历史菜单包 ZIP](dist/dev-suite-1.3-easy-menu-20261128.zip)
- [SHA256 校验文件](dist/SHA256SUMS.txt)

解压后，**双击包内的 `开发包.cmd`**。随后会出现中文菜单，按数字选择即可，不需要记英文命令：

1. 查看项目进度
2. 读取项目记忆
3. 补齐项目基础文件
4. 接入 Claude Code、Codex、Pi 或 Hermes
5. 安装基础技能
6. 快速检查哪些模块已经存在
7. 停用一个客户端配置的项目接入
0. 退出

如果 AI 需要查找本包，优先查找文件名 **`开发包.cmd`**，不要要求用户记住 Python 命令或参数。

## DSH 专用入口

DSH 请阅读 [现行最小使用说明](source/docs/DSH-最小使用.md)，显式选择 `--client dsh --profile <配置目录>`，再按需要使用 `--dsh-preset <预设ID>` 观察预设。区分宿主层与预设层，保留本机已有组件；只盘点已知范围，不套用其他客户端钩子。原 [DSH 定向包 ZIP](dist/dev-suite-1.3-dsh-minimal-20261128-r2.zip) 是此次源码实施的历史基线。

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

历史菜单包：`dev-suite-1.3-easy-menu-20261128.zip`

```text
SHA256: 28ec069f7d2e01b2e0f7c1e8a00f37f6100f0047fe20335ec1b3ef617a979f65
```

DSH 定向包：`dev-suite-1.3-dsh-minimal-20261128-r2.zip`

```text
SHA256: e4ac7b2e588a7c66f22ca03640d27c3056ef7c51a82e2fbebacb3df0c64f6c10
```

校验值也见同目录的 `SHA256SUMS.txt`。

包内完整说明在解压后的 `README.md` 和 `project/README.md`。本仓库是仓库引用版，不是所有远程技能的完整离线副本。
