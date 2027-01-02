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


def _extract_sub_url(text: str) -> str | None:
    m = SUB_URL_RE.search(text or "")
    return m.group(0) if m else None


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


def refresh_chik_chirik() -> None:
    from temp_mail import get_mail_client
    from vpn_provider import VPNProvider

    backend = os.getenv("TEMP_MAIL_BACKEND", "mailtm").strip().lower()
    mail = get_mail_client(backend)
    provider = None
    try:
        email = mail.create()
        cfg = {
            "name": "Chik Chirik",
            "signup_url": "https://chik-chirikvpn.com/register",
            "selectors": {
                "email": "input[type='email'], input[name='email']",
                "submit": "button[type='submit']",
                "code_input": "input[name='code'], input[autocomplete='one-time-code']",
                "code_submit": "button[type='submit']",
            },
        }
        provider = VPNProvider(cfg, headless=True)
        provider.register(email)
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
