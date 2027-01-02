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
SUBS_DIR.mkdir(parents=True, exist_ok=True)

FORCE_REFRESH = os.getenv("FORCE_REFRESH", "false").lower() in ("1", "true", "yes")
SUB_URL_RE = re.compile(r"https?://sub\.chik-chirikvpn\.com/[A-Za-z0-9_\-./?=&%]+")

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
    url = _extract_sub_url(content)
    if not url:
        return False
    try:
        with httpx.Client(timeout=15.0, follow_redirects=True) as client:
            r = client.get(url)
            body = r.text.strip()
            if r.status_code >= 400 or not body:
                return False
            low = body.lower()
            if "expired" in low or "invalid" in low or "not found" in low:
                return False
            return True
    except Exception:
        return False


def _open_email_form(provider, cfg: dict) -> None:
    page = provider._page
    url = cfg["signup_url"]
    page.goto(url, wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(3000)

    email_sel = cfg["selectors"]["email"]
    if page.locator(email_sel).count() > 0:
        return

    for label in ("Войти", "Регистрация", "Личный кабинет", "Начать", "Попробовать"):
        btn = page.locator(f"button:has-text('{label}'), a:has-text('{label}')")
        if btn.count() > 0:
            try:
                btn.first.click(timeout=5000)
                page.wait_for_timeout(2500)
                if page.locator(email_sel).count() > 0:
                    return
            except Exception:
                pass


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
        _open_email_form(provider, cfg)

        try:
            provider._fill(cfg["selectors"]["email"], email)
            provider._click(cfg["selectors"]["submit"])
            provider._page.wait_for_timeout(3000)
        except Exception as exc:
            try:
                provider._page.screenshot(path="debug_chik_register.png", full_page=True)
                Path("debug_chik_register.html").write_text(provider._page.content(), encoding="utf-8")
                log.error("URL при сбое: %s", provider._page.url)
            except Exception:
                pass
            raise RuntimeError(f"Не удалось заполнить форму регистрации chik_chirik: {exc}") from exc

        code = mail.wait_code(timeout=180, poll=5)
        provider.confirm(code)
        sub = provider.get_subscription()
        if sub:
            (ROOT / "subscription.txt").write_text(str(sub).strip() + "\n", encoding="utf-8")
            log.info("chik_chirik обновлён -> subscription.txt")
    finally:
        if provider is not None:
            provider.close()
        mail.close()


def main() -> None:
    target = ROOT / "subscription.txt"
    if not check_chik_alive(target):
        refresh_chik_chirik()
    else:
        log.info("chik_chirik живой, оставляем")


if __name__ == "__main__":
    main()
