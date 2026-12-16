"""用临时工作目录和离线替身检查管理网页。脚本没有连接现有服务的选项。"""

import argparse
import json
import secrets
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from threading import Thread

from playwright.sync_api import expect, sync_playwright
from werkzeug.serving import WSGIRequestHandler, make_server

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "QDjob_editor"))
from webapp.phone_login import PhoneInputError
from webapp.web_editor import create_app


class DemoPhone:
    """仅核对页面交互，不导入真实客户端。"""

    def __init__(self, enabled):
        self.enabled = enabled
        self.requests = 0
        self.closed = False

    def available(self):
        return self.enabled

    def send_code(self, browser, profile, phone, version, flow_id, captcha):
        assert self.enabled and profile == "演练档案" and version["versioncode"] == "1656"
        if not flow_id:
            self.requests += 1
            return {"status": "captcha_required", "flow_id": "demo-pending"}
        assert flow_id == "demo-pending" and captcha == {"randstr": "demo", "ticket": "demo"}
        return {"status": "sent", "flow_id": "demo-sent"}

    def verify_code(self, browser, profile, phone, flow_id, code):
        assert self.enabled and flow_id == "demo-sent"
        if code != "123456":
            raise PhoneInputError("验证码未通过，请检查验证码后重试")
        return {"status": "verified"}

    def drop_browser(self, browser):
        self.closed = True


class QuietHandler(WSGIRequestHandler):
    def log_request(self, *args, **kwargs):
        pass


@contextmanager
def local_page(browser, directory, phone):
    password = secrets.token_urlsafe(24)
    app = create_app(directory, mode="manage", manage_password=password, phone_login_service=phone)
    server = make_server("127.0.0.1", 0, app, request_handler=QuietHandler)
    origin = f"http://127.0.0.1:{server.server_port}"
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    errors = []
    context = browser.new_context(viewport={"width": 1280, "height": 900}, service_workers="block")
    page = context.new_page()
    page.set_default_timeout(6000)
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    widget_requests = 0

    def intercept(route):
        nonlocal widget_requests
        url = route.request.url
        if url.startswith(origin + "/"):
            return route.continue_()
        if phone.enabled and url == "https://turing.captcha.qcloud.com/TJCaptcha.js":
            # 首次模拟网络失败。第二次仅在该离线浏览器内呈现一个本地确认按钮。
            widget_requests += 1
            if widget_requests == 1:
                return route.abort()
            return route.fulfill(content_type="application/javascript", body="""
                window.TencentCaptcha = class {
                  constructor(id, callback) { this.callback = callback; }
                  show() {
                    const btn = document.createElement('button');
                    btn.id = 'demo-confirm'; btn.textContent = '确认模拟验证';
                    btn.onclick = () => { btn.remove(); this.callback({ret:0, randstr:'demo', ticket:'demo'}); };
                    document.body.appendChild(btn);
                  }
                };
            """)
        errors.append("页面出现非预期的外部请求，已拦截")
        return route.abort()

    context.route("**/*", intercept)
    try:
        page.goto(origin + "/")
        page.fill("#password", password)
        page.click("#login-btn")
        expect(page.locator("#service-state")).to_have_text("调度已关闭")
        yield page
        page.click("#logout")
        expect(page.locator("#login-btn")).to_be_visible()
        assert not errors, errors
    finally:
        context.close()
        server.shutdown()
        thread.join()
        server.server_close()


def check_layout(page, output):
    for width in (1280, 768, 375, 320):
        page.set_viewport_size({"width": width, "height": 900})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), f"页面横向溢出 {width}px"
        if output and width in (1280, 375):
            output.mkdir(exist_ok=True, parents=True)
            page.screenshot(path=output / f"QDjob-管理端-{width}.png", full_page=True, animations="disabled")
    page.set_viewport_size({"width": 1280, "height": 900})


def download_backup(page):
    with page.expect_download() as item:
        page.click("#export")
    assert item.value.suggested_filename == "qdjob-manage.json"
    return item.value.path().read_bytes()


