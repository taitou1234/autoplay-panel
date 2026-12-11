# 挂机助手 · Windows 移植与打包说明

生成时间：2026-11-16 19:40
打包源：`/Users/mac/Projects/挂机助手`（git 仓库，唯一真相源）
打包产物：`out/挂机助手-微信版/`（26 MB，71 个文件）+ `out/挂机助手-微信版.zip`（11 MB）
打包命令：`cd out && python3 build_pack.py && python3 make_zip.py`

---

## 一、产物目录结构与用途

```
挂机助手-微信版/
├── 一键刷课.bat          ★ Windows 主入口，双击运行（自带 Python，无需安装）
├── 出问题点这个.bat      故障诊断，生成「诊断_日期_时间.txt」给作者排查
├── 一键刷课.command      macOS 入口（Windows 用户用不到，见第五节）
├── 使用说明.txt          面向最终用户的中文说明（UTF-8 BOM + CRLF，记事本可正常打开）
├── 文档/
│   └── README-Windows.md Windows 技术说明（源码路线 / exe 路线两种形态）
├── python/               免安装 Python 3.12 embed 运行时（35 个文件，22 MB）
│   ├── python.exe
│   ├── python312.dll / python3.dll
│   ├── python312._pth    ★ 路径清单：包含 `..\程序`，决定 import 搜索路径
│   └── *.pyd             标准库的 C 扩展（_asyncio、_ssl、_sqlite3 等）
└── 程序/                 程序本体，18 个 .py + 4 个 platforms 模块 + 前端资源
    ├── launcher.py       ★ 总入口：起看板服务 + 起驱动 + 开浏览器
    ├── driver.py         刷课主循环（212 KB，最核心）
    ├── serve.py          本地看板 HTTP 服务（127.0.0.1:8787）
    ├── sysplat.py        跨平台层：路径/浏览器定位/通知/防休眠/进程管理
    ├── cdp.py            Chrome DevTools Protocol 封装
    ├── platforms/        平台适配器
    │   ├── base.py       适配器基类
    │   ├── uooc.py       优课
    │   └── chaoxing.py   学习通/超星（42 KB，含 9010 风控检测）
    ├── index.html        看板前端（样式全内联，无 CDN，离线可用）
    ├── inject.js         uooc 页面注入脚本
    ├── inject_chx.js     超星页面注入脚本
    ├── quiz_core.js      答题助手前端核心
    ├── discuss.py        讨论自动回复（93 KB）
    ├── discuss_core.js / discuss_ds.js / discuss_cycle.py
    ├── grades.py / grades_stat.py   成绩解析、按课算差额
    ├── hw.py             作业板块（截止时间聚合）
    ├── academic.py / mailparse.py / platform_info.py   课程总览、邮件导入
    ├── netnotify.py      手机推送（Bark / Server酱 / 企业微信 / PushDeer，纯标准库）
    ├── doctor.py         环境自检（只读）
    ├── cleanup.py        缓存清理（移到废纸篓，不硬删）
    ├── multi.py          双实例（A=9222+8787 / B=9223+8788）
    ├── version.py        版本号唯一来源
    ├── course_names.json 初始课程名映射
    └── fonts/            学习通字体反爬数据
        ├── cx_table.json
        └── TyprMd5.js
```

运行期会在 `程序/` 同目录生成（首次运行自动创建，不属于打包内容）：
`memory.json` `progress.json` `tasks.json` `status.json` `courses.json` `notify.json`
`settings.json` `control.json` `driver.log` `serve.log` `cdp-port.txt` `panel-url.txt` 等。

---

## 二、依赖清单

### 1. 运行环境（Windows 侧）

