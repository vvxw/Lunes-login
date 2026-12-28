#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import time
import subprocess
import requests
import re
import random
from seleniumbase import SB

# 从环境变量获取账号密码和 TG 配置
EMAIL        = os.environ.get("LUNES_EMAIL") or ""     # 登录邮箱
PASSWORD     = os.environ.get("LUNES_PASSWORD") or ""  # 登录密码
TG_CHAT_ID   = os.environ.get("TG_CHAT_ID") or ""      # chat id,可选
TG_BOT_TOKEN = os.environ.get("TG_BOT_TOKEN") or ""    # bot token,可选

LOGIN_URL = "https://betadash.lunes.host/login?next=/"

FIRST_WAIT   = 3.0    # 首次点击前等待组件渲染
CLICK_RETRY  = 8.0    # 每轮点击间隔(秒)
CLICK_JITTER = 2.0    # 随机抖动，降低机器人特征
CLICK_PER_METHOD = 3  # driver.uc_gui_click_captcha / cdp.solve_captcha 各最多 3 次


# 通用 JS
def js(sb, script: str, default=None, errors=None):
    def _fail(e, tag):
        if errors is not None:
            errors.append(f"{tag}: {e}")
        else:
            print(f"⚠️ js ({tag}) 异常: {e}")

    expr = script.strip()
    if expr.startswith("return "):
        expr = expr[len("return "):].strip()

    cdp = getattr(sb, "cdp", None)
    drv = getattr(sb, "driver", None)
    if cdp is None and drv is not None:
        cdp = getattr(drv, "cdp", None)

    # CDP 模式：纯表达式
    if cdp is not None:
        try:
            return cdp.evaluate(expr)
        except Exception as e:
            _fail(e, "cdp.evaluate")

    # webdriver 模式：补 return
    wb_expr = "return " + expr
    for run in (lambda: sb.execute_script(wb_expr),
                lambda: drv.execute_script(wb_expr)):
        try:
            return run()
        except AttributeError:
            continue
        except Exception as e:
            _fail(e, "execute_script")
    return default


def _eval_js(sb, script: str):
    """兼容旧调用名。"""
    return js(sb, script)


#  Telegram 推送
def send_tg_message(status_icon, status_text, extra_text=""):
    if not TG_BOT_TOKEN or not TG_CHAT_ID:
        print("ℹ️ 未配置 TG_BOT_TOKEN 或 TG_CHAT_ID，跳过 Telegram 推送。")
        return

    local_time = time.gmtime(time.time() + 8 * 3600)
    current_time_str = time.strftime("%Y-%m-%d %H:%M:%S", local_time)

    if '@' in EMAIL:
        name, domain = EMAIL.split('@', 1)
        if len(name) > 4:
            masked_email = f"{name[:2]}****{name[-2:]}@{domain}"
        else:
            masked_email = f"{name}@{domain}"
    else:
        masked_email = EMAIL[:2] + '****'

    text = (
        f"🇺🇸 Lunes 保活通知\n\n"
        f"{status_icon} {status_text}\n"
        f"👤 登录账户: {masked_email}\n"
        f"⏱️ 登录时间: {current_time_str}"
    )
    if extra_text:
        text += f"\n\n{extra_text}"

    url = f"https://api.telegram.org/bot{TG_BOT_TOKEN}/sendMessage"
    payload = {"chat_id": TG_CHAT_ID, "text": text}

    try:
        r = requests.post(url, json=payload, timeout=10)
        if r.status_code == 200:
            print("📩 Telegram 通知发送成功！")
        else:
            print(f"  ⚠️ Telegram 通知发送失败: {r.text}")
    except Exception as e:
        print(f"  ⚠️ Telegram 通知发送异常: {e}")


