"""Download public-domain classics via the GITenberg mirror (Project
Gutenberg's official GitHub org) and strip the license header/footer."""
import json
import re
import sys
import urllib.request
from pathlib import Path

# (gutenberg_id, gitenberg_repo, slug, title, author, year)
BOOKS = [
    (1342, "Pride-and-Prejudice_1342", "pride-and-prejudice", "Pride and Prejudice", "Jane Austen", 1813),
    (2701, "Moby-Dick--Or-The-Whale_2701", "moby-dick", "Moby-Dick; or, The Whale", "Herman Melville", 1851),
    (11, "Alice-s-Adventures-in-Wonderland_11", "alices-adventures-in-wonderland", "Alice's Adventures in Wonderland", "Lewis Carroll", 1865),
    (84, "Frankenstein_84", "frankenstein", "Frankenstein; or, The Modern Prometheus", "Mary Shelley", 1818),
    (345, "Dracula_345", "dracula", "Dracula", "Bram Stoker", 1897),
    (1661, "The-Adventures-of-Sherlock-Holmes_1661", "adventures-of-sherlock-holmes", "The Adventures of Sherlock Holmes", "Arthur Conan Doyle", 1892),
    (1260, "Jane-Eyre_1260", "jane-eyre", "Jane Eyre", "Charlotte Brontë", 1847),
    (768, "Wuthering-Heights_768", "wuthering-heights", "Wuthering Heights", "Emily Brontë", 1847),
    (98, "A-Tale-of-Two-Cities_98", "a-tale-of-two-cities", "A Tale of Two Cities", "Charles Dickens", 1859),
    (1400, "Great-Expectations_1400", "great-expectations", "Great Expectations", "Charles Dickens", 1861),
    (35, "The-Time-Machine_35", "the-time-machine", "The Time Machine", "H. G. Wells", 1895),
    (174, "The-Picture-of-Dorian-Gray_174", "the-picture-of-dorian-gray", "The Picture of Dorian Gray", "Oscar Wilde", 1890),
]

OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "pxread-public/corpus")
OUT.mkdir(parents=True, exist_ok=True)

START = re.compile(r"\*\*\*\s*START OF (?:THE|THIS) PROJECT GUTENBERG EBOOK[^*]*\*\*\*", re.I)
END = re.compile(r"\*\*\*\s*END OF (?:THE|THIS) PROJECT GUTENBERG EBOOK[^*]*\*\*\*", re.I)

UA = {"User-Agent": "corpus-fetch/1.0"}


def fetch(gid: int, repo: str) -> str:
    for name in (f"{gid}-0.txt", f"{gid}.txt", f"{gid}-8.txt"):
        for branch in ("master", "main"):
            url = f"https://raw.githubusercontent.com/GITenberg/{repo}/{branch}/{name}"
            try:
                req = urllib.request.Request(url, headers=UA)
                return urllib.request.urlopen(req, timeout=60).read().decode("utf-8-sig")
            except Exception:
                continue
    raise SystemExit(f"all urls failed for {repo}")


manifest = []
for gid, repo, slug, title, author, year in BOOKS:
    print("fetch", gid, title, flush=True)
    raw = fetch(gid, repo)
    m = START.search(raw)
    if m:
        raw = raw[m.end():]
    e = END.search(raw)
    if e:
        raw = raw[: e.start()]
    text = raw.replace("\r\n", "\n").strip() + "\n"
    path = OUT / f"{slug}.txt"
    path.write_text(text, encoding="utf-8")
    manifest.append(
        {
            "source_id": f"gutenberg:{gid}",
            "file": path.name,
            "title": title,
            "author": author,
            "published_year": year,
        }
    )
    print("  ->", path.name, len(text), "chars")

(OUT / "manifest.json").write_text(
    json.dumps({"works": manifest}, ensure_ascii=False, indent=2) + "\n",
    encoding="utf-8",
)
print("done", len(manifest))