| 项 | 要求 | 说明 |
|---|---|---|
| 操作系统 | Windows 10 / 11（64 位） | 依赖 PowerShell 5+ 弹通知、`taskkill`、`%LOCALAPPDATA%` |
| Python | **不需要单独安装** | 包内 `python/` 已带 CPython 3.12 embed 运行时 |
| 浏览器 | Microsoft Edge（Win10/11 自带） | 也支持 Chrome；找不到会按注册表 App Paths 兜底 |
| 权限 | 普通用户即可 | 不需要管理员；调试端口 9222 + 看板 8787 只监听本机 |
| 网络 | 能访问 uooc.net.cn / mooc1.chaoxing.com | 推送功能额外需要 api.day.app 等（可不用） |

### 2. 第三方库依赖

**无。** 实测扫描包内全部 22 个 .py（18 个顶层 + 4 个 platforms）的 import，
非标准库模块列表为空——纯 CPython 标准库实现（`http.server`、`subprocess`、`ctypes`、
`sqlite3`、`hashlib`、`json`、`winreg` 等）。不涉及 `requests` / `selenium` / `playwright` /
`pyautogui` 等任何外部包，所以**不需要 pip install，也不需要联网装依赖**。

前端同样是零外部依赖：`index.html` 里没有 `<script src="http...">`、没有 `@import`、
没有 Google Fonts 或 CDN，全部样式内联 + `data:` URI（已 grep 验证，仅存在用户可点击的外链）。

### 3. 打包机（macOS）侧依赖

`build_pack.py` / `make_zip.py` 只用 `os` `shutil` `sys` `time` `zipfile`——标准库，
无需虚拟环境。

---

## 三、平台相关性检查结果

### 结论

代码是**三平台分支**结构（`程序/sysplat.py` 为唯一平台层），Windows 分支完整可用。
产物里只有 **1 个文件是 macOS 专用**（`一键刷课.command`），删掉不影响 Windows 运行。

### 3.1 仅适用于 macOS 的部分（已隔离在平台分支内，不影响 Windows）

| 位置 | 内容 | Windows 对应实现 |
|---|---|---|
| `程序/sysplat.py:314-315` | `find_edge()` 里 `/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge` | `:317-323` Program Files / `ProgramFiles(x86)` / `LocalAppData` / 注册表 App Paths |
| `程序/sysplat.py:368-369` | `find_chrome()` 里 `/Applications/Google Chrome.app/...` | `:370-375` Chrome 标准安装路径 + 注册表 |
| `程序/sysplat.py:193, 277` | `osascript -e 'display notification'` 桌面通知 / 报警音 | `:290-305` PowerShell Toast（`ToastNotificationManager`） |
| `程序/sysplat.py:446` | `osascript ... to quit` 优雅关浏览器 | `:449` `taskkill /IM msedge.exe` |
| `程序/sysplat.py:136` | `caffeinate -dims -w <pid>` 防休眠 | `:150+` `ctypes` 调 `SetThreadExecutionState`（`_ES_CONTINUOUS`） |
| `程序/sysplat.py:452, 665-680` | `pkill -f` / `os.kill(SIGTERM)` | `taskkill /PID /T /F` |
| `程序/sysplat.py:63` | 数据目录 `~/Library/Application Support/挂机助手` | `%LOCALAPPDATA%\挂机助手` |
| `程序/launcher.py:108-113` | `os.name == "nt"` 时用 `subprocess.Popen(DETACHED_PROCESS)` 重启自己；POSIX 走 `os.execv` | 已显式分叉，Windows 不会走到 `os.execv` |
| `程序/multi.py:158, 205` | `os.name == "posix"` 才杀进程组 | Windows 走 else 分支 |
| `一键刷课.command` | Bash 脚本（CRLF 无关，走 Terminal） | 由 `一键刷课.bat` 承担，**这个文件在 Windows 上双击无效** |
| `程序/tools/run_serve.sh`、`程序/selftest.sh`、`程序/stop.sh` | 全是 `.sh`，仅 macOS/Linux | **均未打进包**，不影响交付 |
| `程序/build_win.bat`、`程序/uooc_win.spec` | PyInstaller 构建配置 | 仅用于在 Windows 上生成 exe，未打进包 |

