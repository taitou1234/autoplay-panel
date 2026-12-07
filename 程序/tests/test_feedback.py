#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""用户反馈模块回归测试：脱敏过滤、摘要收集、多 Webhook 构造与 mock 发送、serve 路由。

用法：python3 程序/tests/test_feedback.py
"""
import json
import os
import shutil
import sys
import tempfile
import threading
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

PASS, FAIL = [], []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print("%s  %s%s" % ("PASS" if cond else "FAIL", name, ("  -> " + str(detail)) if detail else ""))


def main():
    tmp = tempfile.mkdtemp(prefix="fbtest-")
    old_data_dir = os.environ.get("AUTOPLAY_DATA_DIR")
    old_env_hook = os.environ.get("AUTOPLAY_FEEDBACK_WEBHOOK")
    old_env_type = os.environ.get("AUTOPLAY_FEEDBACK_TYPE")
    old_env_sec = os.environ.get("AUTOPLAY_FEEDBACK_SECRET")
    os.environ["AUTOPLAY_DATA_DIR"] = tmp
    for k in ("AUTOPLAY_FEEDBACK_WEBHOOK", "AUTOPLAY_FEEDBACK_TYPE", "AUTOPLAY_FEEDBACK_SECRET"):
        os.environ.pop(k, None)

    try:
        import sysplat
        sysplat._appdir_cache.clear()
        import feedback

        # 1. 敏感信息严格脱敏
        dirty = "\n".join([
            "Cookie: JSESSIONID=ABC123456; vc3=secretvc3; uf=myufvalue; _d=999",
            "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.supersecret",
            '{"password": "MyPassword123", "sendkey": "SCT1234567890abcdef", "token": "tok_999"}',
            "密码：hello_pwd_888",
            "hook1=https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=wecom-secret-key-999",
            "hook2=https://open.feishu.cn/open-apis/bot/v2/hook/feishu-secret-uuid-888",
            "bark=https://api.day.app/MyBarkDeviceKey123/push",
            "path=/Users/alice/Projects/test and C:\\Users\\Bob\\Desktop\\run.bat",
            "url=https://example.com/study?chapterId=123&enc=secretencval999",
        ])
        clean = feedback.sanitize_text(dirty)
        for leaked in ("ABC123456", "secretvc3", "myufvalue", "supersecret",
                       "MyPassword123", "SCT1234567890abcdef", "tok_999",
                       "hello_pwd_888", "wecom-secret-key-999", "feishu-secret-uuid-888",
                       "MyBarkDeviceKey123", "/Users/alice/", "C:\\Users\\Bob\\", "secretencval999"):
            check("脱敏已清除: %s" % leaked, leaked not in clean, clean[:220])
        check("脱敏保留非敏感 chapterId", "chapterId=123" in clean, clean)

        # 2. 诊断摘要收集（含 status.json + driver.log + 前端报错，且全部脱敏）
        with open(os.path.join(tmp, "status.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "platform": "学习通",
                "running": True,
                "paused": False,
                "connected": True,
                "play_state": "playing",
                "course_name": "普通生物学",
                "memory": {"current": "4.2 细胞分裂"},
                "failures": {"4.2 细胞分裂": "视频已播完但任务点未确认,已跳过"},
            }, fh, ensure_ascii=False)
        with open(os.path.join(tmp, "driver.log"), "w", encoding="utf-8") as fh:
            fh.write("10:00:01 normal line\n")
            fh.write("10:00:02 [异常] 请求失败 Cookie: JSESSIONID=SECRET_COOKIE_XYZ\n")
            fh.write("10:00:03 [核验] 跳过异常任务: 4.2 细胞分裂\n")

        summary = feedback.collect_summary(
            board="work",
            client_errors=["[10:00:05][error] fetch failed token=FE_SECRET_TOKEN_777"],
            include_logs=True,
            app_dir=tmp,
        )
        check("摘要包含版本号与当前板块", summary["version"] == feedback.CURRENT_VERSION and summary["board"] == "work")
        check("摘要包含后端异常关键行", "4.2 细胞分裂" in summary["text"])
        check("摘要中后端 Cookie 已脱敏", "SECRET_COOKIE_XYZ" not in summary["text"])
        check("摘要中前端 Token 已脱敏", "FE_SECRET_TOKEN_777" not in summary["text"])

        # 3. 未配置 Webhook 时给出兜底诊断包，不报错崩溃
        r_nohook = feedback.send_feedback(
            category="刷课异常",
            description="第 4 章任务点刷不了",
            contact="wx_test",
            attach_summary=True,
            board="work",
            app_dir=tmp,
        )
        check("未配 Webhook 返回 no_webhook=True 且带兜底文本",
              (not r_nohook["ok"]) and r_nohook.get("no_webhook") and "第 4 章任务点刷不了" in r_nohook.get("fallback_text", ""))

        # 4. 配置保存与自动类型识别
        feishu_url = "https://open.feishu.cn/open-apis/bot/v2/hook/test-hook-id"
        bitable_url = "https://www.feishu.cn/base/automation/webhook/event/abc123"
        wecom_url = "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=test-wecom-key"
        check("自动识别飞书机器人", feedback.detect_webhook_type(feishu_url) == "feishu")
        check("自动识别飞书多维表格", feedback.detect_webhook_type(bitable_url) == "feishu_bitable")
        check("自动识别企业微信", feedback.detect_webhook_type(wecom_url) == "wecom")
        check("自动识别通用 JSON", feedback.detect_webhook_type("https://my.server.dev/hook") == "generic")

        ok_s, _ = feedback.save_conf(webhook=feishu_url, webhook_type="auto", sign_secret="sec123")
        check("保存本地配置成功", ok_s)
        pc = feedback.public_conf()
        check("public_conf 识别为已配置且带签名且不回显明文",
              pc["configured"] and pc["has_secret"] and not pc["from_env"] and pc["webhook"] == "")

        # 4.1 增量保存留空不误清空原 Webhook 与签名密钥
        ok_s2, _ = feedback.save_conf(webhook="", webhook_type="feishu", sign_secret="")
        conf_after = feedback.load_conf()
        check("留空保存不会清空原 Webhook 与签名密钥",
              ok_s2 and conf_after["webhook"] == feishu_url and conf_after["sign_secret"] == "sec123"
              and conf_after["webhook_type"] == "feishu")
        if not os.name == "nt":
            st_mode = os.stat(os.path.join(tmp, "feedback.json")).st_mode & 0o777
            check("feedback.json 权限为仅当前用户可读(0600)", st_mode == 0o600, oct(st_mode))

        # 4.2 SSRF 防护：拦截本机、局域网、IPv6 映射地址及带凭据 URL
        for bad_u in (
            "http://127.0.0.1:9222/json",
            "http://localhost:8787/control",
            "http://192.168.1.1/hook",
            "http://10.0.0.5/hook",
            "http://169.254.169.254/latest/meta-data/",
            "http://[::1]:8787/hook",
            "http://[::ffff:127.0.0.1]:9222/hook",
            "https://user:pass@open.feishu.cn/open-apis/bot/v2/hook/abc",
        ):
            ok_bad, _ = feedback.save_conf(webhook=bad_u)
            check("SSRF 拦截非法 Webhook: %s" % bad_u, not ok_bad)

        # 4.3 补充脱敏：Windows 正斜杠路径与 JWT 令牌
        extra_clean = feedback.sanitize_text(
            "path=C:/Users/ZhangSan/Desktop/a.txt jwt=eyJhbGciOiJIUzI1NiJ9.eyJ1aWQiOiIxMjM0NTYifQ.sig123456789"
        )
        check("Windows 正斜杠用户路径已脱敏", "ZhangSan" not in extra_clean, extra_clean)
        check("JWT 令牌已脱敏", "eyJhbGciOiJIUzI1NiJ9" not in extra_clean, extra_clean)

        # 5. Mock 发送：飞书机器人（带签名）/ 飞书多维表格 / 企业微信 / 钉钉加签 / 频率限制 / 业务失败
        feedback.reset_rate_limit()
        sent = []

        def mock_post_ok(url, payload, timeout=10):
            sent.append((url, payload))
            return 200, json.dumps({"code": 0, "msg": "success"})

        r_feishu = feedback.send_feedback(
            category="刷课异常",
            description="第 4 章一直跳回",
            attach_summary=True,
            board="work",
            poster=mock_post_ok,
            app_dir=tmp,
        )
        check("飞书机器人 mock 直推成功", r_feishu["ok"] and r_feishu.get("webhook_type") == "feishu", r_feishu)
        check("飞书请求体包含 msg_type 与签名 sign",
              sent[-1][1].get("msg_type") == "text" and bool(sent[-1][1].get("sign")))

        # 5.1 冷却期内连点必须被限流拦截
        r_rl = feedback.send_feedback(
            category="刷课异常",
            description="紧接着再发一条",
            poster=mock_post_ok,
            app_dir=tmp,
        )
        check("冷却期内连点触发限流保护", (not r_rl["ok"]) and bool(r_rl.get("rate_limited")), r_rl)

        r_bt = feedback.send_feedback(
            category="建议反馈",
            description="希望能导出 CSV",
            webhook_override=bitable_url,
            poster=mock_post_ok,
            app_dir=tmp,
            bypass_rate_limit=True,
        )
        check("飞书多维表格 mock 直推成功",
              r_bt["ok"] and r_bt.get("webhook_type") == "feishu_bitable" and sent[-1][1].get("category") == "建议反馈")

        def mock_post_wecom_ok(url, payload, timeout=10):
            sent.append((url, payload))
            return 200, json.dumps({"errcode": 0, "errmsg": "ok"})

        r_wc = feedback.send_feedback(
            category="答题问题",
            description="填空题识别少一空",
            webhook_override=wecom_url,
            poster=mock_post_wecom_ok,
            app_dir=tmp,
            bypass_rate_limit=True,
        )
        check("企业微信 mock 直推成功",
              r_wc["ok"] and r_wc.get("webhook_type") == "wecom" and sent[-1][1].get("msgtype") == "markdown")

        # 5.2 钉钉机器人加签（URL 自动附加 timestamp 与 sign）
        ding_url = "https://oapi.dingtalk.com/robot/send?access_token=test-ding-tok"
        r_ding = feedback.send_feedback(
            category="建议反馈",
            description="钉钉加签测试",
            webhook_override=ding_url,
            sign_secret_override="SEC_ding_secret_123",
            poster=mock_post_wecom_ok,
            app_dir=tmp,
            bypass_rate_limit=True,
        )
        check("钉钉机器人加签 URL 含 timestamp 与 sign",
              r_ding["ok"] and "timestamp=" in sent[-1][0] and "sign=" in sent[-1][0], sent[-1][0])

        def mock_post_biz_err(url, payload, timeout=10):
            return 200, json.dumps({"code": 19021, "msg": "sign match fail"})

        r_berr = feedback.send_feedback(
            category="刷课异常",
            description="测试签名错误",
            poster=mock_post_biz_err,
            app_dir=tmp,
            bypass_rate_limit=True,
        )
        check("飞书业务码非 0 正确识别为失败并给兜底",
              (not r_berr["ok"]) and "19021" in r_berr["msg"] and bool(r_berr.get("fallback_text")))

        # 6. 环境变量优先且不在 public_conf 暴露原文
        os.environ["AUTOPLAY_FEEDBACK_WEBHOOK"] = "https://my.env.hook/secret-path-888"
        pc_env = feedback.public_conf()
        check("环境变量优先生效且不回显明文",
              pc_env["configured"] and pc_env["from_env"] and pc_env["webhook"] == "")

        # 7. serve.py HTTP 接口集成验证（/feedback/config /feedback/preview /feedback/send + 跨站拒接）
        import http.server
        import serve
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), serve.Handler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            base = "http://127.0.0.1:%d" % port
            with urllib.request.urlopen(base + "/feedback/config", timeout=3) as resp:
                j_cfg = json.loads(resp.read().decode("utf-8"))
            check("GET /feedback/config 200 且返回 ok", j_cfg.get("ok") is True and j_cfg.get("configured") is True)

            req_prev = urllib.request.Request(
                base + "/feedback/preview",
                data=json.dumps({
                    "board": "quiz",
                    "category": "刷课异常",
                    "description": "报错 path=C:/Users/Alice/x.py Cookie: secret999",
                    "contact": "token=abc123",
                    "attach_summary": True,
                    "client_errors": ["err cookie=abc"],
                }).encode("utf-8"),
                method="POST",
                headers={"Content-Type": "application/json", "Origin": base},
            )
            with urllib.request.urlopen(req_prev, timeout=3) as resp:
                j_prev = json.loads(resp.read().decode("utf-8"))
            check("POST /feedback/preview 返回脱敏摘要与脱敏 full_text",
                  j_prev.get("ok") is True and j_prev.get("board") == "quiz"
                  and "cookie=abc" not in j_prev.get("text", "")
                  and "secret999" not in j_prev.get("full_text", "")
                  and "Alice" not in j_prev.get("full_text", "")
                  and "abc123" not in j_prev.get("full_text", ""))

            # 跨站 POST 必须被 403 拒绝
            req_csrf = urllib.request.Request(
                base + "/feedback/send",
                data=b'{"description":"evil"}',
                method="POST",
                headers={"Content-Type": "application/json", "Origin": "https://evil.example.com"},
            )
            csrf_code = 0
            try:
                urllib.request.urlopen(req_csrf, timeout=3)
            except urllib.error.HTTPError as e:
                csrf_code = e.code
            check("跨站 POST /feedback/send 返回 403", csrf_code == 403, csrf_code)
        finally:
            srv.shutdown()
            srv.server_close()

    finally:
        if old_data_dir is None:
            os.environ.pop("AUTOPLAY_DATA_DIR", None)
        else:
            os.environ["AUTOPLAY_DATA_DIR"] = old_data_dir
        for k, v in (("AUTOPLAY_FEEDBACK_WEBHOOK", old_env_hook),
                     ("AUTOPLAY_FEEDBACK_TYPE", old_env_type),
                     ("AUTOPLAY_FEEDBACK_SECRET", old_env_sec)):
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n结果：%s" % ("全部通过 (%d)" % len(PASS) if not FAIL
                         else "失败 %d 项: %s" % (len(FAIL), ", ".join(FAIL))))
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
