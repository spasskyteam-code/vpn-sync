import re
import time
import html as html_lib
import httpx


class MailTM:
    API = "https://api.guerrillamail.com/ajax.php"

    def __init__(self):
        self.client = httpx.Client(
            timeout=30.0,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                              "AppleWebKit/537.36 (KHTML, like Gecko) "
                              "Chrome/122.0.0.0 Safari/537.36"
            },
        )
        self.email = None
        self.sid_token = None

    def create(self) -> str:
        r = self.client.get(
            self.API,
            params={"f": "get_email_address", "lang": "en", "site": "guerrillamail.com"},
        )
        r.raise_for_status()
        data = r.json()
        self.email = data["email_addr"]
        self.sid_token = data["sid_token"]
        return self.email

    def _iter_messages(self, timeout=180, poll=5):
        deadline = time.time() + timeout
        seen_ids = set()
        while time.time() < deadline:
            try:
                r = self.client.get(
                    self.API,
                    params={"f": "check_email", "seq": "0", "sid_token": self.sid_token},
                )
                r.raise_for_status()
                messages = r.json().get("list", [])
                for m in messages:
                    subject = (m.get("mail_subject") or "").lower()
                    if "welcome" in subject:
                        continue
                    mail_id = str(m.get("mail_id") or "")
                    if not mail_id or mail_id in seen_ids:
                        continue
                    seen_ids.add(mail_id)

                    r2 = self.client.get(
                        self.API,
                        params={
                            "f": "fetch_email",
                            "email_id": mail_id,
                            "sid_token": self.sid_token,
                        },
                    )
                    r2.raise_for_status()
                    payload = r2.json()
                    body = payload.get("mail_body", "") or ""
                    text = html_lib.unescape(re.sub(r"<[^>]+>", " ", body))
                    yield body, text
            except Exception:
                pass
            time.sleep(poll)

    def wait_code(self, timeout=180, poll=5) -> str:
        for _body, text in self._iter_messages(timeout=timeout, poll=poll):
            match = re.search(r"(?<!\d)(\d{4,6})(?!\d)", text)
            if match:
                return match.group(1)
        raise TimeoutError("Код не пришёл с почты Guerrilla")

    def wait_link(
        self,
        pattern=r"https?://app\.gayka\.me/verify-email\?token=[A-Za-z0-9_\-]+",
        timeout=180,
        poll=5,
    ):
        regex = re.compile(pattern)
        for body, text in self._iter_messages(timeout=timeout, poll=poll):
            raw = html_lib.unescape(body.replace("\\/", "/"))
            for blob in (raw, text):
                match = regex.search(blob)
                if match:
                    return match.group(0)
        return None

    def close(self):
        self.client.close()


def get_mail_client(backend: str):
    if backend == "mailtm":
        return MailTM()
    raise ValueError(f"Неизвестный backend: {backend}")