### 3.2 与目录结构强耦合的配置（改目录名会坏）

`python/python312._pth` 内容：

```
python312.zip
.
..\程序
```

`python.exe` 在 `python/` 下运行，`..\程序` 就是包内 `程序/` 目录。
**一旦把 `程序` 文件夹改名，所有 `import driver/serve/...` 全部失败，双击直接闪退。**
同理 `python/` 也不能改名（两个 .bat 都按 `%~dp0python\python.exe` 找）。

### 3.3 已实测的编码/换行（Windows 兼容性）

| 文件 | 实测格式 | 是否合规 |
|---|---|---|
| `一键刷课.bat` | UTF-8 **无 BOM** + CRLF | ✅ 配合开头 `chcp 65001` 正确显示中文 |
| `出问题点这个.bat` | UTF-8 无 BOM + CRLF | ✅ |
| `使用说明.txt` | UTF-8 **带 BOM** + CRLF | ✅ 记事本/写字板打开不乱码 |
| `一键刷课.command` | UTF-8 + LF | ✅（macOS 用） |
| zip 内文件名 | 全部带 UTF-8 标志位（`flag_bits 0x800`） | ✅ Windows 资源管理器解压不乱码 |

### 3.4 打包产物清洁度实测

`find` 检查结果：产物内 **0 个** `__pycache__` / `*.pyc` / `.DS_Store` / `*.log` / `*.pid`。
`build_pack.py` 的 `SKIP` 集合与打包后齐全性自检（缺文件直接 `sys.exit(1)`）均生效。

完整性实测（本轮实跑）：
- import 图比对：**漏打模块 = 无**
- `py_compile` 全量编译：**编译失败 = 无**（22 个 .py 全过）
- zip `testzip()`：**OK**

---

## 四、移植到 Windows 的操作步骤与注意事项

### 4.1 对方拿到包后（3 步）

1. **先全部解压**到桌面（或 D 盘任意文件夹）。压缩软件里直接双击必然失败——
   WinRAR 会解到 `Rar$DIa0.xxx` 临时目录，python.exe 起不来。`一键刷课.bat` 已内置这个检测。
2. 双击 `一键刷课.bat`。首次运行会：
   - 起独立配置的 Edge（调试端口 9222，配置在 `%LOCALAPPDATA%\autoplay-debug-profile`，不影响日常 Edge）
   - 起本地看板 `http://127.0.0.1:8787/` 并自动打开
   - 后台起驱动
3. 在弹出的 Edge 里登录优课 / 学习通，进入**具体小节播放页**（不是课程目录页），看板点「开始刷课」。

### 4.2 必须注意的坑（按出现概率排序）

| 现象 | 原因 | 处理 |
|---|---|---|
| 双击后黑窗口一闪就没 | ① 压缩软件内直接双击 ② 杀软删了 `python.exe` / `*.pyd` | 先看包根目录 `启动日志.txt` 最后几行；确认已全部解压；杀软隔离区恢复 `python` 文件夹，或给该文件夹加排除项 |
| Windows Defender / 360 报毒并清理 | embed 版 python.exe + 一堆 .pyd 是免杀重灾区（行为像加载器） | 解压前把目标文件夹加入排除项；或从隔离区恢复后立即加白 |
| 提示找不到 Python | `python/` 被删或未解压完整 | 重新解压整个包；`.bat` 也会退而求其次找系统 `py -3` / `python` |
| 提示调试端口没起来 | 残留 msedge 进程占着 9222 | 关掉所有 Edge 再双击 |
| 看板打得开但一直无视频 | 停在课程目录页 | 点进具体小节 |
| SmartScreen 拦截「已保护你的电脑」 | 未签名脚本 | 「更多信息」→「仍要运行」 |
| 中文乱码 | 用记事本另存把 .bat 改成了 GBK | 保持 UTF-8 无 BOM；本项目 .bat 一律 UTF-8 + `chcp 65001` |
| 数据/log 找不到 | 安装在 `C:\Program Files` 等不可写目录 | 程序会自动把数据改存到 `%LOCALAPPDATA%\挂机助手`，把包移到可写目录更省事 |
| 改了文件夹名后闪退 | `python312._pth` 里写死 `..\程序` | 不要重命名 `程序` / `python` 文件夹 |

