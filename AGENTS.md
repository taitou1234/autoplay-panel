---
description: 挂机助手项目专属开发规范（跨所有 AI Agent 通用）：架构总览、精准文件地图、不可违背红线、避坑指南与发版测试流程
---

# 挂机助手 · 项目开发规范（Agent 必读）

你是「挂机助手」项目的开发与维护工程师。开始任何任务前，请严格遵循本规范，无需反复摸索仓库结构。

---

## 1. 项目定位与技术栈

- **产品定位**：跨平台（Windows / macOS）网课辅助工具，目前已支持三大平台：**优课联盟（UOOC）**、**超星学习通（Chaoxing）**、**雨课堂（Yuketang）**。
- **核心架构**：
  - **零重型框架后端**：Python 3（核心以标准库为主，极少量打包依赖如 `pystray` / `Pillow`），通过 **CDP（Chrome DevTools Protocol）** 直接接管用户本机 Chrome/Edge，**不使用** Playwright / Selenium。
  - **零构建纯原生前端**：`程序/index.html` + `程序/ui/*.css` + `程序/ui/*.js` 原生静态文件，无 Node.js / npm / Webpack / React 构建步骤，修改即生效。
  - **进程协作模式**：`launcher.py` 负责统一拉起并守护 3 个核心部分——带远程调试端口的浏览器（`cdp.py`）、本地 HTTP 看板服务（`serve.py`）、刷课主驱动（`driver.py`），以及系统托盘（`tray.py`）。各进程通过 `sysplat.app_dir()` 下的 JSON 文件和本地 HTTP 接口通信。
  - **打包分发方式**：GitHub Actions 通过 PyInstaller 自动构建 Windows 绿色目录 zip（`程序/uooc_win.spec`）与 macOS `arm64`/`x64` `.dmg`（`程序/uooc_mac.spec`）；另支持微信分发脚本（`scripts/build_pack.py`）。

---

## 2. 精准文件地图（改哪里直接定位）

### 核心运行时（`程序/`）
- **启动 / 退出 / 环境**：
  - `程序/launcher.py`：总入口（拉起浏览器、看板、驱动、托盘，处理端口复用与单例）
  - `程序/cdp.py`：Chrome/Edge 查找、远程调试端口拉起与 CDP WebSocket 通信封装
  - `程序/sysplat.py`：跨平台工具与**数据目录隔离**（核心函数 `app_dir()`，区分源码运行与 PyInstaller 打包运行）
  - `程序/browser_lease.py`：**浏览器并发租约锁 `LEASE`**（防止多任务抢占标签页）
  - `程序/exit.py`、`程序/cleanup.py`、`程序/doctor.py`、`程序/tray.py`、`程序/multi.py`：安全退出、残留清理、环境诊断、系统托盘、多开支持
- **刷课主驱动与平台适配**：
  - `程序/driver.py`：刷课主循环、状态写盘、任务调度
  - `程序/driver_frames.py`：多 iframe / Shadow DOM 视频帧探测
  - `程序/driver_risk.py`：验证码 / 异常弹窗 / 风控自救处理
  - `程序/driver_advance.py`：完播判定与自动翻页切课
  - `程序/platforms/base.py`：平台适配器抽象基类（新增网课平台必须继承它）
  - `程序/platforms/uooc.py` + `程序/inject.js`：优课联盟适配与页面注入脚本
  - `程序/platforms/chaoxing.py` + `程序/inject_chx.js`：超星学习通适配与注入脚本（`程序/cxfont.py` 已无任何 import，属旧实现，别再当现状）
  - `程序/platforms/yuketang.py` + `程序/inject_ykt.js` + `程序/yuketang_sync.py`：雨课堂适配（含视频/PPT 自动翻页与目录回跳）、注入脚本与数据同步
  - `程序/platform_info.py`：多平台元信息与识别
