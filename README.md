# 挂机助手

本地看板 + 浏览器自动化的课程播放助手，支持优课（UOOC）和学习通（超星）两家平台。
提供 **Windows / macOS 双端免安装便携版**：双击即用、零命令行黑框、托盘/菜单栏常驻，打开就在独立 Edge 窗口接管播放。

<p>
  <b>平台</b>：Windows (x64) / macOS (Apple Silicon &amp; Intel)　<b>运行依赖</b>：仅需 Microsoft Edge（或 Chrome），无需安装 Python
</p>

---

## 便携版快速开始（推荐）

前往 **GitHub Releases** 下载对应系统的便携包：

### Windows
1. 下载 `autoplay-panel-vX.Y.Z-win-x64.zip` 并**全部解压**（解压后会得到一个完整的 `挂机助手/` 文件夹）。
2. 双击里面的 **`挂机助手.exe`** 即可启动：
   - 零黑框，自动在右下角系统托盘常驻图标；
   - 自动打开独立调试 Edge 窗口和本地看板；
   - 关掉看板后随时**再次双击图标**或**右键托盘 → 打开看板**即可唤起。

### macOS（支持 M 系列与 Intel）
1. 下载对应芯片的 `.dmg`（Apple Silicon 选 `mac-arm64`，Intel 选 `mac-x64`）。
2. 双击打开 `.dmg`，将 **`挂机助手.app`** 拖入 `Applications`（应用程序）文件夹，双击启动。
   - **首次打开如遇“无法验证开发者 / 已损坏”提示**：直接双击 DMG 里附带的 **`首次打不开点我.command`** 即可自动解除限制并打开。
   - 启动后图标常驻屏幕顶部菜单栏，可随时点击「打开看板 / 重启后台驱动 / 打开数据目录 / 彻底退出」。

### 退出与数据保留
- **彻底退出**：点击网页看板侧栏底部的 **「彻底退出」**，或点击托盘/菜单栏的 **「彻底退出」**，都会先保存当前进度，再依次安全停掉驱动、看板和专用调试浏览器。
- **升级不丢数据**：便携版默认将配置与进度存在系统应用数据目录（Win：`%LOCALAPPDATA%\挂机助手`，Mac：`~/Library/Application Support/挂机助手`），覆盖升级零丢失。
- **U 盘全便携模式**：若希望所有数据都随程序文件夹一起带走，只需在 `挂机助手.exe`（或 `.app`）同级目录放一个空文件 `portable.flag`。

---

## 核心能力

| 能力 | 说明 |
|---|---|
| 开箱即用 | 零黑框、托盘/菜单栏常驻、二次双击智能唤起、缺少浏览器时图形弹窗引导 |
| 自动播放 | 按目录顺序推进，跳过已完成/无视频节点 |
| 断点续接 | 以平台页面目录为准，打开即接着上次那节 |
| 倍速 | 优课 2.0 / 学习通 1.5，固定不浮动（防风控） |
| 讨论作答 | 抓题 → 生成答案 → 自动发帖；支持按成绩差额与定向精准讨论 |
| 风险识别 | 9010 人机验证、视频 9004、内容区 404 三类故障自动识别并停手 |
| 手机推送 | Bark / Server酱 / 企业微信 / PushDeer，只有真出事才推 |
| 彻底退出 | 网页端与托盘共用安全收工流程：先存进度，再停驱动 → 看板 → 专用浏览器 |
| 双实例 | 两个账号并行（`程序/multi.py`），各用各的数据目录和浏览器配置 |

---

## 目录结构

```
build_mac.command          macOS 本地一键打包脚本（输出 dist/*.dmg）
bump.py                    升版本 + 打 tag（唯一入口）
VERSION / CHANGELOG.md     版本号与更新记录
程序/                      全部核心代码
  launcher.py              统一启动入口（二次唤起、浏览器拉起、托盘托管）
  tray.py                  系统托盘（Win）与顶部菜单栏（Mac）常驻控制
  serve.py                 看板服务 + HTTP 接口
  driver.py                驱动主循环（翻节、判完成、防风控）
  exit.py                  安全退出流程
  sysplat.py               跨平台支撑层（浏览器、防休眠、原生图形弹窗）
  make_icons.py            零依赖双端图标生成器（.ico / .icns / tray）
  uooc_win.spec            Windows 绿色目录版 PyInstaller 配置
  uooc_mac.spec            macOS .app PyInstaller 配置
  platforms/               平台适配：uooc.py / chaoxing.py
  index.html               看板前端（样式全内联）
  tests/                   自写测试，直接 python3 跑，不依赖 pytest
scripts/                   辅助脚本（Windows 打包、Mac 解锁脚本、旧源码启动脚本归档）
文档/                      设计语言、平台差异、审计记录
```

---

## 构建与发布

### 1. 自动构建双端 Release（推荐）
推送 `v*` 标签或直接在 GitHub Actions 手动运行 `release-win-mac` 工作流，自动产出并发布：
- `autoplay-panel-vX.Y.Z-win-x64.zip`
- `autoplay-panel-vX.Y.Z-mac-arm64.dmg`
- `autoplay-panel-vX.Y.Z-mac-x64.dmg`

### 2. 本地打包
- **macOS**：在项目根目录双击或终端运行 `./build_mac.command`，产物输出到 `dist/`。
- **Windows**：在 Windows 电脑双击运行 `scripts\build_win.bat`，产物输出到 `dist\`。

### 3. 源码开发运行与版本管理
```bash
# 源码直接运行（无需打包，自动热重载）
python3 程序/launcher.py

# 跑测试
cd 程序 && python3 tests/test_exit.py && python3 tests/test_driver.py

# 升版本 + 同步版本号 + 打 tag（触发 GitHub Actions 自动发版）
python3 bump.py patch "修了 9010 识别误报"
```

---

## 声明

个人学习辅助工具，仅供自己已注册课程使用。使用前请确认所在平台的服务条款，自动化操作可能触发平台的异常检测。仓库中的平台适配逻辑仅用于读写自己账号下可见的页面内容。