### 4.3 需要为 Windows 另行调整的部分（本次未做，按需）

1. **exe 单文件版**：包内 `一键刷课.bat` 会优先找同目录 `挂机助手.exe`（第 41 行）。
   要出 exe，必须在 **Windows 机器上**跑 `程序/build_win.bat`
   （PyInstaller 不能交叉编译），或推 GitHub 让 `.github/workflows/build-win.yml` 云端构建。
   当前交付走的是「源码 + 自带 Python」路线，无需 exe。
2. **`一键刷课.command` 可移除**：Windows 专用分发版删掉它更干净（5 KB），
   但需同步删掉 `使用说明.txt` 里「Mac 用户」那两行，否则说明与实物不一致。
3. **首次登录状态**：`multi-profile` / 浏览器配置不随包分发，对方需要自己登录一次。
4. **未验证项（重要）**：`python/python.exe` 是 Windows 二进制，**在 macOS 上无法执行**
   （实测 `permission denied`）。所以「双击能否真正跑起来」这一步**本轮无法在打包机上验证**，
   需在目标 Windows 机器上实跑一次。可验证项（import 图、语法编译、文件齐全、编码、zip 完整性）均已通过。

---

## 五、可删除的赘余文件清单

> 判断依据：`.gitignore` 已排除的运行产物、无任何代码引用的孤儿文件、
> 可自动重建的缓存、以及历史备份。**本轮只做清点，未删除任何文件**
> （按既定规矩，删除请移到废纸篓，不要 rm）。

### A. 可安全删除（纯运行产物 / 缓存，程序会自动重建）

| 路径 | 体积 | 依据 |
|---|---|---|
| `程序/__pycache__/` | 1.8 MB | Python 字节码缓存，`.gitignore:2` |
| `程序/tests/__pycache__/`、`程序/tools/__pycache__/` | — | 同上 |
| `程序/driver.log.old` | 8.4 MB | 轮转日志，`.gitignore:5` `*.log.*` |
| `程序/*.log`（driver/discuss/serve/launcher/autoreload） | ~190 KB | 运行日志，`.gitignore:4` |
| `程序/launcher.out` | 48 KB | 启动器 stdout 重定向残留 |
| `程序/driver.pid`、`程序/serve.pid` | 各 5 B | 进程号，重启自动写 |
| `程序/cdp-port.txt`、`程序/panel-url.txt` | 各几十 B | 本机端口/地址，`.gitignore` 已标「跟这台机器绑定」 |
| `程序/shot-alert-*.png`（12 张） | 2.5 MB | 9010 风控告警截图，纯排查留档，`.gitignore:12` |
| `程序/multi-data/`、`程序/multi-profile/` | 0 B | 双实例空目录，未启用 |
| `out/.DS_Store` | 6 KB | macOS 目录元数据 |
| `out/學分殲滅 最終兵器 .zip` | 11.4 MB | 2026-10-29 的旧包，已被新 zip 取代 |

**合计可释放约 13 MB（源目录）+ 11 MB（out 旧包）。**

### B. 需谨慎处理（有留档价值或仍被文档引用）

