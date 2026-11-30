"""
Ingest the knowledge base: PDFs and HTML in data\raw\kb\<source>\ -> chunks.jsonl

Run: python -m src.phase4.ingest

Per file: extract text, normalise (NFKC, plain quotes and dashes, control characters
removed, page-number lines removed, repeated headers/footers removed), derive title
and date, then chunk:
  * numbered Q/Ans documents (RBI FAQs): one chunk per Q with its answer
    (split only if longer than CHUNK_MAX_WORDS_QA, repeating the question);
  * other documents: by headings, otherwise by paragraphs with overlap.
Near-duplicate chunks are dropped. Files with no text are logged to
reports\ingest_skipped.csv. Prints chunk counts per source and 3 cleaned sample
chunks per source.
"""
from __future__ import annotations

import csv
import json
import random
import re
import unicodedata
import zlib
from collections import Counter, defaultdict
from datetime import date

from . import config

try:
    from pypdf import PdfReader
except ImportError:
    PdfReader = None
try:
    from bs4 import BeautifulSoup
except ImportError:
    BeautifulSoup = None

# ------------------------------------------------------------------ text cleaning
_MOJIBAKE = {
    "\u00e2\u20ac\u2122": "'", "\u00e2\u20ac\u0153": '"', "\u00e2\u20ac\u009d": '"',
    "\u00e2\u20ac\u201c": "-", "\u00e2\u20ac\u201d": "-", "\u00c3\u00a2\u00e2\u201a\u00ac\u00e2\u201e\u00a2": "'",
}
_REPL = {
    "\u2018": "'", "\u2019": "'", "\u201a": "'", "\u201b": "'", "\u2032": "'",
    "\u201c": '"', "\u201d": '"', "\u201e": '"', "\u201f": '"', "\u2033": '"',
    "\u2013": "-", "\u2014": "-", "\u2015": "-", "\u2212": "-", "\u2010": "-", "\u2011": "-",
    "\u2022": "- ", "\u25cf": "- ", "\u25aa": "- ", "\u25e6": "- ", "\u2023": "- ",
    "\uf0b7": "- ", "\uf0a7": "- ", "\uf076": "- ",
}
_TRANS = str.maketrans(_REPL)
SUSPECT_RE = re.compile("[\u2310\u00c6]|\u00c3.|\u00e2\u20ac")
PAGE_NUM_RE = re.compile(r"^\s*(?:page\s*)?\d{1,3}(?:\s*(?:of|/)\s*\d{1,3})?\s*$|^\s*-\s*\d{1,3}\s*-\s*$", re.I)
URL_PREFIX_RE = re.compile(r"^\s*(?:https?://\S+|www\.\S+)\s*", re.I)

ITEM_RE = re.compile(r"^\s*(?:Q(?:uestion)?\s*\.?\s*)?(\d{1,3})\s*[\.\):]\s+\S")
BULLET_RE = re.compile(r"^\s*(?:[-*]\s+|\([A-Za-z0-9]{1,4}\)\s+|[a-z]\)\s+|\d+\.\d+\s+)")
SMALL_WORDS = {"of", "and", "the", "for", "in", "on", "to", "a", "an", "with", "by", "or", "at", "from", "vs", "is", "are"}


