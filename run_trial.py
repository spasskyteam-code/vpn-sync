import logging
import os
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


def check_chik_alive(path: Path) -> bool:
    if FORCE_REFRESH or not path.exists():
        return False
    content = path.read_text(encoding="utf-8", errors="ignore").strip()
    if not content:
        return False
    first_url = next(
        (line.strip() for line in content.splitlines() if line.strip().startswith("http")),
        None,
    )
    if not first_url:
        return True
    try:
        with httpx.Client(timeout=15.0, follow_redirects=True) as client:
            r = client.get(first_url)
            return r.status_code < 400 and bool(r.text.strip())
    except Exception:
        return False


def refresh_chik_chirik() -> None:
    try:
        import vpn_provider

        if hasattr(vpn_provider, "refresh_subscription"):
            sub = vpn_provider.refresh_subscription()
        elif hasattr(vpn_provider, "get_subscription"):
            sub = vpn_provider.get_subscription()
        else:
            log.warning("chik_chirik: нет точки входа в vpn_provider.py")
            return
        if sub:
            (ROOT / "subscription.txt").write_text(str(sub).strip() + "\n", encoding="utf-8")
            log.info("chik_chirik обновлён -> subscription.txt")
    except Exception as exc:
        log.error("Ошибка chik_chirik: %s", exc)


def main() -> None:
    target = ROOT / "subscription.txt"
    if not check_chik_alive(target):
        refresh_chik_chirik()
    else:
        log.info("chik_chirik живой, оставляем")
    log.info("uzel и gayka отключены в автоцикле")


if __name__ == "__main__":
    main()