#  js注入脚本
_EXPAND_JS = """
(function() {
    var ts = document.querySelector('input[name="cf-turnstile-response"]');
    if (!ts) return 'no-turnstile';
    var el = ts;
    for (var i = 0; i < 20; i++) {
        el = el.parentElement;
        if (!el) break;
        var s = window.getComputedStyle(el);
        if (s.overflow === 'hidden' || s.overflowX === 'hidden' || s.overflowY === 'hidden')
            el.style.overflow = 'visible';
        el.style.minWidth = 'max-content';
    }
    document.querySelectorAll('iframe').forEach(function(f){
        if (f.src && f.src.includes('challenges.cloudflare.com')) {
            f.style.width = '300px'; f.style.height = '65px';
            f.style.minWidth = '300px';
            f.style.visibility = 'visible'; f.style.opacity = '1';
        }
    });
    return 'done';
})()
"""

_EXISTS_JS = """
(function(){
    return document.querySelector('input[name="cf-turnstile-response"]') !== null;
})()
"""

_SOLVED_JS = """
(function(){
    var i = document.querySelector('input[name="cf-turnstile-response"]');
    return !!(i && i.value && i.value.length > 20);
})()
"""

TURNSTILE_EXISTS_JS = _EXISTS_JS
TURNSTILE_TOKEN_JS = """
(function(){
    var i = document.querySelector('input[name="cf-turnstile-response"]');
    return (i && i.value) ? i.value : '';
})()
"""

_STATE_JS = """
(function(){
    var inp = document.querySelector('input[name="cf-turnstile-response"]');
    var wrap = inp ? inp.parentElement : null;
    var box = null;
    var iframes = document.querySelectorAll('iframe');
    for (var i = 0; i < iframes.length; i++) {
        var r = iframes[i].getBoundingClientRect();
        if (r.width > 20 && r.height > 20) {
            box = {x: Math.round(r.x), y: Math.round(r.y),
                   w: Math.round(r.width), h: Math.round(r.height),
                   src: (iframes[i].src || '').slice(0, 100)};
            break;
        }
    }
    return {
        present: !!inp,
        iframe: iframes.length,
        wrapRect: wrap ? {x: Math.round(wrap.getBoundingClientRect().x),
                          y: Math.round(wrap.getBoundingClientRect().y),
                          w: Math.round(wrap.getBoundingClientRect().width),
                          h: Math.round(wrap.getBoundingClientRect().height)} : null,
        box: box,
        token: inp ? (inp.value || '').length : 0,
        ts: Math.round(Date.now() / 1000),
        win: window.innerWidth + 'x' + window.innerHeight
    };
})()
"""

_COORDS_JS = """
(function(){
    var iframes = document.querySelectorAll('iframe');
    for (var i = 0; i < iframes.length; i++) {
        var src = iframes[i].src || '';
        if (src.includes('cloudflare') || src.includes('turnstile') || src.includes('challenges')) {
            var r = iframes[i].getBoundingClientRect();
            if (r.width > 0 && r.height > 0)
                return {cx: Math.round(r.x + 30), cy: Math.round(r.y + r.height / 2)};
        }
    }
    var inp = document.querySelector('input[name="cf-turnstile-response"]');
    if (inp) {
        var p = inp.parentElement;
        for (var j = 0; j < 5; j++) {
            if (!p) break;
            var r = p.getBoundingClientRect();
            if (r.width > 100 && r.height > 30)
                return {cx: Math.round(r.x + 30), cy: Math.round(r.y + r.height / 2)};
            p = p.parentElement;
        }
    }
    return null;
})()
"""

_WININFO_JS = """
(function(){
    return {
        sx: window.screenX || 0,
        sy: window.screenY || 0,
        oh: window.outerHeight,
        ih: window.innerHeight
    };
})()
"""


def js_fill_input(sb, selector: str, text: str):
    safe_text = text.replace('\\', '\\\\').replace('"', '\\"')
    sb.execute_script(f"""
    (function(){{
        var el = document.querySelector('{selector}');
        if (!el) return;
        var nativeInputValueSetter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set;
        if (nativeInputValueSetter) {{
            nativeInputValueSetter.call(el, "{safe_text}");
        }} else {{
            el.value = "{safe_text}";
        }}
        el.dispatchEvent(new Event('input', {{ bubbles: true }}));
        el.dispatchEvent(new Event('change', {{ bubbles: true }}));
    }})()
    """)


