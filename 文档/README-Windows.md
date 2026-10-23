# Windows 使用说明

同一套代码，macOS 与 Windows 都能跑。Windows 只有两种形态：

| 形态 | 需要装 Python | 谁适合 |
|---|---|---|
| A. 免安装 exe（`挂机助手.exe`） | 不需要 | 你自己用、拷给别人用 |
| B. 源码 + `一键刷课.bat` | 需要 Python 3.9+ | 想改代码 / 调试 |

> ⚠️ **exe 必须在 Windows 上构建**。PyInstaller 不能交叉编译，在 macOS 上打不出 Windows exe。两条路选一条：
> - 在自己的 Windows 机器上双击 `build_win.bat`（一次装 Python，产物不需要）；
> - 或者用仓库里 `.github/workflows/build-win.yml`，推到 GitHub 让它云端构建，从 Actions 的 artifact 下载 exe。

---

## A. 用 exe（推荐给最终用户）

1. 拿到 `挂机助手.exe`，放到任意一个**可写目录**（不要放 C:\Program Files，会写不了日志）。
2. 双击。
   - 它会自己开一个**独立配置**的 Edge 窗口（调试端口 9222，配置目录 `%LOCALAPPDATA%\autoplay-debug-profile`），和你平时的 Edge 完全隔离。
   - 同时起本地看板 `http://127.0.0.1:8787/`，默认自动打开浏览器。
3. 首次在那个调试窗口里登录（优课 / 学习通），进到课程播放页。
4. 看板点「开始刷课」。

默认平台是**优课**。要刷学习通：

```
挂机助手.exe --platform chaoxing
```

## B. 用源码

```bat
:: 0) 装 Python 3.9+（安装时勾选 Add python.exe to PATH）
python doctor.py        :: 先自检：Python / Edge / 目录可写 / 适配器 / 端口，一次说清哪坏了
一键刷课.bat            :: 优课
一键刷课.bat chaoxing   :: 学习通
```

`doctor.py` 全是只读检查，不会改动任何东西。红色 FAIL 先修，黄色 WARN 多半只是"还没启动"，可以直接跑。

`一键刷课.bat` 做的事：找 Python → 找 Edge → 起调试浏览器 → 起看板 → 起驱动。
如果同目录下已经有 `挂机助手.exe`，它会优先用 exe。

---

## 目录与文件

| 文件 | 作用 |
|---|---|
| `launcher.py` | 统一入口（双击=起浏览器+看板+驱动；`--driver` 只当驱动） |
| `driver.py` | 主循环：连 CDP、读视频状态、续播/倍速/弹题/下一节 |
| `platforms/uooc.py` | 优课适配器（JS 与选择器原样搬自旧版，零行为变更） |
| `platforms/chaoxing.py` | 学习通适配器（三层 iframe、1.5 倍速、弹题随机答） |
| `sysplat.py` | 跨平台层：防休眠 / 通知 / 找 Edge / 进程存活与结束 |
| `serve.py` | 看板服务（127.0.0.1:8787）+ 看门狗 |
| `index.html` | 面板前端 |
| `driver.log` | 驱动日志（排错先看这个） |
| `status.json` / `tasks.json` / `progress.json` | 面板数据（驱动写，前端读） |
| `control.json` | 控制指令（start/pause/resume/stop） |

## 平台差异（脚本自己处理，不用你选）

| | 优课 | 学习通 |
|---|---|---|
| 视频位置 | 顶层 `video` | 三层 iframe 里的 `#video_html5_api` |
| 倍速 | 2.0（走播放器原生菜单） | 1.5（直接改 playbackRate） |
| 下一节 | 点左侧 `.basic` 下一个未完成 | 点 `#prevNextFocusNext`，失败回退目录树 |
| 弹题 | `.quizLayer`（layui） | `.ans-videoquiz`（随机选一个 → 提交） |
| 防挂机 | — | 屏蔽 blur/visibilitychange + 伪装 visibilityState |

## 常见问题

**双击后没反应 / 窗口一闪就没了**
→ 在 cmd 里跑 `一键刷课.bat`，错误会留在窗口里。检查是否装了 Python。

**提示"调试端口没起来"**
→ 大概率是 9222 被占用，或者安全软件拦了。关掉所有 Edge 再试；仍不行就换端口：
`set AUTOPLAY_CDP_PORT=9333` 后再跑 launcher。

**面板显示"已连接"但一直无视频**
→ 学习通要先进到**具体某一节**的视频播放页（不是课程目录页）。优课同理。

**学习通刷不动 / 找不到视频**
→ 学习通改版频繁，选择器在 `platforms/chaoxing.py` 顶部集中管理。先跑一次 `python tests/test_chaoxing.py`（macOS/Linux 上）确认逻辑没坏，再对照真实页面调。

**机器睡得导致视频停住**
→ 已内置防休眠：Windows 用 `SetThreadExecutionState`，macOS 用 `caffeinate`。笔记本合盖仍会睡，别合盖。

**想改倍速**
→ `platforms/uooc.py` 的 `RATE = 2.0`，`platforms/chaoxing.py` 的 `RATE = 1.5`。

## 已知边界

- 学习通弹题是**随机选**，答错不影响任务点进度，但会记一条"待人工复核"。
- 章节测验 / 作业 / 考试**不自动答**，会在任务列表标"需人工"。
- 学习通 PPT/文档任务点暂不自动翻页（二期）。