- **本地看板后端与前端**：
  - `程序/serve.py`：本地 HTTP 服务端（状态聚合、控制指令、讨论/成绩/作业/答题/总览/日志/反馈/更新全部 API）
  - `程序/index.html`：看板主页面（内嵌版本号与 `/ui/*?v=` 资源引用）
  - `程序/ui/app.css`：全站样式
  - `程序/ui/boot.js`：前端启动入口与模块初始化
  - `程序/ui/core.js`：全局状态轮询、状态卡、日志面板、弹窗、置顶小窗、更新与反馈交互
  - `程序/ui/discuss.js`、`程序/ui/grades.js`、`程序/ui/hw.js`、`程序/ui/overview.js`、`程序/ui/quiz.js`、`程序/ui/debug_overlay.js`：各业务板块前端逻辑
- **业务功能模块**：
  - **优课讨论**：`程序/discuss.py`（发帖核心/切课强校验/掉登录拦截）、`程序/discuss_core.js` & `程序/discuss_ds.js`（注入与生成脚本）、`程序/discuss_cycle.py`（全课轮询调度与进度追踪）、`程序/discuss_targeted.py`（定向单题讨论）
  - **成绩与作业**：`程序/grades.py`（成绩抓取与讨论缺口计算）、`程序/grades_stat.py`（成绩统计汇总）、`程序/hw.py`（作业截止时间抓取）
  - **课程总览与答题**：`程序/academic.py` & `程序/mailparse.py`（课表/邮件解析）、`程序/quiz_core.js`（答题助手）
  - **云更新 / 反馈 / 通知**：`程序/updater.py`（GitHub Release 检测、多线路竞速并发下载与原位升级）、`程序/feedback.py`（脱敏诊断包与反馈上报）、`程序/netnotify.py`（网络通知）

### 版本、测试与打包（根目录 & `scripts/`）
- **版本管理**：`VERSION`、`程序/version.py`、`CHANGELOG.md`、`bump.py`（统一升版脚本）
- **测试套件**：`程序/tests/test_*.py`（全离线；多数是「直接当脚本跑」的检查脚本，少数是 `unittest`）、`scripts/run_tests.py`（统一测试入口：按关键词筛选、并行、已识别 SKIP 与「Ran 0 tests」假成功）、`scripts/run_release_tests.py`（发版前总门禁：语法 + 测试清单 + 版本 + JS 语法 + pyflakes + CORE_TESTS 全部测试）
- **同步对账**：`scripts/check_sync.py`（校验本地版本号、Git Tag、本地 `main` 与云端 `origin/main` 是否一致）
- **打包配置**：`程序/uooc_win.spec`、`程序/uooc_mac.spec`、`scripts/build_pack.py`、`scripts/pack_win_zip.py`、`.github/workflows/release.yml`

---

## 3. 不可违背的 8 条红线

1. **数据目录必须分离**：所有读写配置、进度、日志、缓存、PID 的代码，**必须**通过 `sysplat.app_dir()` 获取路径；严禁写死到代码目录或 `sys._MEIPASS`，否则打包版用户升级会丢数据或触发只读权限崩溃。
2. **浏览器操作必走租约锁**：任何通过 CDP 操作浏览器标签页的后台任务（刷课、讨论、成绩、作业、雨课堂同步），**必须**遵守 `browser_lease.py` 的 `LEASE` 租约锁，严禁裸连抢标签页。
3. **新增文件必须同步 3 处打包白名单**：在 `程序/` 下新增任何 `.py`、`.js`、静态资源或子目录时，**必须同步更新**：
   - `scripts/build_pack.py`（`PROG_FILES` / `PROG_DIRS` / `REQUIRED`）
   - `程序/uooc_win.spec`（`datas` / `hiddenimports`）
   - `程序/uooc_mac.spec`（`datas` / `hiddenimports`）
   > 原因：`serve.py` 大量使用延迟 `import`，漏加白名单时源码版和启动阶段完全不报错，但打包版用户点开对应功能直接 500 崩溃！