def norm_chars(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x0c", "\n")
    for bad, good in _MOJIBAKE.items():
        text = text.replace(bad, good)
    text = unicodedata.normalize("NFKC", text)
    text = text.translate(_TRANS)
    return "".join(ch for ch in text if ch in "\n\t" or not unicodedata.category(ch).startswith("C"))


def clean_lines(text: str) -> list[str]:
    lines = []
    for l in norm_chars(text).split("\n"):
        l = re.sub(r"[ \t]+", " ", l).strip()
        if l and PAGE_NUM_RE.match(l):
            continue
        lines.append(l)
    return lines


def _edge_key(l: str) -> str:
    return re.sub(r"\d+", "#", l.lower()).strip()


def remove_repeated(page_lines: list[list[str]]) -> list[list[str]]:
    """Remove lines that repeat in the first/last 3 lines of many pages (headers, footers)."""
    n = len(page_lines)
    if n < 4:
        return page_lines
    counts: Counter = Counter()
    for lines in page_lines:
        ne = [l for l in lines if l]
        counts.update({_edge_key(l) for l in ne[:3] + ne[-3:] if _edge_key(l)})
    thr = max(3, int(0.4 * n))
    bad = {k for k, c in counts.items() if c >= thr and len(k) <= 140}
    return [[l for l in lines if not l or _edge_key(l) not in bad] for lines in page_lines]


# ------------------------------------------------------------------ paragraphs and headings
def looks_like_heading(s: str) -> bool:
    if s.startswith("## "):
        return True
    words = s.split()
    if not words or len(words) > 12 or len(s) > 90 or s[-1] in ".,;:!?":
        return False
    if ITEM_RE.match(s) or BULLET_RE.match(s):
        return False
    if re.match(r"^(?:\d+(?:\.\d+)*|[IVX]+)[\.\)]?\s+[A-Z]", s):
        return True
    if not s[0].isupper():
        return False
    if s.isupper() and len(s) > 3:
        return True
    if len(words) > 10:
        return False
    letters = [w for w in words if re.search(r"[A-Za-z]", w)]
    if not letters:
        return False
    caps = [w for w in letters if w[0].isupper() or w.lower() in SMALL_WORDS]
    return len(caps) / len(letters) >= 0.8


def reflow(lines: list[str], page):
    """Join hard-wrapped lines into paragraphs. Returns [(page, text, kind)], kind 'p' or 'h'."""
    lens = sorted(len(l) for l in lines if l.strip())
    width = lens[int(0.9 * (len(lens) - 1))] if lens else 80
    paras, cur, prev = [], [], ""

    def flush():
        if cur:
            paras.append((page, " ".join(cur), "p"))
            cur.clear()

    for raw in lines:
        l = raw.strip()
        if not l:
            flush()
            prev = ""
            continue
        ends = bool(prev) and prev[-1] in ".?!:"
        if cur and (ITEM_RE.match(l) or BULLET_RE.match(l) or (ends and len(prev) < 0.6 * width)):
            flush()
        if (not cur or ends) and looks_like_heading(l):
            flush()
            paras.append((page, l[3:].strip() if l.startswith("## ") else l, "h"))
            prev = ""
            continue
        cur.append(l)
        prev = l
    flush()
    return paras


# ------------------------------------------------------------------ chunking
def wc(t: str) -> int:
    return len(t.split())


def split_units(paras, max_words):
    units = []
    for page, text, kind in paras:
        if wc(text) <= max_words:
            units.append((page, text, kind))
            continue
        buf, n = [], 0
        for s in re.split(r"(?<=[.!?])\s+", text):
            sw = wc(s)
            if sw > max_words:
                if buf:
                    units.append((page, " ".join(buf), "p"))
                    buf, n = [], 0
                w = s.split()
                for i in range(0, len(w), max_words):
                    units.append((page, " ".join(w[i:i + max_words]), "p"))
                continue
            if buf and n + sw > max_words:
                units.append((page, " ".join(buf), "p"))
                buf, n = [], 0
            buf.append(s)
            n += sw
        if buf:
            units.append((page, " ".join(buf), "p"))
    return units


def pack(units, target, overlap, min_words):
    """Greedy packing with word overlap. Returns [(units, section_at_start)]."""
    groups, cur, cw = [], [], 0
    sec_last, sec_start = None, None
    for u in units:
        uw = wc(u[1])
        if u[2] == "h" and cw >= min_words:
            if cur:
                groups.append((cur, sec_start))
            cur, cw, sec_start = [], 0, sec_last
        elif cur and cw + uw > target:
            groups.append((cur, sec_start))
            tail, tw = [], 0
            for x in reversed(cur):
                xw = wc(x[1])
                if x[2] == "h" or tw + xw > overlap:
                    break
                tail.insert(0, x)
                tw += xw
            cur, cw, sec_start = tail, tw, sec_last
        cur.append(u)
        cw += uw
        if u[2] == "h":
            sec_last = u[1]
    if cur:
        groups.append((cur, sec_start))
    return groups


def _mk(units, fixed=None, carried=None):
    pages = [p for p, _, _ in units if p is not None]
    first_h = next((t for _, t, k in units if k == "h"), None)
    return {
        "text": "\n".join(t for _, t, _ in units).strip(),
        "page": pages[0] if pages else None,
        "page_end": pages[-1] if pages else None,
        "section": (fixed or first_h or carried or "")[:120],
    }


def pack_segment(paras, fixed=None, qa=False, prefix=""):
    if not paras:
        return []
    if qa and sum(wc(t) for _, t, _ in paras) <= config.CHUNK_MAX_WORDS_QA:
        return [_mk(paras, fixed)]
    units = split_units(paras, config.CHUNK_TARGET_WORDS)
    out = []
    for gi, (g, carried) in enumerate(pack(units, config.CHUNK_TARGET_WORDS, config.OVERLAP_WORDS, config.MIN_SECTION_WORDS)):
        c = _mk(g, fixed, carried)
        if qa and gi > 0:
            c["text"] = f"{prefix} (continued) {c['text']}"
        out.append(c)
    return out


def detect_items(paras):
    marks, last = [], 0
    for i, (_, t, k) in enumerate(paras):
        if k != "p":
            continue
        m = ITEM_RE.match(t)
        if m:
            n = int(m.group(1))
            if last < n <= last + 3 and (last > 0 or n <= 2):
                marks.append(i)
                last = n
    return marks


def question_label(line: str) -> str:
    s = re.sub(r"^\s*(?:Q(?:uestion)?\s*\.?\s*)?\d{1,3}\s*[\.\):]\s*", "", line)
    s = re.sub(r"^(?:Query|Question)\s*:\s*", "", s, flags=re.I)
    return s[:110].strip()


def chunk_document(paras):
    marks = detect_items(paras)
    out = []
    if len(marks) >= 4:   # numbered Q/Ans document: keep each Q with its answer
        bounds = marks + [len(paras)]
        out += pack_segment(paras[:marks[0]])
        carry = []
        for j, start in enumerate(marks):
            seg = carry + paras[start:bounds[j + 1]]
            carry = []
            while j < len(marks) - 1 and len(seg) > 1 and seg[-1][2] == "h":
                carry.insert(0, seg.pop())   # a section heading belongs to the next question
            qline = next((t for _, t, k in seg if k == "p" and ITEM_RE.match(t)), seg[0][1])
            out += pack_segment(seg, fixed=question_label(qline), qa=True, prefix=" ".join(qline.split()[:30]))
        return out
    return pack_segment(paras)


# ------------------------------------------------------------------ dedupe
class Deduper:
    def __init__(self, thr: float):
        self.thr = thr
        self.sets: list[set] = []
        self.buckets: dict = defaultdict(list)

    @staticmethod
    def shingles(text: str) -> set:
        w = re.findall(r"[a-z0-9]+", text.lower())
        k = config.DEDUP_SHINGLE
        if len(w) < k:
            return {" ".join(w)}
        return {" ".join(w[i:i + k]) for i in range(len(w) - k + 1)}

    def is_dup(self, text: str) -> bool:
        sh = self.shingles(text)
        keys = sorted(zlib.crc32(s.encode()) for s in sh)[:8]
        cand = set()
        for k in keys:
            cand.update(self.buckets.get(k, ()))
        for j in cand:
            other = self.sets[j]
            union = len(sh | other)
            if union and len(sh & other) / union >= self.thr:
                return True
        idx = len(self.sets)
        self.sets.append(sh)
        for k in keys:
            self.buckets[k].append(idx)
        return False


# ------------------------------------------------------------------ dates and titles
MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
_MON = r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
DATE_RES = [
    (re.compile(rf"\b{_MON}\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+((?:19|20)\d{{2}})\b", re.I), "mdy"),
    (re.compile(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+{_MON}\.?,?\s+((?:19|20)\d{{2}})\b", re.I), "dmy"),
    (re.compile(r"\b(\d{1,2})[/.-](\d{1,2})[/.-]((?:19|20)\d{2})\b"), "num"),
]


def find_dates(text: str):
    found = []
    for rx, kind in DATE_RES:
        for m in rx.finditer(text):
            try:
                if kind == "mdy":
                    dt = date(int(m.group(3)), MONTHS[m.group(1)[:3].lower()], int(m.group(2)))
                elif kind == "dmy":
                    dt = date(int(m.group(3)), MONTHS[m.group(2)[:3].lower()], int(m.group(1)))
                else:
                    dt = date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
            except (ValueError, KeyError):
                continue
            found.append((m.start(), dt))
    return sorted(found)


def fmt_date(d: date) -> str:
    return f"{d.day} {d.strftime('%B')} {d.year}"


def derive_date(pre, fname: str):
    """Returns (display, iso, rule). See config.py assumption 6."""
    text_all = "\n".join("\n".join(ls) for _, ls in pre)
    first2 = "\n".join("\n".join(ls) for _, ls in pre[:2])
    first1 = "\n".join(pre[0][1]) if pre else ""
    for m in re.finditer(r"(?:updated|information|data)\s+as\s+(?:on|of|at)\s+([^\n]{0,45})", text_all, re.I):
        d = find_dates(m.group(1))
        if d:
            return fmt_date(d[0][1]), d[0][1].isoformat(), "text:as_on"
    m = re.search(r"(?<!\d)(\d{2})(\d{2})(20\d{2})(?!\d)", fname)
    if m:
        try:
            d = date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
            return fmt_date(d), d.isoformat(), "filename:ddmmyyyy"
        except ValueError:
            pass
    m = re.search(rf"(?<![a-z]){_MON}[a-z]*[\s_.-]*((?:19|20)\d{{2}})", fname, re.I)
    if m:
        mon = MONTHS[m.group(1)[:3].lower()]
        return f"{date(2000, mon, 1).strftime('%B')} {m.group(2)}", f"{m.group(2)}-{mon:02d}", "filename:month_year"
    for m in re.finditer(r"as\s+(?:on|of)\s+([^\n]{0,45})", first2, re.I):
        d = find_dates(m.group(1))
        if d:
            return fmt_date(d[0][1]), d[0][1].isoformat(), "text:generic_as_on"
    d = find_dates(first1)
    if d:
        return fmt_date(d[0][1]), d[0][1].isoformat(), "text:first_page_date"
    m = re.search(r"copyright\W{0,3}\s*((?:19|20)\d{2})", text_all[:6000], re.I)
    if m:
        return f"{m.group(1)} (copyright year)", m.group(1), "copyright_year"
    return "unknown", None, "unknown"


def guess_title(first_lines: list[str], meta_title: str | None, stem: str) -> str:
    if meta_title:
        return meta_title
    cands = []
    for l in first_lines:
        s = URL_PREFIX_RE.sub("", l).strip()
        s = re.split(r"\bcopyright\b", s, flags=re.I)[0].strip()
        if len(s) < 4:
            continue
        cands.append(s)
        if len(cands) == 3:
            break
    if not cands:
        return re.sub(r"[_-]+", " ", stem)
    title = cands[0]
    if (len(cands) > 1 and title[-1] not in ".?!" and cands[1][-1] not in ".?!"
            and len(cands[1]) <= 70 and len(title) + len(cands[1]) + 1 <= 130):
        title = f"{title} {cands[1]}"
    title = re.sub(r"\(\s*(?:updated\s+)?as on[^)]*\)", "", title, flags=re.I)
    title = re.sub(r"\(\s*[A-Za-z]+\s+\d{1,2},\s*\d{4}\s*\)", "", title)
    return re.sub(r"\s+", " ", title).strip(" -:")[:130] or re.sub(r"[_-]+", " ", stem)


def sane_meta_title(t) -> str | None:
    if not t:
        return None
    t = re.sub(r"\s+", " ", norm_chars(str(t))).strip()
    if len(t.split()) < 3 or re.search(r"\.(docx?|pdf|indd|pptx?|xlsx?)$|^microsoft|untitled", t, re.I):
        return None
    return t[:130]


# ------------------------------------------------------------------ loaders
def load_pdf(path):
    if PdfReader is None:
        raise RuntimeError("pypdf is not installed")
    reader = PdfReader(str(path))
    if reader.is_encrypted:
        reader.decrypt("")
    pages = []
    for i, page in enumerate(reader.pages, 1):
        try:
            pages.append((i, page.extract_text() or ""))
        except Exception:
            pages.append((i, ""))
    meta_title = None
    try:
        meta_title = sane_meta_title(reader.metadata.title if reader.metadata else None)
    except Exception:
        pass
    return pages, meta_title


BLOCK_TAGS = ["h1", "h2", "h3", "h4", "p", "li", "td", "th", "dt", "dd", "blockquote"]


def load_html(path):
    if BeautifulSoup is None:
        raise RuntimeError("beautifulsoup4 is not installed")
    raw = path.read_bytes()
    try:
        soup = BeautifulSoup(raw, "lxml")
    except Exception:
        soup = BeautifulSoup(raw, "html.parser")
    for tag in soup(["script", "style", "noscript", "nav", "footer", "header", "form", "aside"]):
        tag.decompose()
    title = None
    if soup.title and soup.title.string:
        title = sane_meta_title(soup.title.string)
    if not title:
        h1 = soup.find("h1")
        title = h1.get_text(" ", strip=True)[:130] if h1 else None
    blocks = []
    for el in soup.find_all(BLOCK_TAGS):
        if el.find(BLOCK_TAGS):
            continue
        txt = el.get_text(" ", strip=True)
        if not txt:
            continue
        blocks.append(("## " + txt) if el.name in ("h1", "h2", "h3", "h4") else txt)
    text = "\n\n".join(blocks)
    if len(text.split()) < config.MIN_DOC_WORDS:
        text = soup.get_text("\n")
    return [(None, text)], title


# ------------------------------------------------------------------ per-file pipeline
def process_file(path, source, overrides, url_map):
    rel = path.relative_to(config.KB_DIR).as_posix()
    info = {"file": path.name, "source": source, "pages": 0, "words": 0, "chunks": 0, "suspect_chars": 0}
    try:
        raw_pages, meta_title = load_pdf(path) if path.suffix.lower() == ".pdf" else load_html(path)
    except Exception as exc:
        return None, f"read error: {type(exc).__name__}: {exc}", info
    info["pages"] = len(raw_pages)
    info["suspect_chars"] = sum(len(SUSPECT_RE.findall(t)) for _, t in raw_pages)
    pre = [(pno, clean_lines(t)) for pno, t in raw_pages]
    info["words"] = sum(wc(l) for _, ls in pre for l in ls)
    if info["words"] < config.MIN_DOC_WORDS:
        return None, "no extractable text (scanned PDF needs OCR, or a challenge page)", info

    ov = overrides.get(path.name, {})
    title = ov.get("title") or guess_title(pre[0][1] if pre else [], meta_title, path.stem)
    if ov.get("date"):
        date_disp, date_iso, date_rule = ov["date"], None, "override"
    else:
        date_disp, date_iso, date_rule = derive_date(pre, path.name)
    url = ov.get("url") or url_map.get(rel)

    cleaned = remove_repeated([ls for _, ls in pre])
    paras = []
    for (pno, _), ls in zip(pre, cleaned):
        paras.extend(reflow(ls, pno))
    chunks = []
    qa_mode = len(detect_items(paras)) >= 4
    for c in chunk_document(paras):
        minw = config.MIN_KEEP_WORDS_QA if qa_mode else config.MIN_KEEP_WORDS
        if wc(c["text"]) < minw:
            continue
        c.update(source=source, title=title, file_name=path.name, doc_date=date_disp,
                 doc_date_iso=date_iso, date_source=date_rule, url=url, n_words=wc(c["text"]))
        chunks.append(c)
    info.update(title=title, date=date_disp, date_rule=date_rule, qa_mode=qa_mode)
    if not chunks:
        return None, "no chunks produced after cleaning", info
    return chunks, None, info


def main() -> int:
    config.setup_console()
    config.set_seed()
    config.ensure_dirs()
    if not config.KB_DIR.exists():
        print(f"[ingest] {config.KB_DIR} does not exist.")
        return 1
    overrides, url_map = {}, {}
    for p, target in ((config.OVERRIDES_FILE, "overrides"), (config.URL_MAP_FILE, "url_map")):
        if p.exists():
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                (overrides if target == "overrides" else url_map).update(data)
            except Exception as exc:
                print(f"[ingest] could not read {p.name}: {type(exc).__name__}")

    files = sorted(p for p in config.KB_DIR.rglob("*") if p.is_file() and p.suffix.lower() in {".pdf", ".html", ".htm"})
    print(f"[ingest] {len(files)} file(s) found under {config.KB_DIR}")
    dedup = Deduper(config.DEDUP_JACCARD)
    all_chunks, skipped, infos, dropped = [], [], [], 0
    for path in files:
        parts = path.relative_to(config.KB_DIR).parts
        source = parts[0] if len(parts) > 1 else "unknown"
        print(f"[ingest] reading {source}/{path.name}")
        chunks, reason, info = process_file(path, source, overrides, url_map)
        if chunks is None:
            print(f"    SKIPPED: {reason}")
            skipped.append({"file": f"{source}/{path.name}", "source": source, "reason": reason})
            continue
        kept = []
        for c in chunks:
            if dedup.is_dup(c["text"]):
                dropped += 1
            else:
                kept.append(c)
        stem = re.sub(r"[^a-z0-9]+", "", path.stem.lower())[:24]
        for i, c in enumerate(kept):
            c["chunk_id"] = f"{source}-{stem}-{i:04d}"
        info["chunks"] = len(kept)
        infos.append(info)
        all_chunks.extend(kept)
        flag = f" | WARNING {info['suspect_chars']} suspicious chars in raw text" if info["suspect_chars"] else ""
        print(f"    pages={info['pages']} words={info['words']} chunks={len(kept)} "
              f"mode={'Q&A' if info['qa_mode'] else 'paragraph'} date={info['date']} ({info['date_rule']}){flag}")

    with open(config.INGEST_SKIPPED_CSV, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["file", "source", "reason"])
        w.writeheader()
        w.writerows(skipped)
    with open(config.CHUNKS_FILE, "w", encoding="utf-8") as f:
        for c in all_chunks:
            f.write(json.dumps(c, ensure_ascii=False) + "\n")

    print("\n[ingest] ===== chunk counts per source =====")
    per_source = Counter(c["source"] for c in all_chunks)
    for s, n in sorted(per_source.items()):
        files_n = sum(1 for i in infos if i["source"] == s)
        avg = sum(c["n_words"] for c in all_chunks if c["source"] == s) / max(n, 1)
        print(f"  {s:8s} files={files_n:2d} chunks={n:5d} avg_words={avg:6.1f} (~{avg * config.TOKENS_PER_WORD:.0f} tokens)")
    print(f"  TOTAL    files={len(infos)} chunks={len(all_chunks)} near-duplicates dropped={dropped} skipped files={len(skipped)}")
    print(f"\n[ingest] ===== documents, titles and dates (check these!) =====")
    for i in infos:
        print(f"  {i['source']}/{i['file']}\n      title: {i['title']}\n      date : {i['date']}  [rule: {i['date_rule']}]")

    rng = random.Random(config.SEED)
    print(f"\n[ingest] ===== {config.SAMPLES_PER_SOURCE} cleaned sample chunks per source =====")
    for s in sorted(per_source):
        pool = [c for c in all_chunks if c["source"] == s]
        for c in rng.sample(pool, min(config.SAMPLES_PER_SOURCE, len(pool))):
            page = f"p.{c['page']}" if c["page"] else "no page"
            print(f"\n--- [{s}] {c['chunk_id']} | {c['file_name']} | {page} | section: {c['section'][:60]!r}")
            body = c["text"][:450] + (" [shown truncated]" if len(c["text"]) > 450 else "")
            print("\n".join("    | " + line for line in body.split("\n")))
    print(f"\n[ingest] wrote {config.CHUNKS_FILE}\n[ingest] skipped log: {config.INGEST_SKIPPED_CSV}")
    return 0 if all_chunks else 1


if __name__ == "__main__":
    raise SystemExit(main())