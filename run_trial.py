import base64
import json
import logging
import os
import re
from pathlib import Path
import httpx

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger("run_trial")

ROOT = Path(__file__).resolve().parent
SUBS_DIR = ROOT / "subs"

FORCE_REFRESH = os.getenv("FORCE_REFRESH", "false").lower() in ("1", "true", "yes")
FETCH_SUB_CONTENT = os.getenv("FETCH_SUB_CONTENT", "false").lower() in ("1", "true", "yes")
SUB_URL_RE = re.compile(r"https?://sub\.chik-chirikvpn\.com/[A-Za-z0-9_\-./?=&%]+")
SCHEME_MARKERS = ("vless://", "vmess://", "ss://", "trojan://", "hysteria2://", "hy2://", "tuic://", "wg://")
ERROR_MARKERS = ("expired", "invalid", "not found", "unauthorized", "forbidden", "disabled", "limit exceeded")

DEFAULT_CHIK_CFG = {
    "name": "Chik Chirik",
    "signup_url": "https://chik-chirikvpn.com/",
    "selectors": {
        "email": "input[type='email'], input[name='email'], input[placeholder*='mail' i], input[placeholder*='почт' i]",
        "submit": "button[type='submit'], button:has-text('Продолжить'), button:has-text('Войти'), button:has-text('Регистрация')",
        "code_input": "input[id^='otp-input-'], input[name='code'], input[autocomplete='one-time-code'], input[inputmode='numeric']",
        "code_submit": "button[type='submit'], button:has-text('Подтвердить'), button:has-text('Войти')",
    },
}


def _extract_sub_url(text: str) -> str | None:
    m = SUB_URL_RE.search(text or "")
    return m.group(0) if m else None


def _decode_if_base64(text: str) -> str:
    raw = (text or "").strip()
    compact = "".join(raw.split())
    if not compact or "://" in compact or any(s in raw.lower() for s in SCHEME_MARKERS):
        return raw
    try:
        padded = compact + "=" * (-len(compact) % 4)
        decoded = base64.b64decode(padded, validate=False).decode("utf-8", errors="ignore").strip()
        if decoded and (decoded.startswith("http") or any(s in decoded.lower() for s in SCHEME_MARKERS)):
            return decoded
    except Exception:
        pass
    return raw


def _is_valid_payload(payload: str) -> bool:
    text = (payload or "").strip()
    if not text or len(text) < 16:
        return False
    low = text.lower()
    if "<html" in low or "<!doctype" in low:
        return False
    if any(err in low for err in ERROR_MARKERS):
        return False
    if _extract_sub_url(text):
        return True
    if any(s in low for s in SCHEME_MARKERS):
        return True
    if text.startswith("{") or text.startswith("["):
        try:
            parsed = json.loads(text)
            if isinstance(parsed, dict):
                return bool(parsed.get("outbounds") or parsed.get("proxies") or parsed.get("servers") or parsed.get("nodes"))
            if isinstance(parsed, list):
                return len(parsed) > 0
        except Exception:
            return False
    return False


def _fetch_subscription_payload(url: str) -> str:
    with httpx.Client(timeout=20.0, follow_redirects=True) as client:
        r = client.get(url)
        r.raise_for_status()
        body = r.text.strip()
        decoded = _decode_if_base64(body)
        return decoded if _is_valid_payload(decoded) else body


def _write_subscription_file(path: Path, raw_sub: str) -> None:
    sub = str(raw_sub or "").strip()
    if not sub:
        return
    if FETCH_SUB_CONTENT and sub.startswith("http"):
        try:
            payload = _fetch_subscription_payload(sub)
            if _is_valid_payload(payload) and not _extract_sub_url(payload):
                path.write_text(payload + "\n", encoding="utf-8")
                log.info("chik_chirik: записан список серверов в %s", path.name)
                return
        except Exception as exc:
            log.warning("chik_chirik: не удалось скачать список серверов (%s), пишу ссылку", exc)
    path.write_text(sub + "\n", encoding="utf-8")
    log.info("chik_chirik обновлён -> %s", path.name)


