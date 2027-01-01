import os
import re
import json
import time
import base64
import logging
import subprocess
import urllib.request
from urllib.parse import urlparse, parse_qs, unquote
from datetime import datetime, timezone

from playwright.sync_api import sync_playwright

from config import PROVIDERS, TEMP_MAIL_BACKEND, KEYS_DIR, SUBSCRIPTION_FILE
from temp_mail import get_mail_client
from vpn_provider import VPNProvider

log = logging.getLogger(__name__)

SUBS_DIR = "subs"
HEALTH_STATE_FILE = f"{KEYS_DIR}/.health_state.json"
HEALTH_COOLDOWN_HOURS = 6
HEALTH_RETRIES = 3
HEALTH_RETRY_DELAY = 5

DEAD_MARKERS = (
    "subscription disabled",
    "подписка отключена",
    "expired",
    "not found",
    "<!doctype html",
    "<html",
)
SCHEME_PREFIXES = ("vless://", "vmess://", "trojan://", "ss://", "hy2://", "hysteria2://", "tuic://")


def get_sub_output_path(name: str) -> str:
    if name == "chik_chirik":
        return SUBSCRIPTION_FILE
    return f"{SUBS_DIR}/{name}.txt"


def is_valid_key(val: str) -> bool:
    val = (val or "").strip()
    if not val or len(val) < 15:
        return False
    low = val.lower()

    if any(x in low for x in ("sub.chik-chirikvpn.com", "sub.uzel.com.ru", "gayka.me")):
        return True
    if any(x in low for x in ("chatwood", "widget?website_token")):
        return False
    if any(val.startswith(p) for p in SCHEME_PREFIXES):
        return True
    if ("/sub" in low or "subscription" in low or "clash" in low) and low.startswith("http"):
        return True
    return False


def _load_health_state() -> dict:
    if not os.path.exists(HEALTH_STATE_FILE):
        return {}
    try:
        with open(HEALTH_STATE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _save_health_state(state: dict):
    os.makedirs(KEYS_DIR, exist_ok=True)
    with open(HEALTH_STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)


def _cooldown_passed(state: dict, name: str) -> bool:
    last_ts = state.get(name, {}).get("last_forced_refresh")
    if not last_ts:
        return True
    hours = (time.time() - float(last_ts)) / 3600.0
    if hours < HEALTH_COOLDOWN_HOURS:
        log.info(
            "%s: кулдаун ещё не прошёл (%.1f/%.1f ч.) — пропускаем внеплановый перевыпуск",
            name, hours, HEALTH_COOLDOWN_HOURS,
        )
        return False
    return True


def is_subscription_alive_once(url: str, timeout: int = 10) -> bool:
    if not url or not url.startswith("http"):
        return False
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Hiddify/2.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status != 200:
                return False
            raw = resp.read().decode("utf-8", errors="ignore").strip()
    except Exception as e:
        log.warning("  Health check error (%s): %s", url[:45], e)
        return False

    if not raw:
        return False

    low = raw.lower()
    if any(m in low for m in DEAD_MARKERS):
        return False

    decoded = raw
    if not any(line.strip().startswith(SCHEME_PREFIXES) for line in raw.splitlines()):
        try:
            padded = raw + "=" * (-len(raw) % 4)
            decoded = base64.b64decode(padded, validate=False).decode("utf-8", errors="ignore")
        except Exception:
            return False

    lines = [ln.strip() for ln in decoded.splitlines() if ln.strip()]
    return any(ln.startswith(SCHEME_PREFIXES) for ln in lines)


def is_subscription_alive(url: str) -> bool:
    for attempt in range(1, HEALTH_RETRIES + 1):
        if is_subscription_alive_once(url):
            return True
        if attempt < HEALTH_RETRIES:
            log.info(
                "  Проверка не прошла (%d/%d), повтор через %d сек...",
                attempt, HEALTH_RETRIES, HEALTH_RETRY_DELAY,
            )
            time.sleep(HEALTH_RETRY_DELAY)
    return False


def last_commit_date(path: str):
    if not os.path.exists(path):
        return None
    result = subprocess.run(
        ["git", "log", "-1", "--format=%ct", "--", path],
        capture_output=True, text=True,
    )
    ts = result.stdout.strip()
    if not ts:
        return None
    return datetime.fromtimestamp(int(ts), tz=timezone.utc)


def needs_refresh(name: str, interval_days: int, state: dict) -> tuple[bool, bool]:
    if os.environ.get("FORCE_REFRESH", "").lower() == "true":
        log.info("%s: включён FORCE_REFRESH — обновляем", name)
        return True, False

    path = f"{KEYS_DIR}/{name}.txt"
    if not os.path.exists(path):
        log.info("%s: файла нет — обновляем", name)
        return True, False

    with open(path, encoding="utf-8") as f:
        existing = f.read().strip()

    if not is_valid_key(existing):
        log.info("%s: ключ некорректный — обновляем", name)
        return True, False

    last = last_commit_date(path)
    if last is not None:
        days = (datetime.now(timezone.utc) - last).days
        if days >= interval_days:
            log.info("%s: истёк интервал (%d/%d дн.) — обновляем", name, days, interval_days)
            return True, False

    if existing.startswith("http"):
        log.info("%s: проверяем живость подписки...", name)
        if not is_subscription_alive(existing):
            if _cooldown_passed(state, name):
                log.warning("%s: подписка НЕ ОТВЕЧАЕТ / ОТКЛЮЧЕНА — внеплановый перевыпуск!", name)
                return True, True
            return False, False
        log.info("%s: подписка живая — оставляем", name)

    return False, False


def _save_key(name: str, sub_url: str):
    os.makedirs(KEYS_DIR, exist_ok=True)
    with open(f"{KEYS_DIR}/{name}.txt", "w", encoding="utf-8") as f:
        f.write(sub_url.strip() + "\n")


def _write_individual_subscription(name: str):
    key_path = f"{KEYS_DIR}/{name}.txt"
    if not os.path.exists(key_path):
        return
    with open(key_path, encoding="utf-8") as f:
        key = f.read().strip()
    if not is_valid_key(key):
        log.warning("%s: ключ невалиден, подписку не пишем", name)
        return

    out_path = get_sub_output_path(name)
    out_dir = os.path.dirname(out_path)
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)

    encoded = base64.b64encode(key.encode("utf-8")).decode("utf-8")
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(encoded + "\n")
    log.info("Подписка %s обновлена → %s", name, out_path)