def _activate_window():
    for cls in ["chrome", "chromium", "Chromium", "Chrome", "google-chrome"]:
        try:
            r = subprocess.run(["xdotool", "search", "--onlyvisible", "--class", cls],
                               capture_output=True, text=True, timeout=3)
            wids = [w for w in r.stdout.strip().split("\n") if w.strip()]
            if wids:
                subprocess.run(["xdotool", "windowactivate", "--sync", wids[0]],
                               timeout=3, stderr=subprocess.DEVNULL)
                time.sleep(0.2)
                return
        except Exception:
            pass
    try:
        subprocess.run(["xdotool", "getactivewindow", "windowactivate"],
                       timeout=3, stderr=subprocess.DEVNULL)
    except Exception:
        pass


def _xdotool_click(x: int, y: int):
    _activate_window()
    try:
        subprocess.run(["xdotool", "mousemove", "--sync", str(x), str(y)],
                       timeout=3, stderr=subprocess.DEVNULL)
        time.sleep(0.15)
        subprocess.run(["xdotool", "click", "1"], timeout=2, stderr=subprocess.DEVNULL)
    except Exception:
        os.system(f"xdotool mousemove {x} {y} click 1 2>/dev/null")


def wait_turnstile_present(sb, timeout=12, interval=1.0) -> bool:
    """Turnstile 脚本异步渲染, 轮询等待组件出现。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if js(sb, TURNSTILE_EXISTS_JS, False):
            return True
        time.sleep(interval)
    return False


def turnstile_token(sb) -> str:
    token = js(sb, TURNSTILE_TOKEN_JS, "")
    return token if isinstance(token, str) else ""


def _get_cdp(sb):
    """取 sb.cdp；若为 None 则激活 CDP 模式（注意会重新导航，需重填表单）。"""
    cdp = getattr(sb, "cdp", None)
    if cdp is None:
        drv = getattr(sb, "driver", None)
        cdp = getattr(drv, "cdp", None) if drv is not None else None
    return cdp


def ensure_cdp(sb):
    """确保 CDP 模式可用；必要时激活并补回表单内容。返回 cdp 或 None。"""
    cdp = _get_cdp(sb)
    if cdp is not None:
        return cdp
    drv = getattr(sb, "driver", None)
    try:
        if drv is not None and hasattr(drv, "uc_open_with_cdp_mode"):
            drv.uc_open_with_cdp_mode(LOGIN_URL)
        elif hasattr(sb, "activate_cdp_mode"):
            sb.activate_cdp_mode(LOGIN_URL)
        cdp = _get_cdp(sb)
        if cdp is not None:
            sb.cdp = cdp
            if hasattr(cdp, "solve_captcha"):
                sb.solve_captcha = cdp.solve_captcha
            time.sleep(5)
            _fill_credentials(sb)  # 重新导航过，表单需要重填
            time.sleep(2)
            wait_turnstile_present(sb, timeout=12)
        return cdp
    except Exception as e:
        print(f"⚠️ 激活 CDP 模式失败: {e}")
        return None


def _fill_credentials(sb):
    print("📧 填写邮箱...")
    js_fill_input(sb, 'input[name="email"]', EMAIL)
    time.sleep(0.3)
    print("🔑 填写密码...")
    js_fill_input(sb, 'input[name="password"]', PASSWORD)


def _expand_turnstile(sb):
    """防止父容器 overflow:hidden 裁剪 Turnstile 控件。"""
    for _ in range(3):
        js(sb, _EXPAND_JS)
        time.sleep(0.5)


def click_turnstile(sb, method=0) -> bool:
    """单次点击尝试（每轮只点一次，不连点，避免打断验证）：
    0: driver.uc_gui_click_captcha()  —— SeleniumBase 官方 UC 方案 (pyautogui 真实点击)
    1: sb.cdp.solve_captcha()         —— CDP 可信点击
    返回是否真的发出了点击；token 是否出现由外层轮询判断。
    """
    drv = getattr(sb, "driver", None)
    cdp = _get_cdp(sb)

    if method == 0:
        if drv is not None and hasattr(drv, "uc_gui_click_captcha"):
            try:
                print("🖱️ 调用 driver.uc_gui_click_captcha() ...")
                drv.uc_gui_click_captcha()
                return True
            except Exception as e:
                print(f"⚠️ uc_gui_click_captcha 出错: {e}")
        return False

    if method == 1:
        if cdp is not None and hasattr(cdp, "solve_captcha"):
            try:
                print("🖱️ 调用 sb.cdp.solve_captcha() ...")
                try:
                    cdp.bring_active_window_to_front()
                except Exception:
                    pass
                cdp.solve_captcha()
                return True
            except Exception as e:
                print(f"⚠️ cdp.solve_captcha 出错: {e}")
        return False
    return False


def handle_turnstile(sb, timeout=120, tag="Turnstile") -> bool:
    """轮询 token；driver.uc_gui_click_captcha 与 cdp.solve_captcha
    各最多 3 次，总共 6 次。组件尚未渲染时只等待，不空点。"""
    print(f"🛡️ 处理 {tag} 验证...")

    if turnstile_token(sb):
        print(f"✅ {tag}已静默通过(已获取 token)")
        return True

    if not wait_turnstile_present(sb, timeout=12):
        print("⚠️ 未检测到 Turnstile 组件")
        return False

    _expand_turnstile(sb)

    deadline = time.time() + timeout
    next_click = time.time() + FIRST_WAIT
    used = [0, 0]      # [uc_gui 次数, cdp 次数]
    total_clicks = 0
    max_total = CLICK_PER_METHOD * 2

    while time.time() < deadline:
        if turnstile_token(sb):
            print(f"✅ {tag}已通过(已获取 token)")
            return True

        if time.time() >= next_click and total_clicks < max_total:
            method = 0 if used[0] < CLICK_PER_METHOD else 1
            if used[method] >= CLICK_PER_METHOD:
                break
            st = js(sb, _STATE_JS, {}) or {}
            print(f"🔎 第 {total_clicks + 1} 轮状态: present={st.get('present')} "
                  f"iframe={st.get('iframe')} box={st.get('box')} "
                  f"token={st.get('token')} win={st.get('win')}")

            if st.get("present") or st.get("iframe"):
                if method == 1 and _get_cdp(sb) is None:
                    if ensure_cdp(sb) is None:
                        print("❌ CDP 不可用，停止尝试")
                        break
                    # 激活 CDP 后可能已静默通过
                    if turnstile_token(sb):
                        print(f"✅ {tag}已通过(已获取 token)")
                        return True
                    _expand_turnstile(sb)

                used[method] += 1
                total_clicks += 1
                print(f"🖱️ 第 {total_clicks}/{max_total} 次点击 "
                      f"({'uc_gui' if method == 0 else 'cdp'} {used[method]}/{CLICK_PER_METHOD})...")
                click_turnstile(sb, method=method)
                try:
                    sb.save_screenshot("turnstile_debug.png")
                    time.sleep(1.5)
                    sb.save_screenshot("turnstile_after.png")
                except Exception:
                    pass
            else:
                print(f"⏳ {tag}组件尚未渲染, 不点击, 等待 token...")

            next_click = time.time() + CLICK_RETRY + random.uniform(0, CLICK_JITTER)
        time.sleep(2)

    ok = bool(turnstile_token(sb))
    print(f"{'✅' if ok else '❌'} {tag}{'已通过' if ok else '未通过'} "
          f"(uc_gui={used[0]}/{CLICK_PER_METHOD}, cdp={used[1]}/{CLICK_PER_METHOD})")
    return ok


def login(sb) -> bool:
    print(f"🌐 打开登录页面: {LOGIN_URL}")
    sb.uc_open_with_reconnect(LOGIN_URL, reconnect_time=5)
    time.sleep(8)

    print("🍪 关闭可能的 Cookie 弹窗...")
    try:
        for btn in sb.find_elements("button"):
            if "Accept" in (btn.text or ""):
                btn.click()
                time.sleep(0.5)
                break
    except Exception:
        pass

    _fill_credentials(sb)
    time.sleep(5)

    if js(sb, TURNSTILE_EXISTS_JS, False):
        if not handle_turnstile(sb):
            print("❌ 登录界面的 Turnstile 验证失败")
            sb.save_screenshot("login_turnstile_fail.png")
            return False
    else:
        print("ℹ️ 未检测到 Turnstile")

    print("🖱️ 点击登录按钮提交登录...")
    sb.click('button[type="submit"]')

    print("⏳ 等待登录跳转...")
    for _ in range(12):
        time.sleep(1)
        cur_url = sb.get_current_url().split('?')[0].lower()
        page_title = sb.get_title() or ""
        if cur_url.startswith("https://betadash.lunes.host") or "Lunes host | Account page" in page_title.lower():
            break

    cur_url = sb.get_current_url().split('?')[0].lower()
    page_title = sb.get_title() or ""
    if "login" not in cur_url and "account" in page_title.lower():
        print(f"✅ 登录成功！(URL: {sb.get_current_url()}, Title: {page_title})")
        return True

    print(f"❌ 登录失败，页面未跳转到账户页。(URL: {sb.get_current_url()}, Title: {page_title})")
    sb.save_screenshot("login_failed.png")
    return False


# 访问服务器页面
def visit_server(sb):
    print("🔍 正在查找服务器卡片...")
    try:
        sb.wait_for_element('a.server-card', timeout=15)
    except Exception:
        print("❌ 未找到服务器卡片（可能没有服务器）")
        return False, {"error": "未找到服务器卡片，可能账户无服务器"}

    cards = sb.find_elements('a.server-card')
    if not cards:
        return False, {"error": "未找到服务器卡片"}

    card = cards[0]
    href = card.get_attribute('href')
    if not href:
        return False, {"error": "卡片缺少 href 属性"}

    match = re.search(r'/servers/(\d+)', href)
    if not match:
        return False, {"error": f"无法从 href 解析服务器 ID: {href}"}
    server_id = match.group(1)

    print(f"🖱️ 点击服务器卡片 (ID: {server_id})")
    card.click()
    time.sleep(3)

    expected_url_prefix = f"https://betadash.lunes.host/servers/{server_id}"
    for _ in range(10):
        cur_url = sb.get_current_url().split('?')[0]
        if cur_url == expected_url_prefix:
            break
        time.sleep(1)
    else:
        return False, {"server_id": server_id,
                       "error": f"跳转后 URL 不匹配，当前: {sb.get_current_url()}"}

    page_title = sb.get_title() or ""
    server_name = ""
    if "Server " in page_title:
        server_name = page_title.split("Server ", 1)[-1].strip()
    else:
        server_name = f"ID {server_id}"

    print(f"✅ 成功访问服务器: {server_name} (ID: {server_id})")
    return True, {"server_id": server_id, "server_name": server_name}


def main():
    print("#" * 25)
    print("   Lunes 自动登录续期")
    print("#" * 25)

    is_proxy = os.environ.get("IS_PROXY", "false").lower() == "true"
    sb_kwargs = {"uc": True, "headless": False}

    if is_proxy:
        proxy_str = "http://127.0.0.1:1081"
        print(f"🔗 挂载sing-box代理: {proxy_str}")
        sb_kwargs["proxy"] = proxy_str
    else:
        print("🌐 未使用代理，直连访问")

    with SB(**sb_kwargs) as sb:
        print("✅ 浏览器已启动")
        try:
            sb.open("https://api.ip.sb/ip")
            print(f"🌐 当前出口真实 IP: {sb.get_text('body')}")
        except Exception:
            pass

        if login(sb):
            success, info = visit_server(sb)
            if success:
                extra = f"服务器: {info['server_name']}\nID: {info['server_id']}"
                send_tg_message("✅", "续期成功", extra)
            else:
                error_msg = info.get('error', '未知错误')
                print(f"❌ 访问服务器失败: {error_msg}")
                extra = f"错误: {error_msg}"
                if 'server_id' in info:
                    extra += f"\n服务器ID: {info['server_id']}"
                send_tg_message("❌", "续期失败", extra)
        else:
            print("\n❌ 登录失败，终止后续续期操作。")
            send_tg_message("❌", "登录失败", "")


if __name__ == "__main__":
    main()
