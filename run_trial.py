import json
import logging
import os
import re
from pathlib import Path
import httpx

from temp_mail import get_mail_client

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger("run_trial")

ROOT = Path(__file__).resolve().parent
SUBS_DIR = ROOT / "subs"
SUBS_DIR.mkdir(parents=True, exist_ok=True)

FORCE_REFRESH = os.getenv("FORCE_REFRESH", "false").lower() in ("1", "true", "yes")
TEMP_MAIL_BACKEND = os.getenv("TEMP_MAIL_BACKEND", "mailtm").strip().lower()
GAYKA_ENABLED = os.getenv("GAYKA_ENABLED", "false").lower() in ("1", "true", "yes")
ZERO_UUID = "00000000-0000-0000-0000-000000000000"


def _is_uzel_payload_alive(raw_text: str) -> bool:
    text = (raw_text or "").strip()
    if not text or ZERO_UUID in text:
        return False

    compact = re.sub(r"\s+", "", text.lower())
    if (
        '"isactive":false' in compact
        or '"userstatus":"expired"' in compact
        or '"daysleft":0' in compact
        or "expired" in compact and "vless://" not in compact
    ):
        return False

    try:
        data = json.loads(text)
        if isinstance(data, dict):
            if data.get("isActive") is False:
                return False
            status = str(data.get("userStatus") or "").upper()
            if status in ("EXPIRED", "DISABLED", "BLOCKED", "INVALID"):
                return False
            days_left = data.get("daysLeft")
            if isinstance(days_left, (int, float)) and days_left <= 0:
                return False
            links = data.get("links")
            if isinstance(links, list):
                if not links or all(ZERO_UUID in str(x) for x in links):
                    return False
    except Exception:
        pass

    return True


def check_sub_alive(name: str, path: Path) -> bool:
    log.info("%s: проверяем живость подписки...", name)
    if not path.exists():
        log.info("%s: файла нет — обновляем", name)
        return False
    if FORCE_REFRESH:
        log.info("%s: FORCE_REFRESH=true — обновляем", name)
        return False

    content = path.read_text(encoding="utf-8", errors="ignore").strip()
    if not content:
        log.info("%s: файл пустой — обновляем", name)
        return False

    if name == "uzel":
        if not _is_uzel_payload_alive(content):
            log.warning("%s: локальный файл EXPIRED или заглушка — обновляем", name)
            return False

        first_url = next(
            (line.strip() for line in content.splitlines() if line.strip().startswith("http")),
            None,
        )
        if first_url:
            try:
                with httpx.Client(timeout=15.0, follow_redirects=True) as client:
                    r = client.get(first_url)
                    if r.status_code >= 400 or not _is_uzel_payload_alive(r.text):
                        log.warning("%s: ответ по URL протух или заглушка — обновляем", name)
                        return False
            except Exception as exc:
                log.warning("%s: ошибка проверки URL (%s) — обновляем", name, exc)
                return False

        log.info("%s: подписка живая — оставляем", name)
        return True

    first_url = next(
        (line.strip() for line in content.splitlines() if line.strip().startswith("http")),
        None,
    )
    if first_url:
        try:
            with httpx.Client(timeout=15.0, follow_redirects=True) as client:
                r = client.get(first_url)
                if r.status_code >= 400 or not r.text.strip():
                    log.warning("%s: URL вернул %s — обновляем", name, r.status_code)
                    return False
        except Exception as exc:
            log.warning("%s: ошибка проверки URL (%s) — обновляем", name, exc)
            return False

    log.info("%s: подписка живая — оставляем", name)
    return True


def refresh_chik_chirik() -> None:
    try:
        import vpn_provider
        if hasattr(vpn_provider, "refresh_subscription"):
            sub = vpn_provider.refresh_subscription()
        elif hasattr(vpn_provider, "get_subscription"):
            sub = vpn_provider.get_subscription()
        else:
            log.warning("chik_chirik: в vpn_provider нет известной точки входа — пропускаем")
            return
        if sub:
            (ROOT / "subscription.txt").write_text(str(sub).strip() + "\n", encoding="utf-8")
            log.info("Подписка chik_chirik обновлена → subscription.txt")
    except Exception as exc:
        log.error("Ошибка chik_chirik: %s", exc)


def refresh_uzel() -> None:
    target = SUBS_DIR / "uzel.txt"
    log.info("→ Обновляем Узел VPN (uzel.com.ru)")
    sub_url = os.getenv("UZEL_SUB_URL", "").strip()
    if not sub_url and target.exists():
        existing = target.read_text(encoding="utf-8", errors="ignore")
        m = re.search(r"https?://sub\.uzel\.com\.ru/api/sub/[^\s\"'}]+", existing)
        if m:
            sub_url = m.group(0)

    if not sub_url:
        log.warning("Узел: нет UZEL_SUB_URL и ссылки в subs/uzel.txt — пропускаем")
        return

    try:
        with httpx.Client(timeout=25.0, follow_redirects=True) as client:
            r = client.get(sub_url)
            r.raise_for_status()
            body = r.text.strip()
        if not _is_uzel_payload_alive(body):
            log.warning("Узел: сервер вернул EXPIRED/заглушку — старый subs/uzel.txt не затираем")
            return
        target.write_text(body + "\n", encoding="utf-8")
        log.info("Подписка uzel обновлена → subs/uzel.txt")
    except Exception as exc:
        log.error("Ошибка Uzel: %s", exc)


def refresh_gayka() -> None:
    if not GAYKA_ENABLED:
        log.info("→ Гайка VPN пропущена (GAYKA_ENABLED=false — нет не-disposable почты)")
        return

    target = SUBS_DIR / "gayka.txt"
    log.info("→ Обновляем Гайка VPN (gayka.me)")
    mail = get_mail_client(TEMP_MAIL_BACKEND)
    try:
        email = mail.create()
        log.info("Temp email: %s", email)
        if email.endswith("@guerrillamailblock.com") or email.endswith("@guerrillamail.com"):
            log.warning("Гайка VPN блокирует домены Guerrilla Mail — пропускаем ожидание")
            return

        link = mail.wait_link(timeout=60, poll=5)
        if not link:
            log.error("Не пришла ссылка подтверждения для Гайка VPN")
            return

        with httpx.Client(timeout=25.0, follow_redirects=True) as client:
            r = client.get(link)
            r.raise_for_status()
            text = r.text.strip()
            if text:
                target.write_text(text + "\n", encoding="utf-8")
                log.info("Подписка gayka обновлена → subs/gayka.txt")
    except Exception as exc:
        log.error("Ошибка Gayka: %s", exc)
    finally:
        mail.close()


def main() -> None:
    if not check_sub_alive("chik_chirik", ROOT / "subscription.txt"):
        refresh_chik_chirik()

    if not check_sub_alive("uzel", SUBS_DIR / "uzel.txt"):
        refresh_uzel()

    if not check_sub_alive("gayka", SUBS_DIR / "gayka.txt"):
        refresh_gayka()


if __name__ == "__main__":
    main()