def refresh_uzel() -> bool:
    log.info("→ Обновляем Узел VPN (uzel.com.ru)")
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context()
        page = context.new_page()
        try:
            page.goto("https://uzel.com.ru/start/?f=site_hero", wait_until="networkidle", timeout=45000)
            page.get_by_role("button", name=re.compile("Взять три дня", re.I)).click(timeout=15000)
            page.wait_for_timeout(3000)

            for label in ("Этот компьютер", "Телефон"):
                btn = page.get_by_text(label, exact=False).first
                if btn.is_visible(timeout=2000):
                    btn.click()
                    break

            page.wait_for_timeout(4000)

            current_url = page.url
            if "s=" in current_url:
                qs = parse_qs(urlparse(current_url).query)
                if "s" in qs and qs["s"]:
                    sub_url = unquote(qs["s"][0]).strip()
                    if is_valid_key(sub_url):
                        log.info("  Ключ Uzel (из URL): %s", sub_url)
                        _save_key("uzel", sub_url)
                        return True

            fallback = page.get_by_text("Кнопка не сработала", exact=False).first
            if fallback.is_visible(timeout=3000):
                fallback.click()
                page.wait_for_timeout(1000)

            html = page.content()
            m = re.search(r"https://sub\.uzel\.com\.ru/api/sub/[A-Za-z0-9_-]+", html)
            if m:
                sub_url = m.group(0)
                log.info("  Ключ Uzel (из DOM): %s", sub_url)
                _save_key("uzel", sub_url)
                return True

            page.screenshot(path="debug_uzel.png", full_page=True)
            log.error("  Не удалось найти ссылку подписки Uzel (скрин: debug_uzel.png)")
            return False
        except Exception as e:
            page.screenshot(path="debug_uzel_err.png", full_page=True)
            log.exception("  Ошибка Uzel: %s", e)
            return False
        finally:
            browser.close()


