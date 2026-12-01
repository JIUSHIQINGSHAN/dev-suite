# 开发便携包

## 当前实施分支

客户端组件盘点与技能的源码在 [source/README.md](source/README.md)，验收范围与实施记录见 [docs/implementation-plan.md](docs/implementation-plan.md)。开发入口为 `source/开发包.cmd`。项目初始化（项目资料、项目接入、工作记忆）已于 2026-12-01 拆到 [project-init](https://github.com/JIUSHIQINGSHAN/project-init)，拆分前的历史仍在本仓库。最近一次全量测试共 114 项：113 项通过，1 项因宿主缺少文件符号链接权限跳过，无失败。现行发布包 [dev-suite-20261201-r2.zip](dist/dev-suite-20261201-r2.zip) 只含客户端部分，已异地解压验收。首轮本地验收包仅在本机保留，不随云端同步。真实客户端的信任、会话加载和 MCP 业务调用尚未验收。此前带项目功能的 `dev-suite-20261201.zip` 和更早带 Hermes 专用版技能的发布包，都已从 `dist/` 撤下。

这是大哥的开发便携包公开入口。**要让 AI 使用它，直接把本仓库链接发给 AI：**

> https://github.com/JIUSHIQINGSHAN/dev-suite
>
> 请阅读这个仓库的 README，先区分当前源码与历史发布包，再按我的目标选择入口；不要凭空猜路径，不要自动执行有写入或联网影响的操作，先告诉我下一步。

要给项目准备资料、让客户端读到项目记忆，发的是另一个仓库的链接：https://github.com/JIUSHIQINGSHAN/project-init

## 下载与使用

- [现行发布包 ZIP](dist/dev-suite-20261201-r2.zip)
- [SHA256 校验文件](dist/SHA256SUMS.txt)

解压后，**双击包内的 `开发包.cmd`**。随后会出现中文菜单，按数字选择即可，不需要记英文命令：

1. 快速检查哪些模块已经存在
2. 选择并补齐技能
0. 退出

如果 AI 需要查找本包，优先查找文件名 **`开发包.cmd`**，不要要求用户记住 Python 命令或参数。

## DSH 专用入口

DSH 请阅读 [现行最小使用说明](source/docs/DSH-最小使用.md)，显式选择 `--client dsh --profile <配置目录>`，再按需要使用 `--dsh-preset <预设ID>` 观察预设。区分宿主层与预设层，保留本机已有组件；只盘点已知范围，不套用其他客户端钩子。原 DSH 定向包 `dev-suite-1.3-dsh-minimal-20261128-r2.zip` 是此次源码实施的历史基线，已撤下。

## 包含内容

| 内容 | 说明 |
|---|---|
| 客户端组件盘点 | 只读检查选定客户端配置里已有哪些技能和 MCP |
| 六项基础技能 | 随包携带，安装前先预览 |
| 兰台桥 | 只带程序，不带真实凭据 |
| Matt / MWG | 只保留个人 fork 引用，不重复打包正文 |
| 项目初始化 | 不在本包内，见 [project-init](https://github.com/JIUSHIQINGSHAN/project-init) |

## 安全边界

- 默认只读或预览；涉及写入的动作必须明确确认。
- 不包含真实 Token、桥侧配置、登录态或 SSH 私钥。
- 不自动 clone、pull、运行 npx、上传项目资料或发布外部内容。
- 本机已有的技能和配置不会按同名自动覆盖；要替换须单独指定并重新预览。

## 版本校验

现行发布包：`dev-suite-20261201-r2.zip`

```text
SHA256: 84275c61ffd50fc442f367746f2e385a4ab06e69626718b7ac07e191054eadb6
```

校验值也见同目录的 `SHA256SUMS.txt`。

包内完整说明在解压后的 `README.md`。本仓库是仓库引用版，不是所有远程技能的完整离线副本。