4. **保持零重型依赖与前端零构建**：后端优先只用 Python 标准库，不随意引入第三方依赖；前端保持纯原生 HTML/CSS/JS，不引入构建工具链。
5. **隐私与运行产物绝对隔离**：严禁把 `程序/*.json`（个人进度/配置/Cookie/成绩/历史）、`*.log`、`*.pid`、`dist/`、`build/` 或密钥提交到 Git，也不得打进安装包。
6. **单主干开发（`main`）与规范升版**：统一在 `main` 分支开发；禁止手工零散修改 `VERSION`/`version.py`/`index.html` 版本号，发版一律通过 `bump.py` 同步。**执行 `git push`（尤其是推送 `v*` 标签触发云端发版）前必须先向用户确认。**
7. **改动必验**：修改任何业务模块后，先跑对应的测试（`python3 scripts/run_tests.py <模块名>`）；准备发版前**必须**跑通 `python3 scripts/run_release_tests.py` 且全绿。新增 `test_*.py` 必须登记进 `CORE_TESTS`（`test_pack_sync.py` 会拦漏登）；新增文件/模块必须同步 3 处打包白名单（`test_pack_sync.py` 会用 AST 扫描比对，漏了直接红）。
8. **大白话中文沟通与防误删规矩**：
   - **用户不懂编程**：所有分析、改动说明、界面提示文案一律用**直白易懂的简体中文**，讲清“改了什么、解决什么问题、怎么验证/使用”，少堆术语。
   - **每次改动结束必报 Git 状态**：明确汇报是否已 `commit`、是否已 `push`、当前分支与最新提交、工作区是否干净。
   - **禁止硬删用户数据/旧产物**：脚本或清理操作优先挪入系统废纸篓或改名留档，绝不静默硬删。

---

## 4. 改前必看：高频踩坑点

- **打包版路径差异**：PyInstaller 打包后，只读静态资源（`index.html`、`ui/`、`inject*.js`）在资源目录（`sysplat.res_dir()` / `sys._MEIPASS`），可写运行数据（`status.json`、`settings.json`、`*.log`）在用户数据目录（`sysplat.app_dir()`）。修改文件读写逻辑时务必分清“只读资源”还是“可写数据”。
- **驱动主循环性能**：`driver.py` 是常驻后台循环，注意控制轮询频率与写盘节流（避免无变化时高频重写 `status.json`）。
- **新增网课平台规范**：在 `程序/platforms/` 下继承 `base.py` 实现独立适配器 + 独立 `inject_*.js`，并在 `platforms/__init__.py`、`platform_info.py` 与上述 3 处打包白名单中同步注册，同时在 `程序/tests/` 补齐离线单元测试并加入 `scripts/run_release_tests.py` 的 `CORE_TESTS`。
- **云更新安全约束**：`updater.py` 需兼容 GitHub API 403 限流降级、多线路并发下载与校验，改动后务必跑通 `程序/tests/test_updater.py`。

---

## 5. 常用命令速查

```bash
# 1. 运行发版前全量门禁（语法检查 + 版本一致性 + 核心离线单测）
python3 scripts/run_release_tests.py

# 2. 运行指定模块测试（按文件名关键词筛选，并行；-v 看失败详情，-j 1 串行）
python3 scripts/run_tests.py driver serve yuketang

# 注意：不要用 `python3 -m unittest 程序/tests/test_xxx.py` 跑测试！
# 绝大多数测试是「直接当脚本跑」的自定义检查（入口 sys.exit(main())），
# 只有 test_academic.py / test_mailparse.py 用 unittest.main()；unittest 跑
# 脚本式测试会 “Ran 0 tests / OK” 并以 0 退出 —— 看起来全绿，实际一条断言都没跑。

# 3. 检查本地与云端 Git / 版本号 / Tag 是否完全同步
python3 scripts/check_sync.py

# 4. 正式发版（先确保门禁全绿，再根据改动大小选 patch / minor / major）
python3 bump.py patch "用大白话写清楚这次改了什么"   # 小更新（修Bug/调样式/小优化）
python3 bump.py minor "用大白话写清楚这次改了什么"   # 大更新（新增重要功能/新平台）

# 5. 推送上云并触发 GitHub Actions 自动出包（推送前须经用户确认）
git push origin main
git push origin vX.Y.Z

# 6. 推完后二次对账（确认全绿）
python3 scripts/check_sync.py
```

> 仅保存代码到云端、**暂不发版出包**时：只做普通 `git commit` + `git push origin main`，**不要**运行 `bump.py` 或推送 `v*` 标签。

---

## 6. 发版顺序与双端优先级（Windows 优先）

### 6.1 一条命令管住打包