def refresh_gayka() -> bool:
    log.info("→ Обновляем Гайка VPN (gayka.me)")
    mail = get_mail_client(TEMP_MAIL_BACKEND)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context()
        page = context.new_page()
        try:
            email = mail.create()
            password = "Gayka" + str(int(time.time()))[-6:] + "!"
            log.info("  Temp email: %s", email)

            page.goto("https://app.gayka.me/", wait_until="networkidle", timeout=45000)
            page.get_by_text("Регистрация", exact=True).click(timeout=10000)
            page.locator('input[type="email"], input[placeholder*="Почта" i]').first.fill(email)
            pw_inputs = page.locator('input[type="password"]')
            pw_inputs.nth(0).fill(password)
            if pw_inputs.count() > 1:
                pw_inputs.nth(1).fill(password)
            page.get_by_role("button", name=re.compile("Зарегистрироваться", re.I)).click()
            page.wait_for_timeout(3000)

            verify_url = None
            if hasattr(mail, "wait_link"):
                verify_url = mail.wait_link(
                    pattern=r"https://app\.gayka\.me/verify-email\?token=[A-Za-z0-9]+",
                    timeout=180,
                )
            else:
                msg = mail.wait_code(timeout=180)
                m = re.search(r"https://app\.gayka\.me/verify-email\?token=[A-Za-z0-9]+", str(msg))
                if m:
                    verify_url = m.group(0)

            if not verify_url:
                page.screenshot(path="debug_gayka_mail.png", full_page=True)
                log.error("  Не пришла ссылка подтверждения для Гайка VPN")
                return False

            page.goto(verify_url, wait_until="networkidle", timeout=45000)
            page.wait_for_timeout(3000)

            try_btn = page.get_by_role("button", name=re.compile("Попробовать бесплатно", re.I))
            if try_btn.is_visible(timeout=5000):
                try_btn.click()
                page.wait_for_timeout(3000)

            page.goto("https://app.gayka.me/#/connect", wait_until="networkidle", timeout=45000)
            page.wait_for_timeout(2000)

            html = page.content()
            m = re.search(r"https?://[^\s\"'<>]+(?:/sub|sub\.)[^\s\"'<>]+", html)
            if m:
                sub_url = m.group(0)
                log.info("  Ключ Gayka: %s", sub_url)
                _save_key("gayka", sub_url)
                return True

            page.screenshot(path="debug_gayka_connect.png", full_page=True)
            log.error("  Не удалось вытащить ссылку подписки Gayka (скрин: debug_gayka_connect.png)")
            return False
        except Exception as e:
            page.screenshot(path="debug_gayka_err.png", full_page=True)
            log.exception("  Ошибка Gayka: %s", e)
            return False
        finally:
            browser.close()
            mail.close()


def refresh_provider(name: str, cfg: dict) -> bool:
    if name == "uzel":
        return refresh_uzel()
    if name == "gayka":
        return refresh_gayka()

    log.info("→ Обновляем %s", cfg["name"])
    mail = get_mail_client(TEMP_MAIL_BACKEND)
    vpn = VPNProvider(cfg, headless=True)
    try:
        email = mail.create()
        log.info("  Temp email: %s", email)
        vpn.register(email)
        code = mail.wait_code(timeout=180)
        log.info("  Код: %s", code)
        vpn.confirm(code)
        sub_url = vpn.get_subscription()
        log.info("  Ключ: %s", sub_url)
        _save_key(name, sub_url)
        return True
    except Exception as e:
        log.exception("  Ошибка: %s", e)
        return False
    finally:
        vpn.close()
        mail.close()


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    state = _load_health_state()
    state_changed = False

    targets = dict(PROVIDERS)
    targets.setdefault("uzel", {"name": "Узел VPN", "interval_days": 2})
    targets.setdefault("gayka", {"name": "Гайка VPN", "interval_days": 2})

    for name, cfg in targets.items():
        should_refresh, is_health_trigger = needs_refresh(name, cfg["interval_days"], state)
        if should_refresh:
            ok = refresh_provider(name, cfg)
            if ok:
                _write_individual_subscription(name)
                if is_health_trigger:
                    state.setdefault(name, {})["last_forced_refresh"] = time.time()
                    state_changed = True
        else:
            out_path = get_sub_output_path(name)
            if not os.path.exists(out_path) and os.path.exists(f"{KEYS_DIR}/{name}.txt"):
                _write_individual_subscription(name)

    if state_changed:
        _save_health_state(state)


if __name__ == "__main__":
    main()
