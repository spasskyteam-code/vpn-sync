import re
import time
import html as html_lib
import httpx


class MailTMClient:
    BASE = "https://api.mail.tm"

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
        self.password = None
        self.token = None

    def create(self) -> str:
        r = self.client.get(f"{self.BASE}/domains")
        r.raise_for_status()
        domains = r.json()
        if isinstance(domains, dict):
            domains = domains.get("hydra:member", [])
        domain = None
        for d in domains:
            if d.get("isActive", True) and d.get("domain"):
                domain = d["domain"]
                break
        if not domain:
            raise RuntimeError("Mail.tm: нет активных доменов")

        rand_part = f"vpn{int(time.time())}{os_rand_suffix()}"
        self.email = f"{rand_part}@{domain}"
        self.password = f"Pwd_{int(time.time())}_Ok!"

        r_acc = self.client.post(
            f"{self.BASE}/accounts",
            json={"address": self.email, "password": self.password},
        )
        r_acc.raise_for_status()

        r_tok = self.client.post(
            f"{self.BASE}/token",
            json={"address": self.email, "password": self.password},
        )
        r_tok.raise_for_status()
        self.token = r_tok.json()["token"]
        self.client.headers["Authorization"] = f"Bearer {self.token}"
        return self.email

    def _iter_messages(self, timeout=180, poll=5):
        deadline = time.time() + timeout
        seen_ids = set()
        while time.time() < deadline:
            try:
                r = self.client.get(f"{self.BASE}/messages")
                r.raise_for_status()
                data = r.json()
                msgs = data if isinstance(data, list) else data.get("hydra:member", [])
                for m in msgs:
                    msg_id = str(m.get("id") or "")
                    if not msg_id or msg_id in seen_ids:
                        continue
                    seen_ids.add(msg_id)

                    r2 = self.client.get(f"{self.BASE}/messages/{msg_id}")
                    r2.raise_for_status()
                    payload = r2.json()
                    text_part = payload.get("text") or ""
                    html_parts = payload.get("html") or []
                    if isinstance(html_parts, list):
                        html_part = "\n".join(str(x) for x in html_parts)
                    else:
                        html_part = str(html_parts)
                    body = html_part or text_part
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
        raise TimeoutError("Код не пришёл с почты Mail.tm")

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


class GuerrillaMail:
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


def os_rand_suffix() -> str:
    return str(int((time.time() * 1000) % 100000))


def get_mail_client(backend: str):
    if backend in ("mailtm", "mail.tm"):
        return MailTMClient()
    if backend in ("guerrilla", "guerrillamail"):
        return GuerrillaMail()
    raise ValueError(f"Неизвестный backend: {backend}")