| 路径 | 体积 | 判断 |
|---|---|---|
| `程序/backup/`（4 份 index.html 历史版本 + `names-20261112/`） | 852 KB | 可在 git 历史里找回，但 `index-v1.17.22-预改版备份.html` 是改版前快照，确认新版稳定后再清 |
| `程序/cxfont.py` | — | **零引用**（已全仓 grep：无任何 import）。疑似被 `fonts/TyprMd5.js` 取代的旧实现，建议确认后清 |
| `程序/selftest.py` + `selftest.sh` | 3.8 KB | 只被自己引用，功能已被 `doctor.py` 覆盖；`文档/待清理清单.md:37` 早已列入待清 |
| `程序/stop.sh` | 1 KB | macOS 停服脚本，与 `multi.py --stop` 功能重叠；先确认没人用 |
| `程序/ui/`（324 KB） | 324 KB | 设计语言留档，`build_pack.py` 明确注释「别删」 |
| `程序/tests/`（含 20 个测试） | 832 KB | 回归测试，`test_chaoxing.py` / `test_sysplat.py` 守住过真实 bug，**保留** |
| `程序/tools/`（`wait_port.py` / `probe_cdp.py`） | 28 KB | 前端验收与端口探测的常用工具，**保留** |
| `程序/build_win.bat` + `程序/uooc_win.spec` | 2.1 KB | exe 构建路线，`文档/README-Windows.md:11` 和 `使用说明.txt:78` 均引用，**删除会断掉 exe 路线** |
| `out/挂机助手-微信版/` | 26 MB | zip 的源目录，重新打包时会被覆盖；留着方便改说明后重压 |
| 工作区根目录 `挂机台-*.html`、`布局方案-demo.html`、`前端验收/*.png` | — | 设计评审留档，非运行必需；确认结论已落地后可清 |
| `程序/start.bat`、`程序/build_win.bat` 之外的 `start_edge.bat` 等旧脚本 | — | 已被 `一键刷课.bat` 取代（`文档/待清理清单.md` 有记录），确认后清 |

### C. 绝对不能删（用户数据）

`程序/` 下这些 json 是运行状态和推送密钥，删了等于清空进度：
`memory.json` `progress.json` `tasks.json` `status.json` `courses.json` `course_names.json`
`course_progress.json` `notify.json` `control.json` `risk.json` `settings.json`
`discuss*.json` `grades*.json` `hw_deadlines.json` `uooc_progress.json` `multi.json`

---

## 六、微信发送用整理说明

### 6.1 发什么

只发 **`out/挂机助手-微信版.zip`（11 MB）**。不要发解压后的文件夹（微信会打乱目录、且 26 MB 传输慢）。
微信文件上限 100 MB，11 MB 完全够用。

### 6.2 直接复制的文案

```
挂机助手（Windows 版）

怎么用（一定要看完第 2 条）：
1. 先把 zip 全部解压到桌面，得到一个「挂机助手-微信版」文件夹。
2. 不要在压缩包里直接双击！必须先解压，否则双击一定闪退。
3. 打开文件夹，双击「一键刷课.bat」。
4. 会弹出一个独立的 Edge 窗口（跟你平时用的 Edge 不冲突），
   在里面登录优课 / 学习通，然后点进具体某一节课的播放页。
5. 看板自动打开（http://127.0.0.1:8787/），点「开始刷课」。

不需要装 Python，包里自带了；不需要装任何东西。
只需要 Windows 10/11 + 自带的 Edge 浏览器。

如果双击后黑窗口一闪就没：打开文件夹里新出现的「启动日志.txt」，
最后几行会写卡在哪一步，截图发我。
如果是杀毒软件删了文件：去隔离区把 python 文件夹恢复，并把这个文件夹加入白名单。

出问题就双击「出问题点这个.bat」，会生成一个 诊断_xxx.txt，发给我。
```

### 6.3 发送前后的自查（3 条）

1. 发送前解压一次自己确认：根目录能同时看到 `一键刷课.bat` 和 `python`、`程序` 两个文件夹。
2. 微信传输后让对方**先看文件大小**：11 MB 左右为完整；如果只有几 MB，说明传输中断，重发。
3. 别用微信的「以文件形式发送到群」以外的中转（如收件箱转发）——中转服务可能重压 zip 导致文件名编码丢失。
