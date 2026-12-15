#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""原地更新与快捷方式同步回归测试（全程隔离临时目录，不碰真实程序和废纸篓）。

用法：python3 程序/tests/test_updater.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import types
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

PASS, FAIL = [], []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print("%s  %s%s" % ("PASS" if cond else "FAIL", name, ("  -> " + str(detail)) if detail else ""))


def _make_release_zip(zip_path, ver="1.31.0", top_dir="挂机助手-v1.31.0-微信版",
                      missing_file=None, bad_path=None):
    files = {
        "一键刷课.bat": "@echo off\r\necho NEW BAT %s\r\n" % ver,
        "一键退出.bat": "@echo off\r\necho NEW EXIT BAT %s\r\n" % ver,
        "一键刷课.command": "#!/bin/bash\necho NEW CMD %s\n" % ver,
        "一键退出.command": "#!/bin/bash\necho NEW EXIT CMD %s\n" % ver,
        "CHANGELOG.md": "## v%s\n- 新版测试\n" % ver,
        "程序/version.py": 'VERSION = "%s"\n' % ver,
        "程序/serve.py": "# new serve %s\n" % ver,
        "程序/driver.py": "# new driver %s\n" % ver,
        "程序/launcher.py": "# new launcher %s\n" % ver,
        "程序/index.html": "<html><title>%s</title></html>\n" % ver,
    }
    if missing_file and missing_file in files:
        del files[missing_file]
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for rel, content in files.items():
            arc = ("%s/%s" % (top_dir, rel)) if top_dir else rel
            zf.writestr(arc, content.encode("utf-8"))
        if bad_path:
            zf.writestr(bad_path, b"evil")


