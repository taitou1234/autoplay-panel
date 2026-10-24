# 需求清单：新增学习通 + Windows 兼容（v3）

> 项目：`/Users/mac/deepseek harness/uooc_autoplay`
> 现状：macOS 专用。`driver.py`（CDP 驱动 Edge 9222 刷优课）+ `serve.py`（本地面板 8787）。
> 本轮范围：**加一个学习通（超星）平台 + 让整套东西在 Windows 上跑起来**。其余功能不动。

---

## 0. 现状盘点（改造前基线，不要打破）

| 模块 | 干的事 | 现状问题 |
|---|---|---|
| `driver.py` 887 行 | 连 Edge CDP，注入 `inject.js`，轮询视频，TRUSTED 点击续播/下一节/弹题 | JS 全部写死优课选择器（`.basic`/`.quizLayer`/`.vjs-*`）、`KEYWORD="uooc.net.cn"` |
| `cdp.py` | 手搓 WebSocket CDP 客户端，支持指定 `contextId`（= 子 frame） | 已经是跨平台的，不用改 |
| `inject.js` | 页面内常驻：续播、找"继续观看"、汇报状态 | 同上，优课专用 |
| `serve.py` | 静态面板 + `/control` + 看门狗（8s 探活，卡住 120s 重启） | `os.waitpid`/`SIGTERM`/`os.kill(pid,0)` 是 POSIX 语义 |
| `index.html` | 26KB 单页面板，深色卡片风，三 tab（概况/任务/日志） | 平台维度没有，只有"优课" |
| `一键刷课.command` / `start_edge.command` | macOS 双击启动 | `.command` 在 Windows 不能双击 |

**现有能力（学习通要照搬的）**：自动续播、2 倍速、弹题处理、播完自动下一节、无视频兜底停机、记忆只记不跳、防休眠、僵尸连接自愈。

---

## 1. 架构改造（唯一的大动作）

把平台差异抽成适配层，主循环保持一套。

```
platforms/
  __init__.py      # 按 URL 自动选适配器：get_adapter(url)
  base.py          # 适配器接口
  uooc.py          # 现有优课的 JS + 逻辑，原样搬过来（零行为变更）
  chaoxing.py      # 新增
```

适配器接口（driver.py 只认这些）：

```python
class Adapter:
    name: str                       # "优课" / "学习通"
    def match(url) -> bool
    def status_js() -> str          # 返回 {paused,ended,t,d,rate,muted,...} 或 null
    def memory_js() -> str          # 返回 {current, sections:[{n,done}]}
    def progress_js() -> str        # 返回 {chapters_total, overall_pct, ...}
    def next_js() -> str            # 返回要点的坐标 {x,y,info} 或 null
    def quiz_js() -> str            # 返回要处理的弹题元素坐标 或 null
    def frames(cdp) -> list[int]    # 视频所在的 executionContextId 列表
    def inject_js() -> str          # 页面内常驻脚本
    def speed_mode: str             # "menu"(点倍速菜单) / "direct"(直接改 playbackRate)
```

`driver.py` 只改 3 处：① 启动时按 tab URL 选适配器 ② JS 一律从适配器取 ③ 视频状态从适配器指定的 context 里读。

---

## 2. 学习通功能清单（MVP，必做）

### 2.1 连接与识别
- [ ] URL 命中 `*.chaoxing.com` + (`/mycourse/studentstudy` | `mooc2-ans` | `knowledge/cards`) 才算学习通页面
- [ ] 页面顶部显示"平台：学习通 · 课程名"，面板里同步

### 2.2 视频定位（学习通是三层 iframe，硬骨头）
- [ ] top → `iframe#iframe` → `iframe.ans-insertvideo-online` / `iframe.ans-attach-online` → `video#video_html5_api`
- [ ] 不写死层数：遍历所有 executionContext，找含 `#video_html5_api`（或 `video`）的那个 context
- [ ] 一节里多个视频任务按顺序播完（`v_done` 计数，跟现有多视频逻辑对齐）

