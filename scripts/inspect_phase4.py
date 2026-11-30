from pathlib import Path
import json

root = Path("data/raw/kb")
try:
    from pypdf import PdfReader
except ImportError:
    PdfReader = None

total = 0
for src in sorted(p for p in root.iterdir() if p.is_dir()):
    files = [f for f in src.rglob("*") if f.is_file()]
    print("=" * 80)
    print(src.name, "files:", len(files))
    for f in files[:40]:
        total += 1
        info = f"{f.stat().st_size/1e3:.0f} KB"
        if f.suffix.lower() == ".pdf" and PdfReader:
            try:
                r = PdfReader(str(f))
                txt = (r.pages[0].extract_text() or "")[:150].replace("\n", " ")
                info += f" | pages={len(r.pages)} | text_on_p1={'yes' if txt.strip() else 'NO (scanned?)'} | {txt}"
            except Exception as e:
                info += f" | PDF error: {e!r}"[:120]
        print(" -", f.name, info)

urls = root / "urls.txt"
if urls.exists():
    print("urls.txt lines:", sum(1 for _ in open(urls, encoding="utf-8")))

for f in sorted(Path("data/raw/hf").glob("*.jsonl")):
    with open(f, encoding="utf-8") as fh:
        first = json.loads(next(fh))
    n = sum(1 for _ in open(f, encoding="utf-8"))
    print("=" * 80); print(f.name, "rows:", n); print("keys:", list(first.keys()))
    print({k: str(v)[:100] for k, v in first.items()})
print("\nTOTAL kb files listed:", total)