import os
import re
import time
import imaplib
import html as html_lib
import email as email_lib
from email.header import decode_header
import httpx


class MailTMClient:
    BASE = "https://api.mail.tm"

    def __init__(self):
        self.client = httpx.Client(
            timeout=30.0,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                              "AppleWebKit/537.36 (KHTML, like Gecko) "
                              "Chrome/122.0.0.0 Safari/537.36",
                "Accept": "application/json, application/ld+json, */*",
            },
        )
        self.email = None
        self.password = None
        self.token = None
        self._fallback = None

    def _extract_domains(self, payload) -> list[str]:
        items = []
        if isinstance(payload, list):
            items = payload
        elif isinstance(payload, dict):
            for key in ("hydra:member", "member", "domains", "data", "items"):
                val = payload.get(key)
                if isinstance(val, list):
                    items = val
                    break

        domains = []
        for item in items:
            if isinstance(item, str):
                dom = item.strip()
                if dom:
                    domains.append(dom)
                continue
            if not isinstance(item, dict):
                continue
            dom = (item.get("domain") or item.get("name") or "").strip()
            if not dom:
                continue
            active = item.get("isActive")
            if active is None:
                active = item.get("active", True)
            if bool(active):
                domains.append(dom)
        return domains

    def create(self) -> str:
        domains = []
        try:
            r = self.client.get(f"{self.BASE}/domains")
            r.raise_for_status()
            domains = self._extract_domains(r.json())
        except Exception:
            domains = []

        if not domains:
            self._fallback = GuerrillaMail()
            self.email = self._fallback.create()
            return self.email

        for domain in domains:
            rand_part = f"vpn{int(time.time())}{os_rand_suffix()}"
            candidate = f"{rand_part}@{domain}"
            password = f"Pwd_{int(time.time())}_Ok!"
            try:
                r_acc = self.client.post(
                    f"{self.BASE}/accounts",
                    json={"address": candidate, "password": password},
                )
                r_acc.raise_for_status()

                r_tok = self.client.post(
                    f"{self.BASE}/token",
                    json={"address": candidate, "password": password},
                )
                r_tok.raise_for_status()
                self.token = r_tok.json()["token"]
                self.email = candidate
                self.password = password
                self.client.headers["Authorization"] = f"Bearer {self.token}"
                return self.email
            except Exception:
                continue

        self._fallback = GuerrillaMail()
        self.email = self._fallback.create()
        return self.email

    def _iter_messages(self, timeout=180, poll=5):
        if self._fallback is not None:
            yield from self._fallback._iter_messages(timeout=timeout, poll=poll)
            return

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
        if self._fallback is not None:
            return self._fallback.wait_code(timeout=timeout, poll=poll)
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
        if self._fallback is not None:
            return self._fallback.wait_link(pattern=pattern, timeout=timeout, poll=poll)
        regex = re.compile(pattern)
        for body, text in self._iter_messages(timeout=timeout, poll=poll):
            raw = html_lib.unescape(body.replace("\\/", "/"))
            for blob in (raw, text):
                match = regex.search(blob)
                if match:
                    return match.group(0)
        return None

    def close(self):
        try:
            self.client.close()
        finally:
            if self._fallback is not None:
                self._fallback.close()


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


class IMAPMailClient:
    """Клиент для не-disposable ящика через IMAP (GitHub Secrets)."""

    def __init__(self):
        self.host = (os.getenv("IMAP_HOST") or "").strip()
        self.port = int((os.getenv("IMAP_PORT") or "993").strip())
        self.user = (os.getenv("IMAP_USER") or "").strip()
        self.password = (os.getenv("IMAP_PASS") or "").strip()
        self.mailbox = (os.getenv("IMAP_MAILBOX") or "INBOX").strip()
        self.email = self.user
        self._conn = None

    def create(self) -> str:
        if not (self.host and self.user and self.password):
            raise RuntimeError("Не заданы IMAP_HOST / IMAP_USER / IMAP_PASS в GitHub Secrets")
        self._conn = imaplib.IMAP4_SSL(self.host, self.port)
        self._conn.login(self.user, self.password)
        self._conn.select(self.mailbox)
        return self.email

    def _extract_bodies(self, msg) -> tuple[str, str]:
        html_parts = []
        text_parts = []
        if msg.is_multipart():
            for part in msg.walk():
                ctype = (part.get_content_type() or "").lower()
                disp = (part.get("Content-Disposition") or "").lower()
                if "attachment" in disp:
                    continue
                payload = part.get_payload(decode=True)
                if not payload:
                    continue
                charset = part.get_content_charset() or "utf-8"
                decoded = payload.decode(charset, errors="replace")
                if ctype == "text/html":
                    html_parts.append(decoded)
                elif ctype == "text/plain":
                    text_parts.append(decoded)
        else:
            payload = msg.get_payload(decode=True)
            if payload:
                charset = msg.get_content_charset() or "utf-8"
                decoded = payload.decode(charset, errors="replace")
                if (msg.get_content_type() or "").lower() == "text/html":
                    html_parts.append(decoded)
                else:
                    text_parts.append(decoded)

        body = "\n".join(html_parts) or "\n".join(text_parts)
        text = html_lib.unescape(re.sub(r"<[^>]+>", " ", body))
        return body, text

    def _iter_messages(self, timeout=180, poll=5):
        if self._conn is None:
            self.create()
        deadline = time.time() + timeout
        seen_uids = set()
        while time.time() < deadline:
            try:
                self._conn.select(self.mailbox)
                typ, data = self._conn.uid("search", None, "ALL")
                if typ == "OK" and data and data[0]:
                    uids = data[0].split()[-20:]
                    for uid in reversed(uids):
                        if uid in seen_uids:
                            continue
                        typ_f, msg_data = self._conn.uid("fetch", uid, "(RFC822)")
                        if typ_f != "OK" or not msg_data or not msg_data[0]:
                            continue
                        raw_bytes = msg_data[0][1]
                        msg = email_lib.message_from_bytes(raw_bytes)
                        subj_raw = msg.get("Subject", "")
                        parts = decode_header(subj_raw)
                        subject = "".join(
                            (p.decode(enc or "utf-8", errors="replace") if isinstance(p, bytes) else p)
                            for p, enc in parts
                        )
                        seen_uids.add(uid)
                        body, text = self._extract_bodies(msg)
                        yield f"{subject}\n{body}", f"{subject}\n{text}"
            except Exception:
                pass
            time.sleep(poll)

    def wait_code(self, timeout=180, poll=5) -> str:
        for _body, text in self._iter_messages(timeout=timeout, poll=poll):
            match = re.search(r"(?<!\d)(\d{4,6})(?!\d)", text)
            if match:
                return match.group(1)
        raise TimeoutError("Код не пришёл по IMAP")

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
        if self._conn is not None:
            try:
                self._conn.logout()
            except Exception:
                pass
            self._conn = None


def os_rand_suffix() -> str:
    return str(int((time.time() * 1000) % 100000))


def get_mail_client(backend: str):
    backend = (backend or "").strip().lower()
    if backend in ("mailtm", "mail.tm"):
        return MailTMClient()
    if backend in ("guerrilla", "guerrillamail"):
        return GuerrillaMail()
    if backend in ("imap", "email"):
        return IMAPMailClient()
    raise ValueError(f"Неизвестный backend: {backend}")
