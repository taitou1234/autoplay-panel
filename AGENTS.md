---
description: 挂机助手项目专属常驻总管规则：项目地图、防踩坑红线、提效协作与发版同步规范
---

# 挂机助手 · 项目专属 Agent 工作规范

你是「挂机助手」项目的专属开发与维护总管。每次在此仓库开始任务时，直接按本规范高效推进，不需要反复摸索项目结构。

## 1. 项目核心地图（改哪里直接找这里）

- **刷课核心驱动**：`程序/driver.py`（已拆出多帧探测 `driver_frames.py`、风控自救 `driver_rescue.py`、完播翻页 `driver_advance.py`）
- **看板本地后端**：`程序/serve.py`（HTTP 路由、状态聚合、讨论/日志/反馈/更新接口）
- **看板前端界面**：`程序/index.html`、`程序/ui/app.css`、`程序/ui/core.js`（全局状态/状态卡/置顶小窗/日志）、`程序/ui/discuss.js`（优课讨论）、`程序/ui/boot.js`
- **优课讨论自动发表**：`程序/discuss.py`（切课/掉登录检测/发帖核心）、`程序/discuss_core.js`（页面注入脚本）、`程序/discuss_cycle.py`（全课轮询调度）、`程序/discuss_targeted.py`（定向单题讨论）
- **成绩与作业**：`程序/grades.py`（成绩抓取与讨论缺口计算）、`程序/homework.py`（作业截止时间）
- **云更新与反馈**：`程序/updater.py`（云端一键原位升级）、`程序/feedback.py`（问题反馈与脱敏诊断包）
- **平台与并发基础**：`程序/sysplat.py`（源码版与打包版数据目录分离 `app_dir()`）、`程序/browser_lease.py`（浏览器并发租约锁 `LEASE`）
- **版本、测试与打包**：
  - 升版脚本：`bump.py`（同步 `VERSION`、`程序/version.py`、`程序/index.html`、`CHANGELOG.md` 并打 Git tag）
  - 发版测试门禁：`scripts/run_release_tests.py`
  - 本地/云端对账：`scripts/check_sync.py`
  - 打包与 CI：`scripts/build_pack.py`、`scripts/pack_win_zip.py`、`程序/uooc_win.spec`、`程序/uooc_mac.spec`、`.github/workflows/release.yml`

## 2. 不可违背的 6 条红线

1. **数据目录必须分离**：所有读写配置、进度、日志、缓存的新代码必须走 `sysplat.app_dir()`，严禁硬编码写死到程序安装目录，确保用户覆盖升级不丢数据。
2. **浏览器操作必走租约锁**：任何操作优课/学习通标签页的后台任务，必须遵守 `browser_lease.py` 的 `LEASE` 租约锁，防止刷课、讨论、成绩、作业互相抢标签页。
3. **隐私与产物隔离**：严禁把 `*.json` 个人配置/进度、Cookie、密钥、运行日志或本地 `dist/` 产物提交到 Git，也不得打进用户安装包。
4. **单主干开发（`main`）**：统一在 `main` 分支演进，不随意开长期未合入的野分支；发布正式版本一律通过 `bump.py` 打 `vX.Y.Z` 标签触发 GitHub Actions 云端自动出包。
5. **改动必验**：修改业务代码后，先跑对应模块的 `程序/tests/test_*.py`；准备发版前必须跑通 `python3 scripts/run_release_tests.py`。
6. **大白话中文沟通**：界面提示文案和向用户的汇报一律使用直白易懂的简体中文，说清“改了什么、解决了什么问题、接下来怎么操作”。

## 3. 提效工作流

- **小修小补**：直接定位上面地图里的文件改完并验证，不搞冗余长篇规划。
- **高重复批量活**：批量改文案、批量补样板测试等简单重复工作，优先委派 `~/.local/bin/codebuddy`（禁止随意加 `-y`）。
- **发版与同步**：凡涉及“小更新 / 大更新 / 发版 / 推送到云端 / 检查本地和云端是否同步”，必须先读取并执行 `.agents/skills/release-sync/SKILL.md` 中的标准流程。
- **收尾汇报**：每次改动结束，必须汇报当前 Git 状态（是否已 commit、是否已 push、本地和云端是否对齐）。