def main():
    tmp = tempfile.mkdtemp(prefix="updtest-")
    trash = os.path.join(tmp, "trash")
    os.makedirs(trash)
    old_trash_env = os.environ.get("AUTOPLAY_TRASH_DIR")
    os.environ["AUTOPLAY_TRASH_DIR"] = trash

    try:
        import updater
        import cleanup

        # 1. zip 完整性与内容自检
        good_zip = os.path.join(tmp, "good.zip")
        _make_release_zip(good_zip, ver="1.31.0")
        vr = updater.verify_zip_package(good_zip, os.path.join(tmp, "ext_good"))
        check("合法新版 zip 通过完整性与内容自检",
              vr["ok"] and vr["version"] == "1.31.0" and os.path.isfile(os.path.join(vr["payload_root"], "程序", "serve.py")),
              vr)

        # PyInstaller 打包版 zip（无 .py 文件，版本号从 _internal/CHANGELOG.md 兜底读取）
        frozen_zip = os.path.join(tmp, "frozen.zip")
        with zipfile.ZipFile(frozen_zip, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("挂机助手/开始刷课.bat", b"@echo off\r\n")
            zf.writestr("挂机助手/结束刷课.bat", b"@echo off\r\n")
            zf.writestr("挂机助手/程序/挂机助手.exe", b"MZ-FAKE-EXE")
            zf.writestr("挂机助手/程序/_internal/index.html", b"<html></html>")
            zf.writestr("挂机助手/程序/_internal/CHANGELOG.md",
                        "# 更新记录\n\n<!-- versions -->\n\n## v1.32.2 · 2026-12-09\n- 测试\n".encode("utf-8"))
        vr_frozen = updater.verify_zip_package(frozen_zip, os.path.join(tmp, "ext_frozen"))
        check("PyInstaller 打包版 zip 通过校验并从 CHANGELOG 兜底读出版本号",
              vr_frozen["ok"] and vr_frozen["version"] == "1.32.2"
              and os.path.isfile(os.path.join(vr_frozen["payload_root"], "程序", "挂机助手.exe")),
              vr_frozen)

        # 残缺 PyInstaller 打包版 zip（缺 _internal/index.html）应被拒绝
        frozen_bad = os.path.join(tmp, "frozen_bad.zip")
        with zipfile.ZipFile(frozen_bad, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("挂机助手/程序/挂机助手.exe", b"MZ-FAKE-EXE")
        frozen_err = ""
        try:
            updater.verify_zip_package(frozen_bad, os.path.join(tmp, "ext_frozen_bad"))
        except ValueError as e:
            frozen_err = str(e)
        check("缺 _internal/index.html 的残缺打包版 zip 被拒绝", "缺少关键文件" in frozen_err, frozen_err)

        # 残缺 zip 拒绝
        inc_zip = os.path.join(tmp, "incomplete.zip")
        _make_release_zip(inc_zip, ver="1.31.0", missing_file="程序/serve.py")
        inc_err = ""
        try:
            updater.verify_zip_package(inc_zip, os.path.join(tmp, "ext_inc"))
        except ValueError as e:
            inc_err = str(e)
        check("缺关键文件的残缺 zip 被拒绝", "serve.py" in inc_err, inc_err)

        # ZipSlip 路径穿越拒绝
        slip_zip = os.path.join(tmp, "slip.zip")
        _make_release_zip(slip_zip, ver="1.31.0", bad_path="../escape.txt")
        slip_err = ""
        try:
            updater.verify_zip_package(slip_zip, os.path.join(tmp, "ext_slip"))
        except ValueError as e:
            slip_err = str(e)
        check("ZipSlip 路径穿越压缩包被拒绝", "不安全路径" in slip_err, slip_err)

        # 非 zip 文件拒绝
        bad_zip = os.path.join(tmp, "notzip.zip")
        with open(bad_zip, "wb") as fh:
            fh.write(b"this is html error page")
        bad_err = ""
        try:
            updater.verify_zip_package(bad_zip, os.path.join(tmp, "ext_bad"))
        except ValueError as e:
            bad_err = str(e)
        check("损坏/非 zip 文件被拒绝", "合法的 zip" in bad_err, bad_err)

        # 2. Git 源码目录保护：默认禁止原地覆盖源码仓库
        git_dir = os.path.join(tmp, "repo_guard")
        os.makedirs(os.path.join(git_dir, ".git"))
        g_res = updater.start_inplace_upgrade(
            download_url="https://example.com/app.zip",
            asset_name="app.zip",
            install_root=git_dir,
        )
        check("Git 开发源码目录受到保护不被原地覆盖",
              (not g_res["ok"]) and g_res.get("mode") == "git_repo", g_res)

        # 3. 安全原地升级全流程模拟（旧版进废纸篓 + 新版放原位 + 保留用户进度设置）
        install_root = os.path.join(tmp, "挂机助手")
        old_prog = os.path.join(install_root, "程序")
        os.makedirs(old_prog)
        with open(os.path.join(old_prog, "version.py"), "w", encoding="utf-8") as fh:
            fh.write('VERSION = "1.30.3"\n')
        with open(os.path.join(old_prog, "serve.py"), "w", encoding="utf-8") as fh:
            fh.write("# old serve 1.30.3\n")
        with open(os.path.join(old_prog, "memory.json"), "w", encoding="utf-8") as fh:
            fh.write('{"current": "4.2 细胞分裂", "keep": true}')
        with open(os.path.join(old_prog, "settings.json"), "w", encoding="utf-8") as fh:
            fh.write('{"rate": 1.5}')
        with open(os.path.join(old_prog, "feedback.json"), "w", encoding="utf-8") as fh:
            fh.write('{"webhook": "https://example.com/hook"}')
        with open(os.path.join(install_root, "一键刷课.command"), "w", encoding="utf-8") as fh:
            fh.write("#!/bin/bash\necho OLD CMD\n")
        with open(os.path.join(install_root, "一键退出.command"), "w", encoding="utf-8") as fh:
            fh.write("#!/bin/bash\necho OLD EXIT\n")

        # 生成升级脚本（关闭 auto_restart，旧 PID 给 0 表示已退出）并真实执行
        stage_root = vr["payload_root"]
        sh_path, launch_cmd = updater.generate_upgrade_script(
            stage_root=stage_root,
            install_root=install_root,
            current_pid=0,
            current_version="1.30.3",
            new_version="1.31.0",
            platform_name="macos",
            script_dir=os.path.join(tmp, "upg_runner"),
            auto_restart=False,
        )
        run_r = subprocess.run(launch_cmd, capture_output=True, text=True, timeout=20)
        check("独立原地升级脚本执行成功", run_r.returncode == 0, (run_r.returncode, run_r.stderr))

        with open(os.path.join(install_root, "程序", "version.py"), "r", encoding="utf-8") as fh:
            new_ver_txt = fh.read()
        with open(os.path.join(install_root, "一键刷课.command"), "r", encoding="utf-8") as fh:
            new_cmd_txt = fh.read()
        check("原位程序目录已升级为新版 v1.31.0", '1.31.0' in new_ver_txt, new_ver_txt.strip())
        check("原位根目录启动器已同步为新版", 'NEW CMD 1.31.0' in new_cmd_txt, new_cmd_txt.strip())

        # 用户数据 100% 保留
        check("用户刷课进度 memory.json 完整保留",
              "4.2 细胞分裂" in open(os.path.join(install_root, "程序", "memory.json"), encoding="utf-8").read())
        check("用户偏好 settings.json 完整保留",
              "1.5" in open(os.path.join(install_root, "程序", "settings.json"), encoding="utf-8").read())
        check("用户反馈配置 feedback.json 完整保留",
              "example.com/hook" in open(os.path.join(install_root, "程序", "feedback.json"), encoding="utf-8").read())

        # 旧版整组移入了废纸篓
        trash_items = os.listdir(trash)
        old_trash = [x for x in trash_items if x.startswith("挂机助手-旧版-v1.30.3-")]
        check("旧版程序目录和启动器已移入废纸篓（可捞回）",
              len(old_trash) == 1
              and os.path.isfile(os.path.join(trash, old_trash[0], "程序", "serve.py"))
              and os.path.isfile(os.path.join(trash, old_trash[0], "一键退出.command")),
              trash_items)

        # 4. macOS 桌面软链同步更新（只更新挂机助手的启动器/关闭器，不动其他软链）
        fake_old_dir = os.path.join(tmp, "挂机助手-v1.29.0-微信版")
        os.makedirs(fake_old_dir)
        old_start = os.path.join(fake_old_dir, "一键刷课.command")
        old_exit = os.path.join(fake_old_dir, "一键退出.command")
        for fp in (old_start, old_exit):
            with open(fp, "w", encoding="utf-8") as fh:
                fh.write("#!/bin/bash\n")

        other_file = os.path.join(tmp, "other_tool.command")
        with open(other_file, "w", encoding="utf-8") as fh:
            fh.write("#!/bin/bash\n")

        fake_desktop = os.path.join(tmp, "Desktop")
        os.makedirs(fake_desktop)
        lnk_start = os.path.join(fake_desktop, "挂机助手启动.command")
        lnk_exit = os.path.join(fake_desktop, "一键退出.command")
        lnk_other = os.path.join(fake_desktop, "别的应用.command")
        os.symlink(old_start, lnk_start)
        os.symlink(old_exit, lnk_exit)
        os.symlink(other_file, lnk_other)

        mac_sync = updater.sync_macos_links(
            new_root=install_root,
            old_roots=[fake_old_dir],
            scan_dirs=[fake_desktop],
            check_alias=False,
        )
        check("macOS 桌面启动器与关闭器软链全部同步更新",
              mac_sync["ok"] and len(mac_sync["updated"]) == 2, mac_sync)
        check("桌面启动器已指向新版路径",
              os.path.realpath(lnk_start) == os.path.realpath(os.path.join(install_root, "一键刷课.command")))
        check("桌面关闭器已指向新版路径",
              os.path.realpath(lnk_exit) == os.path.realpath(os.path.join(install_root, "一键退出.command")))
        check("无关应用的桌面软链未被触碰",
              os.path.realpath(lnk_other) == os.path.realpath(other_file))

        # 5. Windows .lnk 快捷方式同步（mock PowerShell runner）
        win_calls = []

        def mock_win_runner(cmd, env=None):
            win_calls.append((cmd, env))
            out = json.dumps({
                "ok": True,
                "updated": [
                    {"shortcut": r"C:\Users\u\Desktop\一键刷课.lnk",
                     "old_target": r"D:\挂机助手-v1.29\一键刷课.bat",
                     "new_target": os.path.join(install_root, "一键刷课.bat")},
                    {"shortcut": r"C:\Users\u\Start Menu\一键退出.lnk",
                     "old_target": r"D:\挂机助手-v1.29\一键退出.bat",
                     "new_target": os.path.join(install_root, "一键退出.bat")},
                ],
                "unchanged": [],
                "errors": [],
            })
            return types.SimpleNamespace(returncode=0, stdout=out, stderr="")

        win_sync = updater.sync_windows_shortcuts(
            new_root=install_root,
            old_roots=[fake_old_dir],
            scan_dirs=[fake_desktop],
            runner=mock_win_runner,
        )
        check("Windows 快捷方式同步正确调用 PowerShell 并解析结果",
              win_sync["ok"] and len(win_sync["updated"]) == 2 and len(win_calls) == 1, win_sync)
        ps_txt = win_calls[0][0][-1]
        check("Windows 快捷方式脚本只处理白名单启动器与关闭器",
              "一键刷课.bat" in ps_txt and "一键退出.bat" in ps_txt and "出问题点这个.bat" in ps_txt)

        # 6. Windows 升级脚本生成与 macOS DMG .app 升级脚本生成校验
        win_ps, _ = updater.generate_upgrade_script(
            stage_root=stage_root, install_root=install_root, current_pid=12345,
            current_version="1.30.3", new_version="1.31.0", platform_name="windows",
            script_dir=os.path.join(tmp, "win_runner"),
        )
        win_ps_txt = open(win_ps, encoding="utf-8-sig").read()
        check("Windows 升级脚本走回收站且同步刷新快捷方式",
              "SendToRecycleBin" in win_ps_txt and "WScript.Shell" in win_ps_txt and "一键刷课.bat" in win_ps_txt)

        fake_dmg = os.path.join(tmp, "挂机助手-v1.31.0-mac.dmg")
        with open(fake_dmg, "wb") as fh:
            fh.write(b"0" * (128 * 1024))
        dmg_sh, _ = updater.generate_upgrade_script(
            stage_root=tmp, install_root="/Applications/挂机助手.app", current_pid=12345,
            current_version="1.30.3", new_version="1.31.0", platform_name="macos",
            dmg_path=fake_dmg, app_bundle_dst="/Applications/挂机助手.app",
            script_dir=os.path.join(tmp, "dmg_runner"),
        )
        dmg_sh_txt = open(dmg_sh, encoding="utf-8").read()
        check("macOS DMG 脚本覆盖 /Applications/挂机助手.app 并移旧版入废纸篓",
              "hdiutil attach" in dmg_sh_txt and "ditto" in dmg_sh_txt and "/Applications/挂机助手.app" in dmg_sh_txt)

        # 7. start_inplace_upgrade 异步/同步回调流程 mock 验证
        spawned_cmds = []
        exited = []

        def mock_dl(url, dest, progress_cb=None):
            shutil.copy2(good_zip, dest)
            if progress_cb:
                progress_cb(1024, 1024, 100)
            return 1024

        res_upg = updater.start_inplace_upgrade(
            download_url="https://example.com/挂机助手-v1.31.0-微信版.zip",
            asset_name="挂机助手-v1.31.0-微信版.zip",
            target_version="1.31.0",
            install_root=install_root,
            on_before_exit=lambda: exited.append(True),
            downloader=mock_dl,
            spawner=lambda cmd: spawned_cmds.append(cmd),
            run_sync=True,
        )
        check("start_inplace_upgrade 端到端编排成功（下载->校验->拉起脚本->优雅退出）",
              res_upg["ok"] and len(spawned_cmds) == 1 and len(exited) == 1, res_upg)

        # 8. cleanup.scan() 识别同级遗留旧版已解压文件夹，且可一键移入废纸篓
        parent_dir = os.path.join(tmp, "workspace_parent")
        cur_app = os.path.join(parent_dir, "挂机助手-v1.31.0-微信版")
        old_app = os.path.join(parent_dir, "挂机助手-v1.28.0-微信版")
        other_dir = os.path.join(parent_dir, "挂机助手笔记")  # 不是程序目录，不应误报
        for d in (os.path.join(cur_app, "程序"), os.path.join(old_app, "程序"), other_dir):
            os.makedirs(d)
        with open(os.path.join(old_app, "一键刷课.bat"), "w", encoding="utf-8") as fh:
            fh.write("@echo off\n")
        with open(os.path.join(old_app, "程序", "version.py"), "w", encoding="utf-8") as fh:
            fh.write('VERSION = "1.28.0"\n')

        sc = cleanup.scan(here=os.path.join(cur_app, "程序"), root=cur_app, cur_ver="1.31.0")
        old_dirs = [it for it in sc["items"] if it["kind"] == "old_dir"]
        check("cleanup.scan 识别同级旧版已解压文件夹且不误伤当前目录与普通目录",
              len(old_dirs) == 1 and old_dirs[0]["name"] == "挂机助手-v1.28.0-微信版", sc["items"])
        cnt, freed, errs = cleanup.delete(["挂机助手-v1.28.0-微信版"])
        check("cleanup.delete 将旧版已解压文件夹移入废纸篓",
              cnt == 1 and not errs and not os.path.exists(old_app)
              and os.path.isdir(os.path.join(trash, "挂机助手-v1.28.0-微信版")), (cnt, errs))

        # 8) 云更新配置清洗、保留未传 manifest_url、镜像剥离与中文限流报错
        check("仓库链接清洗支持 releases 网址与 .git 后缀",
              updater._normalize_repo("https://github.com/taitou1234/autoplay-panel/releases/latest") == "taitou1234/autoplay-panel"
              and updater._normalize_repo("http://github.com/taitou1234/autoplay-panel.git") == "taitou1234/autoplay-panel")
        check("剥离加速镜像前缀后正确还原 GitHub 直链",
              updater._strip_mirror("https://gh-proxy.com/https://github.com/a/b/releases/download/v1/x.zip", "https://gh-proxy.com/")
              == "https://github.com/a/b/releases/download/v1/x.zip")
        check("友好展示文件名自动补齐被 GitHub 删掉的中文前缀",
              updater._friendly_asset_name("-v1.31.3-mac-arm64.dmg") == "挂机助手-v1.31.3-mac-arm64.dmg"
              and updater._friendly_asset_name("AutoPlay-v1.31.4-win-x64.zip") == "AutoPlay-v1.31.4-win-x64.zip")
        check("GitHub 403 限流报错翻译为直白中文",
              "限流" in updater._humanize_net_err("HTTP Error 403: rate limit exceeded"))
        old_conf_path = updater.CONF_PATH
        try:
            updater.CONF_PATH = os.path.join(tmp, "update_test.json")
            ok1, c1 = updater.save_conf(repo="https://github.com/taitou1234/autoplay-panel/releases",
                                        manifest_url="https://example.com/manifest.json",
                                        mirror="https://gh-proxy.com/")
            ok2, c2 = updater.save_conf(repo="taitou1234/autoplay-panel", manifest_url=None, mirror="")
            ok_bad, c_bad = updater.save_conf(repo="invalid-repo-only", mirror="")
            check("save_conf 不传 manifest_url 时保留原有自定义清单且拒绝坏格式仓库",
                  ok1 and ok2 and c2.get("manifest_url") == "https://example.com/manifest.json"
                  and (not ok_bad) and bool(c_bad.get("error")), (ok1, ok2, c2, ok_bad, c_bad))
        finally:
            updater.CONF_PATH = old_conf_path

        # 9) 多线程 Range 分片并发下载 + 不支持 Range 回退单线程
        import hashlib, http.server, threading
        blob = (b"AUTOPLAY-RANGE-TEST-0123456789ABCDEF" * 35000)  # ~1.26 MB
        blob_sha = hashlib.sha256(blob).hexdigest()
        range_hits = [0]

        class _RangeHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass
            def do_GET(self):
                if self.path == "/ranged.bin":
                    rng = self.headers.get("Range") or ""
                    if rng.startswith("bytes="):
                        range_hits[0] += 1
                        s_str, e_str = rng[6:].split("-", 1)
                        s = int(s_str)
                        e = int(e_str) if e_str else (len(blob) - 1)
                        chunk = blob[s:e + 1]
                        self.send_response(206)
                        self.send_header("Accept-Ranges", "bytes")
                        self.send_header("Content-Range", f"bytes {s}-{e}/{len(blob)}")
                        self.send_header("Content-Length", str(len(chunk)))
                        self.end_headers()
                        self.wfile.write(chunk)
                        return
                    self.send_response(200)
                    self.send_header("Accept-Ranges", "bytes")
                    self.send_header("Content-Length", str(len(blob)))
                    self.end_headers()
                    self.wfile.write(blob)
                else:
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(blob)))
                    self.end_headers()
                    try:
                        self.wfile.write(blob)
                    except (BrokenPipeError, ConnectionResetError):
                        pass

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _RangeHandler)
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            out1 = os.path.join(tmp, "dl_ranged.bin")
            n1 = updater.download_file(f"http://127.0.0.1:{port}/ranged.bin", out1, workers=4)
            sha1 = hashlib.sha256(open(out1, "rb").read()).hexdigest()
            check("4线程 Range 分片下载合并后 SHA256 与源文件 100% 一致",
                  n1 == len(blob) and sha1 == blob_sha and range_hits[0] >= 5, (n1, range_hits[0]))

            out2 = os.path.join(tmp, "dl_plain.bin")
            n2 = updater.download_file(f"http://127.0.0.1:{port}/plain.bin", out2, workers=4)
            sha2 = hashlib.sha256(open(out2, "rb").read()).hexdigest()
            check("不支持 Range 的服务器自动平滑回退单线程下载",
                  n2 == len(blob) and sha2 == blob_sha, n2)
        finally:
            srv.shutdown()
            srv.server_close()

        # ---- 版本比较：2026-12-12 修的两个「反复提示更新」路径 ----
        ver_cases = [
            ("1.33.4", "v1.33.4.0", 0, "4 位补零不该判新版"),
            ("1.33.4", "v1.33.4-build2026", 0, "后缀数字不算版本段"),
            ("1.33.4", "release-1.33.4", 0, "带非数字前缀的同版本"),
            ("1.33.4", "v1.33.5", -1, "真新版"),
            ("1.33.4", "v1.33.3", 1, "本地更新"),
            ("1.9.0", "v1.10.0", -1, "两位数按数值比不按字符串"),
            ("1.33.4", "", 1, "空版本当 0.0.0"),
        ]
        for cur, latest, exp, note in ver_cases:
            got = updater.compare_ver(cur, latest)
            check("compare_ver(%s, %s)==%d（%s）" % (cur or '""', latest or '""', exp, note),
                  got == exp, got)
        check("parse_ver 不把后缀数字当第 4 段",
              updater.parse_ver("1.33.4-build2026") == (1, 33, 4),
              updater.parse_ver("1.33.4-build2026"))

        # ---- 安装包文件名：外部可控 asset_name 不能穿越出临时目录 ----
        wd = tempfile.mkdtemp(prefix="pkgname-")
        evil = ["../../evil.zip", "..\\..\\evil.zip", "/etc/passwd",
                "C:\\Windows\\evil.zip", "..", ".", "", "a/b/c.zip"]
        escaped = []
        for name in evil:
            got = updater.safe_pkg_name(name, ".zip")
            p = os.path.abspath(os.path.join(wd, got))
            if os.path.dirname(p) != os.path.abspath(wd):
                escaped.append((name, got, p))
        check("asset_name 路径穿越全部被收敛在临时目录内", not escaped, escaped)
        check("正常安装包名保持原样",
              updater.safe_pkg_name("挂机助手-v1.33.9-微信版.zip", ".zip") == "挂机助手-v1.33.9-微信版.zip")
        check("非安装包扩展名被替换成 update.zip",
              updater.safe_pkg_name("说明.txt", ".zip") == "update.zip")
        shutil.rmtree(wd, ignore_errors=True)

        # ---- DMG 结构校验：截断包必须拦在安装之前 ----
        dmg_dir = tempfile.mkdtemp(prefix="dmg-")
        try:
            def _mk(name, size, tail):
                p = os.path.join(dmg_dir, name)
                with open(p, "wb") as f:
                    f.write(b"\x00" * (size - len(tail)) + tail)
                return p

            good_dmg = _mk("good.dmg", 2 * 1024 * 1024, b"koly" + b"\x00" * 508)
            trunc_dmg = _mk("trunc.dmg", 2 * 1024 * 1024, b"\x00" * 512)
            tiny_dmg = _mk("tiny.dmg", 100, b"koly" + b"\x00" * 96)
            r = updater.verify_dmg_package(good_dmg)
            check("正常 dmg（末尾 koly 签名）通过校验", r["ok"] is True, r)
            for p, note in ((trunc_dmg, "够大但无 koly 的截断包"),
                            (tiny_dmg, "100 字节的文件"),
                            (os.path.join(dmg_dir, "不存在.dmg"), "路径不存在")):
                try:
                    updater.verify_dmg_package(p)
                    check("dmg 校验应拒绝%s" % note, False)
                except ValueError:
                    check("dmg 校验拒绝%s" % note, True)
        finally:
            shutil.rmtree(dmg_dir, ignore_errors=True)

        # ---- 下载短读：服务器声明长度与实际字节不符必须报错 ----
        blob_short = b"X" * 5000

        class _ShortHandler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Length", str(len(blob_short)))
                self.end_headers()
                if self.path.startswith("/short"):
                    self.wfile.write(blob_short[:2000])   # 声明 5000 只给 2000
                else:
                    self.wfile.write(blob_short)
                self.wfile.flush()
                self.close_connection = True

            def log_message(self, *a):
                pass

        ssrv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _ShortHandler)
        sport = ssrv.server_address[1]
        threading.Thread(target=ssrv.serve_forever, daemon=True).start()
        try:
            okp = os.path.join(tmp, "dl_ok.bin")
            n = updater.download_file("http://127.0.0.1:%d/ok.bin" % sport, okp, workers=1)
            check("完整下载字节数一致", n == len(blob_short) and os.path.getsize(okp) == len(blob_short), n)
            try:
                updater.download_file("http://127.0.0.1:%d/short.bin" % sport,
                                      os.path.join(tmp, "dl_short.bin"), workers=1)
                check("下载短读必须报错", False)
            except ValueError as exc:
                check("下载短读报错并带字节数", "应为 5000" in str(exc), str(exc))
        finally:
            ssrv.shutdown()
            ssrv.server_close()

        # ---- macOS 绿色目录升级失败必须回滚（2026-12-12 修） ----
        # 脚本流程是「先 mv 旧版进废纸篓 → 再 cp 新版」。原来 set -e 下 cp 失败直接中止，
        # 安装目录只剩根启动器、程序/ 没了，也不重启。现在有 ERR trap 回滚。
        if not sys.platform.startswith("win"):
            def _upgrade_case(tag, new_files, expect_rc):
                base = tempfile.mkdtemp(prefix="upg-%s-" % tag)
                install = os.path.join(base, "install")
                stage = os.path.join(base, "stage")
                os.makedirs(os.path.join(install, "程序"))
                os.makedirs(os.path.join(stage, "程序"))
                for fn, body in (("launcher.py", "old"), ("version.py", "old"),
                                 ("memory.json", '{"keep":1}')):
                    with open(os.path.join(install, "程序", fn), "w", encoding="utf-8") as f:
                        f.write(body)
                for fn in new_files:
                    with open(os.path.join(stage, "程序", fn), "w", encoding="utf-8") as f:
                        f.write("new")
                sp, cmd = updater.generate_upgrade_script(
                    stage, install, 0, "1.33.8", "1.33.9",
                    platform_name="macos", script_dir=os.path.join(base, "s"),
                    auto_restart=False)
                syn = subprocess.run(["bash", "-n", sp], capture_output=True, text=True)
                run = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
                prog = os.path.join(install, "程序")
                files = sorted(os.listdir(prog)) if os.path.isdir(prog) else []
                shutil.rmtree(base, ignore_errors=True)
                return syn.returncode, run.returncode, files

            syn_rc, rc, files = _upgrade_case("ok", ["launcher.py", "version.py", "serve.py"], 0)
            check("macOS 升级脚本 bash 语法合法", syn_rc == 0)
            check("macOS 升级成功时新版完整落到原位", rc == 0 and "serve.py" in files, (rc, files))

            for missing in ("launcher.py", "version.py"):
                new_files = [f for f in ("launcher.py", "version.py", "serve.py") if f != missing]
                syn_rc, rc, files = _upgrade_case("bad" + missing[0], new_files, 1)
                check("新版缺 %s 时升级中止并回滚旧版" % missing,
                      rc != 0 and "launcher.py" in files and "version.py" in files
                      and "memory.json" in files,
                      (rc, files))

    finally:
        if old_trash_env is None:
            os.environ.pop("AUTOPLAY_TRASH_DIR", None)
        else:
            os.environ["AUTOPLAY_TRASH_DIR"] = old_trash_env
        shutil.rmtree(tmp, ignore_errors=True)

    # ---- 更新包 SHA256 校验（P1：镜像被投毒时唯一的拦网）----
    import hashlib as _hashlib
    h64 = "a" * 64
    parsed = updater.parse_sha256sums(
        "# 注释\n%s  pkg-v1.zip\n%s *mac.dmg\nbad line\n\n%s\n" % (h64, "b" * 64, "c" * 64))
    check("SHA256SUMS 解析：普通/二进制模式/坏行", parsed == {
        "pkg-v1.zip": h64, "mac.dmg": "b" * 64}, parsed)

    real_bytes = b"hello-autoplay-package"
    _hash_tmp = tempfile.mkdtemp(prefix="updhash-")
    pkg = os.path.join(_hash_tmp, "pkg.zip")
    with open(pkg, "wb") as f:
        f.write(real_bytes)
    good = _hashlib.sha256(real_bytes).hexdigest()
    st, _m = updater.verify_file_sha256(pkg, {"pkg.zip": good}, "pkg.zip")
    check("SHA256 一致 → ok", st == "ok", st)
    st2, m2 = updater.verify_file_sha256(pkg, {"pkg.zip": "0" * 64}, "pkg.zip")
    check("SHA256 不一致 → mismatch（拒绝升级）", st2 == "mismatch" and "期望" in m2, (st2, m2))
    st3, _m3 = updater.verify_file_sha256(pkg, {"别的.zip": good}, "pkg.zip")
    check("校验表里没这个文件 → absent（不阻断）", st3 == "absent", st3)

    nm, u = updater._find_sums_asset([
        {"name": "挂机助手-v1.zip", "browser_download_url": "https://x/a.zip"},
        {"name": "SHA256SUMS.txt", "browser_download_url": "https://x/SHA256SUMS.txt"}])
    check("从 release 资产里认出校验和文件", nm == "SHA256SUMS.txt" and u.endswith(".txt"), (nm, u))
    check("没有校验和资产时返回空", updater._find_sums_asset(
        [{"name": "a.zip", "browser_download_url": "u"}]) == ("", ""))

    sums, note = updater.fetch_sha256sums(repo="no-such-user-xyz/no-such-repo-xyz",
                                          tag="9.9.9", timeout=2)
    check("取不到校验文件时降级为空表 + 说明（不抛、不阻断）",
          sums == {} and "没取到" in note, note)

    # 2026-12-15：CI 现算的 SHA256SUMS 是挂在 Release 资产上的（不会提交进仓库），
    # 所以取校验和必须先试 releases/download/<tag>/SHA256SUMS，再回退 raw 域名。
    tried = []

    class _FakeResp:
        def __init__(self, raw):
            self._raw = raw
        def read(self):
            return self._raw
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False

    real_open = updater.urllib.request.urlopen

    def _fake_open(req, *a, **kw):
        u = req if isinstance(req, str) else req.full_url
        tried.append(u)
        if "/releases/download/" in u and u.endswith("/SHA256SUMS"):
            return _FakeResp(("%s  AutoPlay-v1.2.3-win-x64.zip\n" % h64).encode())
        raise OSError("not found")

    updater.urllib.request.urlopen = _fake_open
    try:
        sums2, _note2 = updater.fetch_sha256sums(repo="a/b", tag="1.2.3", timeout=1)
    finally:
        updater.urllib.request.urlopen = real_open
    check("优先取 Release 资产的 SHA256SUMS（tag 自动补 v）",
          sums2 == {"autoplay-v1.2.3-win-x64.zip": h64}
          and tried and tried[0] == "https://github.com/a/b/releases/download/v1.2.3/SHA256SUMS",
          (sums2, tried[:2]))

    shutil.rmtree(_hash_tmp, ignore_errors=True)

    print("\n结果：%s" % ("全部通过 (%d)" % len(PASS) if not FAIL
                         else "失败 %d 项: %s" % (len(FAIL), ", ".join(FAIL))))
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
