import re
import html
import logging
from playwright.sync_api import sync_playwright

log = logging.getLogger(__name__)

SUB_RE = re.compile(r'https?://sub\.chik-chirikvpn\.com/[A-Za-z0-9_\-./?=&%]+')
TRAILING_JUNK_RE = re.compile(r'["\'<>\\)\]},;]+$')


class VPNProvider:
    def __init__(self, cfg: dict, headless=True):
        self.cfg = cfg
        self.sel = cfg["selectors"]
        self.name = cfg["name"].replace(" ", "_").lower()
        self.headless = headless
        self._pw = None
        self._browser = None
        self._page = None
        self._captured = []

    def _start(self):
        self._pw = sync_playwright().start()
        self._browser = self._pw.chromium.launch(headless=self.headless)
        ctx = self._browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/122.0.0.0 Safari/537.36"
            )
        )
        try:
            ctx.grant_permissions(["clipboard-read", "clipboard-write"])
        except Exception:
            pass
        self._page = ctx.new_page()
        self._page.on("response", self._on_response)

    def _on_response(self, response):
        try:
            url = response.url or ""
            if "chik-chirikvpn.com" in url or "sub.chik-chirikvpn.com" in url:
                txt = response.text()
                if txt and "sub.chik-chirikvpn.com" in txt:
                    self._captured.append(txt)
        except Exception:
            pass

    def _fill(self, selector: str, value: str):
        self._page.locator(selector).first.fill(value)

    def _fill_code(self, code: str) -> bool:
        boxes = self._page.locator("input[id^='otp-input-']")
        if boxes.count() > 0:
            for i, digit in enumerate(code):
                box = self._page.locator(f"#otp-input-{i}")
                if box.count() == 0:
                    box = boxes.nth(min(i, boxes.count() - 1))
                box.click()
                box.fill("")
                self._page.keyboard.type(digit, delay=50)
            return True

        try:
            self._page.locator(self.sel["code_input"]).first.fill(code)
            return False
        except Exception:
            inputs = self._page.locator("input:visible")
            for i in range(inputs.count()):
                el = inputs.nth(i)
                typ = (el.get_attribute("type") or "text").lower()
                if typ in ("hidden", "submit", "checkbox", "radio", "email"):
                    continue
                if "@" in (el.input_value() or ""):
                    continue
                el.fill(code)
                return False
            raise

    def _click(self, selector: str, timeout: int = 6000):
        try:
            self._page.locator(selector).first.click(timeout=timeout)
        except Exception:
            self._page.keyboard.press("Enter")

    def register(self, email: str):
        self._start()
        self._page.goto(self.cfg["signup_url"], wait_until="domcontentloaded", timeout=60000)
        self._page.wait_for_timeout(2000)
        self._fill(self.sel["email"], email)
        self._click(self.sel["submit"])
        self._page.wait_for_timeout(3000)

    def confirm(self, code: str):
        self._page.wait_for_timeout(1500)
        used_otp = self._fill_code(code)
        self._page.wait_for_timeout(1500)

        if used_otp:
            self._page.keyboard.press("Enter")
        else:
            self._click(self.sel["code_submit"], timeout=5000)

        self._page.wait_for_timeout(5000)

    def _normalize_sub(self, raw_url: str) -> str:
        cleaned = TRAILING_JUNK_RE.sub("", raw_url.strip())
        if cleaned.endswith("&amp"):
            cleaned = cleaned[:-4]
        return cleaned

    def _clean_and_find(self, raw: str):
        if not raw:
            return None
        s = raw.replace("\\/", "/")
        s = html.unescape(s)
        candidates = [
            s,
            re.sub(r"\s+", "", s),
            re.sub(r"<[^>]+>", " ", s),
        ]
        for cand in candidates:
            m = SUB_RE.search(cand)
            if m:
                url = self._normalize_sub(m.group(0))
                if len(url) > len("https://sub.chik-chirikvpn.com/"):
                    return url
        return None

    def _extract_key(self):
        for item in self._captured:
            key = self._clean_and_find(item)
            if key:
                return key

        try:
            items = self._page.evaluate("""() => {
                const arr = [];
                document.querySelectorAll('input, textarea').forEach(el => {
                    if (el.value) arr.push(el.value);
                });
                document.querySelectorAll('a[href]').forEach(el => {
                    const h = el.getAttribute('href');
                    if (h) arr.push(h);
                });
                document.querySelectorAll('[data-clipboard-text], [data-url], [data-link], [data-sub], [title], [aria-label]').forEach(el => {
                    for (const attr of ['data-clipboard-text', 'data-url', 'data-link', 'data-sub', 'title', 'aria-label']) {
                        const v = el.getAttribute(attr);
                        if (v) arr.push(v);
                    }
                });
                if (document.body) {
                    arr.push(document.body.innerText || '');
                    arr.push(document.body.textContent || '');
                }
                if (document.documentElement) arr.push(document.documentElement.innerHTML || '');
                return arr;
            }""")
            for item in items:
                key = self._clean_and_find(item)
                if key:
                    return key
        except Exception as e:
            log.info("JS extract error: %s", e)

        try:
            key = self._clean_and_find(self._page.content())
            if key:
                return key
        except Exception:
            pass

        return None

    def _has_active_tariff(self) -> bool:
        try:
            txt = self._page.locator("body").inner_text(timeout=3000)
            return (
                ("дня осталось" in txt)
                or ("дней осталось" in txt)
                or ("Действует до" in txt)
                or ("Ссылка на подписку" in txt)
            )
        except Exception:
            return False

    def _js_click_trial(self):
        try:
            clicked = self._page.evaluate("""() => {
                const els = Array.from(document.querySelectorAll('button, a, [role=button], div[onclick]'));
                const el = els.find(e => {
                    const r = e.getBoundingClientRect();
                    if (r.width === 0 || r.height === 0) return false;
                    const t = (e.innerText || '').toLowerCase();
                    return t.includes('попробовать бесплатно');
                });
                if (el) {
                    el.scrollIntoView({block: 'center'});
                    el.click();
                    return (el.innerText || '').trim().slice(0, 60);
                }
                return null;
            }""")
            if clicked:
                log.info("JS clicked: %s", clicked.replace("\n", " / "))
            return clicked
        except Exception as e:
            log.info("JS click error: %s", e)
            return None

    def _activate_trial(self):
        for attempt in range(1, 5):
            self._js_click_trial()
            for _ in range(6):
                self._page.wait_for_timeout(2000)
                if self._extract_key() or self._has_active_tariff():
                    return True
            try:
                txt = self._page.locator("body").inner_text(timeout=3000)
                log.info("Текст после клика (%d): %s", attempt, txt[-300:].replace("\n", " | "))
            except Exception:
                pass
        return False

    def get_subscription(self) -> str:
        self._page.wait_for_timeout(3000)

        if "chik" in self.name:
            key = self._extract_key()
            if key:
                return key

            if not self._has_active_tariff():
                self._activate_trial()

            for attempt in range(15):
                key = self._extract_key()
                if key:
                    return key

                if attempt in (1, 5, 9):
                    try:
                        self._page.evaluate("""() => {
                            const btns = Array.from(document.querySelectorAll('button, a, [role=button]'));
                            const closeBtn = btns.find(b =>
                                (b.innerText || '').trim() === '×' ||
                                (b.getAttribute('aria-label') || '').toLowerCase().includes('close')
                            );
                            if (closeBtn) closeBtn.click();
                            const connectBtn = btns.find(b =>
                                (b.innerText || '').toLowerCase().includes('подключить vpn')
                            );
                            if (connectBtn) {
                                connectBtn.scrollIntoView({block: 'center'});
                                connectBtn.click();
                            }
                        }""")
                        self._page.wait_for_timeout(2000)
                    except Exception:
                        pass

                if attempt in (3, 7) and not self._has_active_tariff():
                    self._activate_trial()

                if attempt == 10 and self._has_active_tariff():
                    try:
                        log.info("Chik: перезагружаем кабинет...")
                        self._page.goto(
                            "https://chik-chirikvpn.com/cabinet",
                            wait_until="domcontentloaded",
                            timeout=30000,
                        )
                        self._page.wait_for_timeout(4000)
                    except Exception:
                        pass

                log.info("Chik: ждём ссылку... (%d)", attempt + 1)
                self._page.wait_for_timeout(3000)

        html_dump = self._page.content()
        with open(f"debug_{self.name}_cabinet.html", "w", encoding="utf-8") as f:
            f.write(html_dump)

        try:
            log.error("Chik cabinet URL: %s | title: %s", self._page.url, self._page.title())
        except Exception:
            pass

        snippets = re.findall(r'.{0,60}sub\.chik-chirikvpn\.com.{0,60}', html_dump)
        if snippets:
            log.info("Найдены фрагменты с sub.chik-chirikvpn.com: %s", snippets[:5])

        raise RuntimeError("Ключ подписки не найден. См. debug_*_cabinet.html")

    def close(self):
        if self._browser:
            self._browser.close()
        if self._pw:
            self._pw.stop()
