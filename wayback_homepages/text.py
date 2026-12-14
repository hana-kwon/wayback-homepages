"""Visible text from an archived HTML page: title, meta description, body text with block breaks."""
import html
import re
from html.parser import HTMLParser

SKIP = {"script", "style", "noscript", "svg", "template", "iframe"}
BLOCK = {"p", "div", "br", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article", "tr", "td",
         "th", "header", "footer", "nav", "main", "aside", "blockquote", "pre", "table", "form", "figcaption", "dd", "dt"}
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
EMAIL_TAIL = re.compile(r"\[email\]@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")  # addresses glued together without a space
META_CHARSET = re.compile(rb"""<meta[^>]+charset=["']?\s*([A-Za-z0-9_\-:.]+)""", re.I)


class _Parser(HTMLParser):
    def __init__(self, drop_nav, include_alt):
        super().__init__(convert_charrefs=True)
        self.include_alt = include_alt
        self.drop = SKIP | ({"nav", "footer"} if drop_nav else set())
        self.title, self.meta, self.lang, self.parts = "", "", "", []
        self.skip = 0
        self.in_title = False

    def handle_starttag(self, tag, attrs):
        a = {k: (v or "") for k, v in attrs}
        if tag == "html" and a.get("lang"):
            self.lang = a["lang"]
        if tag in self.drop:
            self.skip += 1
        elif tag == "title":
            self.in_title = True
        elif tag == "meta" and (a.get("name", "").lower() == "description" or a.get("property", "").lower() == "og:description"):
            self.meta = self.meta or a.get("content", "")
        elif tag == "img" and self.include_alt and a.get("alt") and not self.skip:
            self.parts.append(" " + a["alt"] + " ")
        if tag in BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.drop and self.skip:
            self.skip -= 1
        elif tag == "title":
            self.in_title = False
        if tag in BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if self.in_title:
            self.title += data
        elif not self.skip:
            self.parts.append(data)


def decode_html(raw, header_charset=None):
    """Bytes -> str using the HTTP charset, then a <meta charset>, then UTF-8 (errors replaced)."""
    for enc in (header_charset, _meta_charset(raw), "utf-8"):
        if not enc:
            continue
        try:
            return raw.decode(enc)
        except (LookupError, UnicodeDecodeError):
            continue
    return raw.decode("utf-8", errors="replace")


def _meta_charset(raw):
    m = META_CHARSET.search(raw[:4096])
    return m.group(1).decode("ascii", "ignore") if m else None


def extract(page, drop_nav=False, include_alt=False):
    """HTML (str) -> dict(title, meta_description, lang, text). Whitespace collapsed; one line per block."""
    p = _Parser(drop_nav, include_alt)
    p.feed(page)
    p.close()
    lines = (" ".join(line.split()) for line in "".join(p.parts).split("\n"))
    body = "\n".join(l for l in lines if l)
    return {"title": " ".join(p.title.split()), "meta_description": " ".join(html.unescape(p.meta).split()),
            "lang": p.lang, "text": body}


def mask_emails(text):
    """Replace e-mail addresses with [email]; return (masked text, number replaced)."""
    a, n1 = EMAIL.subn("[email]", text)
    b, n2 = EMAIL_TAIL.subn("[email]", a)
    return b, n1 + n2