### 2.3 播放控制
- [ ] 自动 `play()`；被浏览器策略拦 → 先 `muted=true` 再播，播起来后按配置决定是否恢复声音
- [x] 倍速：默认 2.0（2026-10 学习通原生提供"2倍"档；早年 2 倍被记异常的顾虑已失效。要退回 1.5 改 `platforms/chaoxing.py` 的 `RATE` + `inject_chx.js` 里的 `|| 2`）
- [ ] 暂停自动恢复：轮询 + 事件双保险（`pause` 事件里延迟 800ms 复查）

### 2.4 防暂停（学习通靠失焦判挂机）
- [ ] 在 iframe 内 hook `window/document.addEventListener`，屏蔽 `blur` / `mouseleave` / `mouseout` / `visibilitychange`
- [ ] 覆盖 `document.visibilityState` / `hasFocus()` 返回可见
- [ ] 主文档同样处理（学习通在主文档也挂监听）

### 2.5 完成判定与下一节
- [ ] 完成 = `ended` 或 `currentTime/duration ≥ 0.97`（学习通最后几秒常不给 ended）
- [ ] 下一节：优先点 `#prevNextFocusNext`；没有就回左侧目录 `#curChapterId` 之后的第一个未完成节点
- [ ] 切换后等 3 秒再判定（学习通跳转慢，早判会误判成"无视频"）
- [ ] 连续 3 节无视频/无进展 → 暂停并提示（照搬优课的兜底，别无限空转）

### 2.6 视频弹题
- [ ] 检测：`.ans-videoquiz` / `.ans-videoquiz-opt` / `.ans-videoquiz-submit` 任一可见即命中
- [ ] 策略（**待确认**，默认随机选一个 + 点提交，答错也继续播）
- [ ] 命中"正确答案/答错了"回显 → 关掉弹层继续播
- [ ] 干扰项：静音提示、"请勿切屏"、"继续学习" 弹窗一并点掉

### 2.7 面板集成
- [ ] 概况页加"平台"字段；进度条换成学习通的章/节/百分比
- [ ] 任务列表用学习通目录树渲染（章 → 节，已完成打勾）
- [ ] 控制按钮（开始/暂停/继续/停止）对两个平台通用，不用改交互

### 2.8 明确不做（本轮）
- 章节测验/作业/考试自动答题（不碰，标"需人工"）
- PPT/文档任务点自动翻页（二期）
- AI 题库/API Key 那套（不做）

---

## 3. Windows 兼容清单

| # | 项 | macOS 现状 | Windows 方案 |
|---|---|---|---|
| 1 | 防休眠 | `caffeinate -dims -w PID` 子进程 | `ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS\|ES_SYSTEM_REQUIRED\|ES_DISPLAY_REQUIRED)`，退出时 `ES_CONTINUOUS` 复位 |
| 2 | 通知 | `osascript display notification` | 面板顶部 banner + 日志；再尝试 PowerShell `Windows.UI.Notifications` toast，失败静默（不引三方库） |
| 3 | Edge 定位 | `/Applications/Microsoft Edge.app/...` | 依次找 `%ProgramFiles(x86)%`、`%ProgramFiles%`、`%LocalAppData%` 下 `Microsoft\Edge\Application\msedge.exe` |
| 4 | 启动脚本 | `一键刷课.command` 双击 | 新增 `一键刷课.bat`（`chcp 65001`、探测 `py -3`/`python`、起 Edge + serve + 开浏览器） |
| 5 | 独立起 Edge | `start_edge.command` | `start_edge.bat`，同样带 `--remote-debugging-port=9222 --user-data-dir=` |
| 6 | 进程存活判断 | `os.kill(pid, 0)` | Windows 下改用 `ctypes OpenProcess + GetExitCodeProcess`（`os.kill(pid,0)` 在 Win 会抛错/误杀） |
| 7 | 杀进程 | `os.kill(pid, SIGTERM)` | Windows 用 `subprocess` `taskkill /PID /T`（或 `p.terminate()`） |
| 8 | 子进程组 | `start_new_session=True` | 保留（Win 上映射为 `CREATE_NEW_PROCESS_GROUP`，不会随控制台消失） |
| 9 | 看门狗 | `os.waitpid(-1, WNOHANG)` | 加 `if os.name != "nt"` 守卫 |
| 10 | 编码 | 默认 utf-8 | 启动时 `sys.stdout/stderr.reconfigure(encoding="utf-8")`；所有读写显式 `encoding="utf-8"`；bat 里 `chcp 65001` |
| 11 | 路径 | 隐式 POSIX | 全部走 `os.path.join`，禁止硬编码 `/`；`HERE` 用 `os.path.abspath` |
| 12 | 单实例 | 无 | 加 pid 锁：driver 已在跑就不再起第二个；端口被占就提示 |
| 13 | 依赖 | 纯标准库 | 保持不变，**不引任何 pip 包**（保证 Win 装个 Python 就能跑） |
| 14 | 打包（可选二期） | — | PyInstaller 出 `uooc.exe`，给没装 Python 的机器 |