def exercise(browser, root, output):
    phone = DemoPhone(True)
    task = '[data-task="签到任务"]'
    with local_page(browser, root / "source", phone) as page:
        expect(page.locator("#profile-count")).to_have_text("0 / 3")
        page.fill("#new-name", "演练档案")
        page.fill("#new-note", "本地离线演练")
        page.select_option("#new-version", "7.9.420|1656")
        page.click("#create-profile")
        expect(page.locator("#profile-count")).to_have_text("1 / 3")
        expect(page.locator("#new-name")).to_have_value("")
        expect(page.locator("[data-task]")).to_have_count(10)
        page.fill('[name="version"]', "7.9.999")
        page.fill('[name="versioncode"]', "9001")
        page.fill('[name="sdkversion"]', "401")
        page.click("#version-create button")
        expect(page.locator("#version-list")).to_contain_text("7.9.999")
        page.uncheck(task)
        expect(page.locator(task + " ~ .task-state")).to_have_text("关闭")
        page.reload()
        expect(page.locator(task)).not_to_be_checked()
        page.select_option("#phone-profile", "演练档案")
        check_layout(page, output)
        page.clock.install()
        page.fill("#phone-number", "13800138000")
        page.click("#send-code")
        status = page.locator("#phone-status")
        expect(status).to_contain_text("组件无法加载")
        expect(page.locator("#send-code")).to_have_text("继续图形验证")
        for attempt in (1, 2):
            page.click("#send-code")
            page.click("#demo-confirm")
            expect(status).to_contain_text("短信已发送")
            expect(page.locator("#send-code")).to_be_disabled()
            assert phone.requests == attempt
            if attempt == 1:
                page.clock.fast_forward(61000)
                expect(page.locator("#send-code")).to_have_text("重新发送")
        page.fill("#phone-code", "000000")
        page.click("#verify-code")
        expect(status).to_contain_text("未通过")
        page.fill("#phone-code", "123456")
        page.click("#verify-code")
        expect(status).to_contain_text("登录步骤已完成")
        expect(page.locator("#phone-code")).to_have_value("")
        expect(page.locator("#phone-number")).to_have_value("")
        backup = download_backup(page)
        data = json.loads(backup)
        assert data["profiles"][0]["tasks"]["签到任务"] is False and len(data["versions"]) == 1
        assert all(x not in backup for x in (b"13800138000", b"123456", b"demo-sent"))
    assert phone.closed
    with local_page(browser, root / "source", DemoPhone(False)) as page:
        expect(page.locator("#profile-count")).to_have_text("1 / 3")
        expect(page.locator(task)).not_to_be_checked()
        expect(page.locator("#phone-status")).to_contain_text("组件当前不可用")
        expect(page.locator("#send-code")).to_be_disabled()
        expect(page.locator("#restore")).to_be_hidden()
        assert json.loads(download_backup(page)) == data
    with local_page(browser, root / "restore", DemoPhone(False)) as page:
        expect(page.locator("#restore")).to_be_visible()
        page.once("dialog", lambda dialog: dialog.accept())
        with page.expect_file_chooser() as chooser:
            page.click("#restore")
        chooser.value.set_files({"name": "qdjob-manage.json", "mimeType": "application/json", "buffer": backup})
        expect(page.locator("#profile-count")).to_have_text("1 / 3")
        expect(page.locator("#restore")).to_be_hidden()
        assert json.loads(download_backup(page)) == data
        page.fill("[data-note]", "已恢复")
        page.click("[data-save-profile]")
        expect(page.locator(".profile-title p")).to_have_text("已恢复")
        page.once("dialog", lambda dialog: dialog.accept())
        page.click("[data-delete-profile]")
        expect(page.locator("#profile-count")).to_have_text("0 / 3")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screenshots", type=Path, help="可选的桌面、手机整页截图目录")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="qdjob-browser-") as workdir, sync_playwright() as driver:
        with driver.chromium.launch() as browser:
            exercise(browser, Path(workdir), args.screenshots)
    print("管理端浏览器验收通过。仅临时数据和模拟验证，无外部访问。")