```bash
python3 scripts/release.py --check   # 体检：版本一致性 + dist 产物是否当前版本 + 发版门禁
python3 scripts/release.py --win     # 打 Windows 免安装微信包（优先）
python3 scripts/release.py --mac     # 打 macOS .app + .dmg（需要 PyInstaller）
python3 scripts/release.py --clean   # dist 里非当前版本的产物移进废纸篓
```

`release.py` 只做打包编排，**不碰 git**。升版本仍走 `bump.py`，推送仍要人工确认。

### 6.2 固定顺序（不许跳步）

| 步 | 做什么 | 门槛 |
| --- | --- | --- |
| 1 | 改代码，跑对应 `程序/tests/test_*.py` | 对应用例全绿 |
| 2 | `python3 scripts/run_release_tests.py` | **全绿才许往下走** |
| 3 | `python3 bump.py patch/minor "说明"` | 版本号三处 + CHANGELOG + tag 同步 |
| 4 | `python3 scripts/release.py --win` | 产物名含当前版本，zip 完整性 OK |
| 5 | 把微信 zip 解压到**一台 Windows** 上双击 | 不弹黑框、能起看板、版本号是当前版 |
| 6 | `python3 scripts/release.py --mac`（可选，见 6.4） | dmg 名含当前版本 |
| 7 | `git push origin main && git push origin vX.Y.Z` | **推送前必须问用户**（红线 6） |
| 8 | `python3 scripts/check_sync.py` | 本地/云端 tag 一致 |

第 3 步到第 7 步之间不要插别的改动——版本号一变，产物就过期。

### 6.3 “Windows 优先”是什么意思

本项目主要分发对象是 Windows 用户（微信发 zip、对方解压双击），所以：

1. **先打 Win 包、先验 Win 包**。Mac 包是开发机自用，晚一步不影响别人。
2. **Win 包的坏法只有两种**，发之前必须排除：
   - 打包白名单漏文件 → `build_pack.py` 末尾有齐全性自检，但它只查“文件在不在”，不查“import 能不能跑”；
   - 缺免安装 Python → 包内必须有 `程序/python/python.exe`（35 个文件）。
3. **Win 包没过冒烟，不许发 Release**。宁可只推代码不发版，也不要发一个双击没反应的包。
4. **本机（Mac）不装、不跑 Windows 版**。验 Win 只能：发给一台 Windows 电脑双击，或下载 GitHub Actions 的 `autoplay-win-x64` artifact 在 Windows 上验。**不要**拿 Mac 本地复制的目录当 Win 包验收。

### 6.4 两个渠道、只有一种微信包

**微信包里只有 Windows 版**（2026-12-11 定）。Mac 本机不装 Windows 版，也不用 Windows 包自测；Win 只存在于 `dist/` 的微信包里，给同学用的。

| 渠道 | 产物 | 谁生成 |
| --- | --- | --- |
| 微信直发（**仅 Windows**） | `dist/挂机助手-vX.Y.Z-微信版.zip` | 本地 `release.py --win` |
| GitHub Release | `AutoPlay-vX.Y.Z-win-x64.zip` / `AutoPlay-vX.Y.Z-mac-arm64.dmg` | tag 触发 `.github/workflows/release.yml` |

- `build_pack.py` 现在**拒绝** `--mac`：微信包不出 Mac 版，Mac 走 `build_mac.command` 出 `.app/.dmg`（本机自用 / Release 用）。
- 两个名字不同是历史原因（微信里中文名直观，Release 里英文名稳），但**版本号都来自根目录 `VERSION`**。手工改名不算发版。

### 6.5 dist 只留当前版本

`dist/` 里只允许出现当前 `VERSION` 的产物。旧的 zip/dmg/app 一律 `release.py --clean` 移进废纸篓。

2026-12-11 踩过：源码已 1.33.2，`dist/` 里躺着 12-09 打的 1.31.3 app，双击它看到的是旧界面 + 云更新提示 1.33.1，三个版本号同屏，人直接懵。

### 6.6 禁止

- ❌ 手改 `VERSION` / `version.py` / `index.html` 里的版本号（一律 `bump.py`）。
- ❌ 门禁没全绿就打包或 push tag。
- ❌ 拿 `dist/` 里的旧包发人。
- ❌ 未确认就 `git push`（红线 6）。
- ❌ 用 `rm` 删旧产物（移废纸篓）。