**验收硬指标**：Windows 上「装 Python 3.9+ → 双击 `一键刷课.bat` → 自动开 Edge → 面板打开 → 点开始能刷」全流程零手工命令。

---

## 4. 回归要求（不能打破现有优课）

- [ ] 优课课程仍能连上、续播、2 倍速、弹题、自动下一节
- [ ] `progress.json` / `tasks.json` / `status.json` 字段向后兼容（面板旧字段不消失，只新增）
- [ ] `index.html` 现有三 tab 布局与视觉不推翻（遵守 `设计语言.md`）
- [ ] 失败可回退：出问题把 `platforms/uooc.py` 换回旧逻辑即可（保留 `driver.py.bak-v3`）

---

## 5. 施工顺序

1. 抽适配层，优课行为零变更（跑一遍确认不回归）
2. 写 `platforms/chaoxing.py` + iframe 定位，本地用假页面/真页面探针验证选择器
3. 面板加平台维度与学习通进度渲染
4. 抽 `sysplat.py`（防休眠/通知/进程/路径），macOS 保持原样
5. 写 Windows 启动脚本与说明
6. 全量回归 + 补 `README-Windows.md`

---

## 6. 已确认（2026-10-23）

| # | 问题 | 结论 |
|---|---|---|
| A | 学习通弹题 | **随机选一个 → 提交**，答错也继续播，记"待人工复核" |
| B | 学习通倍速 | **2.0**（平台原生档位；退回 1.5 改 RATE 常量） |
| C | Windows 交付 | **免安装 exe**（PyInstaller）。exe 只能在 Windows 上构建，另附 GitHub Actions 云构建 |

---

## 7. 施工结果（2026-10-23）

| 项 | 状态 | 落地位置 |
|---|---|---|
| 平台适配层 | ✅ | `platforms/{__init__,base,uooc,chaoxing}.py`，优课 JS 原样搬移（ast 抽取，零手改） |
| 学习通适配器 | ✅ | `platforms/chaoxing.py` + `inject_chx.js`（三层 iframe / 2.0 倍速 / 弹题 / 防暂停） |
| 驱动多平台 | ✅ | `driver.py`：启动按 URL 选适配器；视频相关求值走 `_eval_video()`（iframe 用 contextId，失焦自动退回顶层） |
| 跨平台层 | ✅ | `sysplat.py`：防休眠（Win `SetThreadExecutionState` / mac `caffeinate`）、通知、找 Edge、pid 存活/taskkill、打包目录 |
| 看板 | ✅ | `serve.py` 重写（跨平台 + 打包感知 + `/platforms`）；`index.html` 页脚显示平台 |
| Windows 启动 | ✅ | `一键刷课.bat`、`start_edge.bat`（CRLF + chcp 65001） |
| 免安装 exe | ✅ 配置就绪 | `launcher.py` 统一入口、`uooc_win.spec`、`build_win.bat`、`.github/workflows/build-win.yml` |
| 离线验证 | ✅ 30 项全过 | `tests/test_chaoxing.py`：模拟三层 iframe 的真实浏览器里跑全部页面 JS（进度解析/下一节/倍速/静音/弹题两步点击/完成判定/注入脚本） |
| 优课回归 | ✅ 冒烟通过 | 新驱动在真实优课页连上、识别「优课」、2 倍速播放正常 |

**Windows 上还差的一步**：跑一次 `build_win.bat` 出 `dist\挂机助手.exe`（本机是 macOS，交叉编译不了）。
