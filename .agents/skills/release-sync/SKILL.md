---
name: release-sync
description: >-
  当用户要求发小版本（patch）、发大版本（minor/major）、同步代码到云端、发布 GitHub Release，或检查本地与云端是否一致时使用此技能。
---

# 发版与本地/云端同步标准流程

本技能确保「挂机助手」每次**小更新**或**大更新**都能做到：**本地代码、版本号、Git 提交、云端仓库、GitHub Release 安装包**五处完全一致，绝不漏推、绝不出坏包。

## 1. 先区分小更新还是大更新

| 更新类型 | 适用场景 | 升版命令 |
| :--- | :--- | :--- |
| **小更新（patch）** | 修 Bug、防呆加固、调样式、改文案（例如 `v1.31.3 -> v1.31.4`） | `python3 bump.py patch "简明中文说明"` |
| **功能大更新（minor）** | 新增重要功能或大模块，旧配置完全兼容（例如 `v1.31.3 -> v1.32.0`） | `python3 bump.py minor "简明中文说明"` |
| **架构大改版（major）** | 重大重构或旧配置不兼容（例如 `v1.31.3 -> v2.0.0`） | `python3 bump.py major "简明中文说明"` |

> 注意：如果只是本地临时存一下代码、**暂时不想触发云端自动打包发版**，只做普通 `git commit` + `git push origin main`（**不打 `v*` 标签**）即可。只有推送 `v*` 标签才会触发云端打包发版。

## 2. 正式发版 5 步闭环（小更新/大更新通用）

### 第 1 步：发版前体检（门禁）
1. 运行本地/云端对账脚本，先看清当前改动：
   ```bash
   python3 scripts/check_sync.py
   ```
2. 确认没有把个人隐私数据、临时日志、调试文件带入工作区。
3. 运行全量发版前测试门禁：
   ```bash
   python3 scripts/run_release_tests.py
   ```
   若本次改动涉及优课讨论/成绩/UI，再补跑专项测试：
   ```bash
   python3 -m unittest 程序/tests/test_discuss.py 程序/tests/test_discuss_cycle.py 程序/tests/test_discuss_targeted.py 程序/tests/test_grades.py 程序/tests/test_serve.py 程序/tests/test_ui_smoke.py
   ```
   **门禁未全绿前，严禁升版与推送。**

### 第 2 步：一键升版并生成本地提交 + 标签
执行（二选一，大更新用 `minor` / `major`，小更新用 `patch`）：
```bash
python3 bump.py patch "用大白话写清楚这次改了什么"
```
`bump.py` 会自动同步 4 个地方并完成提交与打标：
- `VERSION`
- `程序/version.py`（含 `VERSION` 和 `BUILD` 日期）
- `程序/index.html`（静态资源 `?v=` 防缓存版本号与内嵌 `VER`）
- `CHANGELOG.md` 顶部记录
- 自动执行 `git add -A`、`git commit` 和 `git tag -f vX.Y.Z`

### 第 3 步：同步推上云端（代码 + 标签缺一不可）
> **向用户确认后再执行推送**（推送会触发 GitHub Actions 云端打包发布）。

```bash
git push origin main
git push origin vX.Y.Z
```
- `git push origin main`：把最新源码同步到云端 `main` 分支；
- `git push origin vX.Y.Z`：触发 `.github/workflows/release.yml`，云端自动依次执行：
  1. `test`（Ubuntu 跑 `run_release_tests.py`）
  2. `build-windows`（打 `挂机助手-vX.Y.Z-win-x64.zip`）
  3. `build-macos`（打 Apple Silicon `arm64` 和 Intel `x64` 两份 `.dmg`）
  4. `publish-release`（自动发布 GitHub Release，软件里的「云端一键原位升级」即可检测到新版）。

### 第 4 步：本地与云端最终对账
推送完成后立刻再跑一次：
```bash
python3 scripts/check_sync.py
```
确认输出为**全部绿灯一致**：
- `VERSION == 程序/version.py == 最新本地 Tag == 云端最新 Tag`
- `本地 main == 云端 origin/main`（领先 0、落后 0）
- 工作区干净（无未提交改动）

### 第 5 步：大更新额外核对项
如果是 **大更新（minor / major）**，发版后多做 2 件事：
1. 去 GitHub 仓库的 **Actions** 页面确认 `release-win-mac` 流水线全部变绿，且 **Releases** 里出现了 Windows `.zip` 与 macOS 两份 `.dmg`；
2. 如果你本机还在用打包版，点一下软件侧栏版本号的「检查更新」，确认能识别到刚发的新版本。