def _load_chik_cfg() -> dict:
    cfg = {
        "name": DEFAULT_CHIK_CFG["name"],
        "signup_url": DEFAULT_CHIK_CFG["signup_url"],
        "selectors": dict(DEFAULT_CHIK_CFG["selectors"]),
    }
    for fname in ("providers.json", "config.json"):
        p = ROOT / fname
        if not p.exists():
            continue
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            items = data if isinstance(data, list) else data.get("providers", [])
            for item in items:
                if not isinstance(item, dict):
                    continue
                blob = f"{item.get('name', '')} {item.get('signup_url', '')}".lower()
                if "chik" in blob:
                    if item.get("signup_url"):
                        cfg["signup_url"] = item["signup_url"]
                    if isinstance(item.get("selectors"), dict):
                        cfg["selectors"].update(item["selectors"])
                    return cfg
        except Exception:
            pass
    return cfg


def check_chik_alive(path: Path) -> bool:
    if FORCE_REFRESH or not path.exists():
        return False
    content = path.read_text(encoding="utf-8", errors="ignore").strip()
    if not content:
        return False
    decoded = _decode_if_base64(content)
    url = _extract_sub_url(decoded)
    if not url:
        return _is_valid_payload(decoded)
    try:
        with httpx.Client(timeout=15.0, follow_redirects=True) as client:
            r = client.get(url)
            if r.status_code >= 400:
                return False
            body = _decode_if_base64(r.text.strip())
            return _is_valid_payload(body)
    except Exception:
        return False


def refresh_chik_chirik() -> None:
    from temp_mail import get_mail_client
    from vpn_provider import VPNProvider

    backend = os.getenv("TEMP_MAIL_BACKEND", "mailtm").strip().lower()
    mail = get_mail_client(backend)
    provider = None
    try:
        email = mail.create()
        cfg = _load_chik_cfg()
        provider = VPNProvider(cfg, headless=True)
        provider._start()
        page = provider._page
        page.goto(cfg["signup_url"], wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(3000)

        email_sel = cfg["selectors"]["email"]
        if page.locator(email_sel).count() == 0:
            for label in ("Войти", "Регистрация", "Личный кабинет", "Начать", "Попробовать"):
                btn = page.locator(f"button:has-text('{label}'), a:has-text('{label}')")
                if btn.count() > 0:
                    try:
                        btn.first.click(timeout=5000)
                        page.wait_for_timeout(2500)
                        if page.locator(email_sel).count() > 0:
                            break
                    except Exception:
                        pass

        try:
            provider._fill(email_sel, email)
            provider._click(cfg["selectors"]["submit"])
            page.wait_for_timeout(3000)
        except Exception as exc:
            try:
                page.screenshot(path="debug_chik_register.png", full_page=True)
                Path("debug_chik_register.html").write_text(page.content(), encoding="utf-8")
                log.error("URL при сбое: %s", page.url)
            except Exception:
                pass
            raise RuntimeError(f"Не удалось заполнить форму регистрации chik_chirik: {exc}") from exc

        code = mail.wait_code(timeout=180, poll=5)
        provider.confirm(code)
        sub = provider.get_subscription()
        if sub:
            _write_subscription_file(ROOT / "subscription.txt", str(sub))
    finally:
        if provider is not None:
            provider.close()
        mail.close()


def cleanup_legacy_uzel() -> None:
    uzel_file = SUBS_DIR / "uzel.txt"
    if uzel_file.exists():
        uzel_file.unlink()
        log.info("удалён устаревший subs/uzel.txt")


def main() -> None:
    cleanup_legacy_uzel()
    target = ROOT / "subscription.txt"
    if not check_chik_alive(target):
        refresh_chik_chirik()
    else:
        log.info("chik_chirik живой, оставляем")


if __name__ == "__main__":
    main()
