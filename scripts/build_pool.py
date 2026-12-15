#!/usr/bin/env python3
"""venue-matcher Stage 1: build the submission-target candidate pool.

Hard constraints are read from ../config/constraints.json (the machine-readable
source of truth shared with SKILL.md):
1. CCF catalog (via the ccf-paper-search skill CLI):
   - journals: rank A/B/C
   - conferences: rank A/B only (rank C conferences are hard-excluded)
2. SJR (scimagojr.com) supplementary journal pool:
   - quartile Q1/Q2/Q3, categories containing "Computer Science"
   - SJR is only a proxy for CAS (中科院分区) 1-3 zones; per-venue CAS
     verification happens later via web lookup (see SKILL.md anti-hallucination rules)

Output CSV columns:
  acronym,name,type,rank_or_quartile,field_or_categories,source,source_url
"""

import argparse
import csv
import io
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request

def _find_ccf_cli() -> str:
    """Locate ccf-paper-search, which may be a standalone skill or a sibling in the plugin."""
    here = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    candidates = [
        os.path.join(here, "ccf-paper-search", "scripts", "ccf_paper_search.py"),
        os.path.expanduser("~/.workbuddy/skills/ccf-paper-search/scripts/ccf_paper_search.py"),
    ]
    for path in candidates:
        if os.path.isfile(path):
            return path
    return candidates[0]


CCF_CLI = _find_ccf_cli()
SJR_URL = "https://www.scimagojr.com/journalrank.php?out=xls"
SJR_CACHE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sjr_cache.csv")
CONFIG_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "config",
    "constraints.json",
)


def load_config() -> dict:
    """Load the machine-readable hard constraints shared with SKILL.md."""
    with open(CONFIG_PATH, encoding="utf-8") as f:
        return json.load(f)


def run_ccf(rank: str, vtype: str, ccf_catalog: str | None = None) -> list[dict]:
    """Call the ccf-paper-search CLI and parse its CSV output."""
    cat = ccf_catalog or os.environ.get("CCF_CATALOG_CSV") or None
    cmd = [sys.executable, CCF_CLI]
    if cat:
        cmd.extend(["--catalog", cat])
    cmd.extend(["venues", "--rank", rank, "--type", vtype])
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    except subprocess.TimeoutExpired:
        print(f"  [warn] CCF CLI timed out for rank={rank} type={vtype}", file=sys.stderr)
        return []
    if proc.returncode != 0:
        print(
            f"  [warn] CCF CLI failed for rank={rank} type={vtype}: "
            f"{proc.stderr.strip()[:200]}",
            file=sys.stderr,
        )
        return []
    rows = list(csv.DictReader(io.StringIO(proc.stdout)))
    return [r for r in rows if r.get("acronym") or r.get("name")]


STOPWORDS = {
    "of", "the", "for", "and", "on", "in", "a", "an", "to", "with", "at", "by",
}


def normalize_name(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def title_acronym(title: str) -> str:
    """Derive an acronym-like key from a full title by taking the first letter
    of each non-stopword word (e.g. 'Journal of Systems and Software' -> 'jss').
    Used only as a dedup hint between CCF acronym keys and SJR full titles."""
    words = re.findall(r"[A-Za-z]+", title or "")
    letters = [
        w[0].lower()
        for w in words
        if w.lower() not in STOPWORDS and not re.match(r"^[^A-Za-z]", w)
    ]
    return "".join(letters)


def load_sjr(path: str | None, cfg: dict) -> list[dict]:
    """Load SJR CSV (downloaded if no local file given), filter Q1-Q3 CS journals."""
    fallback = cfg["sci"]["fallback"]
    quartiles = fallback["quartiles"]
    categories = fallback["categories_include"]
    src = path
    if not src:
        if os.path.exists(SJR_CACHE):
            print(f"  [info] using cached SJR file: {SJR_CACHE}", file=sys.stderr)
            src = SJR_CACHE
        else:
            print(f"  [info] downloading SJR list from {SJR_URL} ...", file=sys.stderr)
            try:
                req = urllib.request.Request(
                    SJR_URL,
                    headers={
                        "User-Agent": (
                            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
                        )
                    },
                )
                with urllib.request.urlopen(req, timeout=300) as resp:
                    data = resp.read()
                with open(SJR_CACHE, "wb") as f:
                    f.write(data)
            except urllib.error.HTTPError as e:
                raise SystemExit(
                    f"[error] SJR download blocked by the site (HTTP {e.code}, "
                    "Cloudflare bot protection). Download manually instead:\n"
                    "  1. Open https://www.scimagojr.com/journalrank.php in a browser\n"
                    "  2. Click 'Export data' / CSV export, save the file\n"
                    "  3. Re-run with: --sjr-csv <downloaded-file>\n"
                    f"  (cache path for reuse: {SJR_CACHE})"
                ) from e
            src = SJR_CACHE
    elif not os.path.isfile(src):
        raise SystemExit(f"[error] SJR CSV file not found: {src}")

    with open(src, encoding="utf-8-sig", errors="replace") as f:
        sample = f.read(4096)
        f.seek(0)
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=";\t,")
        except csv.Error:
            dialect = csv.excel
            dialect.delimiter = ";"
        reader = csv.DictReader(f, dialect=dialect)
        rows = list(reader)

    if not rows:
        return []

    def col(needle: str) -> str | None:
        for k in rows[0].keys():
            if k and needle.lower() in k.lower():
                return k
        return None

    c_title = col("title")
    c_cat = col("categor")
    c_quart = col("quartile")
    c_type = col("type")
    c_id = col("sourceid")
    if not (c_title and c_cat and c_quart):
        raise SystemExit(
            f"[error] cannot find Title/Categories/Quartile columns in SJR CSV. "
            f"Columns seen: {list(rows[0].keys())[:15]}"
        )

    out = []
    for r in rows:
        cats = (r.get(c_cat) or "").lower()
        quart = (r.get(c_quart) or "").strip().upper()
        rtype = (r.get(c_type) or "").lower() if c_type else ""
        if not any(cat.lower() in cats for cat in categories):
            continue
        if quart not in quartiles:
            continue
        if rtype and "journal" not in rtype:
            continue
        title = (r.get(c_title) or "").strip()
        if not title:
            continue
        sid = (r.get(c_id) or "").strip() if c_id else ""
        out.append(
            {
                "acronym": "",
                "name": title,
                "type": "journal",
                "rank_or_quartile": quart,
                "field_or_categories": (r.get(c_cat) or "").strip(),
                "source": "sjr",
                "source_url": f"https://www.scimagojr.com/journalrank.php?order=sjrd&page=1&sourceid={sid}" if sid else SJR_URL,
                "_key": normalize_name(title),
            }
        )
    return out


def add_ccf_keys(seen: set, r: dict) -> None:
    """Register all dedup keys for a CCF row (acronym, full name, derived acronym)."""
    for k in (r.get("acronym"), r.get("name")):
        nk = normalize_name(k)
        if nk:
            seen.add(nk)
    if r.get("name"):
        ak = title_acronym(r["name"])
        if ak:
            seen.add(ak)


def ccf_primary_key(r: dict) -> str:
    return normalize_name(r.get("acronym") or "") or normalize_name(r.get("name") or "")


def build_pool(
    sjr_csv: str | None,
    use_sjr: bool,
    cfg: dict,
    ccf_catalog: str | None = None,
) -> list[dict]:
    if use_sjr and sjr_csv and not os.path.isfile(sjr_csv):
        raise SystemExit(f"[error] SJR CSV file not found: {sjr_csv}")
    if ccf_catalog and not os.path.isfile(ccf_catalog):
        raise SystemExit(f"[error] CCF catalog CSV file not found: {ccf_catalog}")

    pool: list[dict] = []
    seen: set[str] = set()
    ranks_journal = cfg["ccf"]["include_ranks_journal"]
    ranks_conference = cfg["ccf"]["include_ranks_conference"]

    print("[Stage 1] CCF catalog filtering ...", file=sys.stderr)
    for rank in ranks_journal:
        rows = run_ccf(rank, "journal", ccf_catalog=ccf_catalog)
        print(f"  journals rank {rank}: {len(rows)}", file=sys.stderr)
        for r in rows:
            key = ccf_primary_key(r)
            if not key or key in seen:
                continue
            add_ccf_keys(seen, r)
            pool.append(
                {
                    "acronym": r.get("acronym", ""),
                    "name": r.get("name", ""),
                    "type": "journal",
                    "rank_or_quartile": f"CCF-{rank}",
                    "field_or_categories": r.get("field", ""),
                    "source": "ccf",
                    "source_url": r.get("source_url", ""),
                }
            )
    for rank in ranks_conference:
        rows = run_ccf(rank, "conference", ccf_catalog=ccf_catalog)
        print(f"  conferences rank {rank}: {len(rows)}", file=sys.stderr)
        for r in rows:
            key = ccf_primary_key(r)
            if not key or key in seen:
                continue
            add_ccf_keys(seen, r)
            pool.append(
                {
                    "acronym": r.get("acronym", ""),
                    "name": r.get("name", ""),
                    "type": "conference",
                    "rank_or_quartile": f"CCF-{rank}",
                    "field_or_categories": r.get("field", ""),
                    "source": "ccf",
                    "source_url": r.get("source_url", ""),
                }
            )

    if use_sjr:
        print("[Stage 1] SJR supplementary pool (CS, Q1-Q3) ...", file=sys.stderr)
        sjr_rows = load_sjr(sjr_csv, cfg)
        added = 0
        # SJR rows dedupe among themselves by normalized FULL TITLE only;
        # derived acronyms are used solely to detect CCF-covered journals.
        # (Sharing `seen` would merge distinct SJR titles whose acronym
        #  initials collide, e.g. "Journal of X 1" / "Journal of X 2".)
        sjr_titles: set[str] = set()
        for r in sjr_rows:
            tkey = r["_key"]
            akey = title_acronym(r["name"])
            if tkey in sjr_titles:
                continue
            if (tkey and tkey in seen) or (akey and akey in seen):
                continue  # CCF journal already covers it; CCF rank takes precedence
            sjr_titles.add(tkey)
            pool.append({k: v for k, v in r.items() if k != "_key"})
            added += 1
        print(f"  SJR total (filtered): {len(sjr_rows)}, new (non-CCF): {added}", file=sys.stderr)
    else:
        print("[Stage 1] SJR skipped (--no-sjr)", file=sys.stderr)

    return pool


def self_test() -> int:
    import tempfile
    from unittest.mock import patch

    cfg = load_config()
    assert cfg["ccf"]["include_ranks_conference"] == ["A", "B"], "VM-HC-2: CCF-C conferences must be excluded"
    assert set(cfg["ccf"]["include_ranks_journal"]) == {"A", "B", "C"}, cfg["ccf"]
    assert set(cfg["sci"]["fallback"]["quartiles"]) == {"Q1", "Q2", "Q3"}, cfg["sci"]
    assert title_acronym("Journal of Systems and Software") == "jss"

    with tempfile.TemporaryDirectory(prefix="vm_pool_test_") as td:
        sjr_file = os.path.join(td, "sjr.csv")
        sjr_file.encode("utf-8")
        with open(sjr_file, "w", encoding="utf-8") as f:
            f.write(
                "Sourceid;Title;Type;SJR Best Quartile;Categories\n"
                "101;Journal of Systems and Software;journal;Q1;Computer Science (miscellaneous)\n"
                "102;Journal of Applied Benchmarking;journal;Q2;Computer Science Applications\n"
                '103;Journal of Algorithmic Theory;journal;Q3;"Software; Computer Science"\n'
                "104;Low Tier CS Notes;journal;Q4;Computer Science\n"
                "105;Clinical Medicine Quarterly;journal;Q1;Medicine (miscellaneous)\n"
                "106;Proc of Workshop X;conference and proceedings;Q1;Computer Science\n"
            )
        sjr_rows = load_sjr(sjr_file, cfg)
        names = [r["name"] for r in sjr_rows]
        assert "Journal of Systems and Software" in names
        assert "Journal of Applied Benchmarking" in names
        assert "Journal of Algorithmic Theory" in names
        assert "Low Tier CS Notes" not in names  # Q4 excluded
        assert "Clinical Medicine Quarterly" not in names  # non-CS excluded
        assert "Proc of Workshop X" not in names  # non-journal excluded

        fake_ccf = {
            ("A", "journal"): [{"acronym": "JSS", "name": "Journal of Systems and Software", "field": "SE", "source_url": "https://ccf"}],
            ("B", "journal"): [],
            ("C", "journal"): [{"acronym": "JCST", "name": "Journal of Computer Science and Technology", "field": "Sys", "source_url": "https://ccf"}],
            ("A", "conference"): [{"acronym": "CHI", "name": "ACM CHI", "field": "HCI", "source_url": "https://ccf"}],
            ("B", "conference"): [],
        }
        with patch.object(sys.modules[__name__], "run_ccf", side_effect=lambda rk, tp, ccf_catalog=None: fake_ccf.get((rk, tp), [])):
            pool = build_pool(sjr_file, use_sjr=True, cfg=cfg)
        # JSS from SJR must dedupe against CCF JSS; the other two CS Q2/Q3 SJR journals remain; zero CCF-C conferences exist
        assert any(r["acronym"] == "JSS" and r["source"] == "ccf" for r in pool)
        assert not any(r["name"] == "Journal of Systems and Software" and r["source"] == "sjr" for r in pool)
        assert sum(1 for r in pool if r["source"] == "sjr") == 2, pool
        assert not any(r["type"] == "conference" and r["rank_or_quartile"] == "CCF-C" for r in pool)

        # Upfront missing --sjr-csv validation must exit immediately before calling run_ccf
        try:
            build_pool(os.path.join(td, "missing_sjr.csv"), use_sjr=True, cfg=cfg)
            raise AssertionError("missing --sjr-csv must raise SystemExit upfront")
        except SystemExit as exc:
            assert "not found" in str(exc), exc

        # Real offline --ccf-catalog forwarding to ccf-paper-search when installed
        if os.path.isfile(CCF_CLI):
            ccf_csv = os.path.join(td, "ccf_catalog.csv")
            with open(ccf_csv, "w", encoding="utf-8") as f:
                f.write(
                    "acronym,name,rank,type,field,dblp_url,source_url\n"
                    "CHI,ACM Conference on Human Factors in Computing Systems,A,conference,人机交互与普适计算,https://dblp.org/db/conf/chi/index.html,https://ccf.atom.im\n"
                    "BADC,Rank C Conference Excluded,C,conference,人机交互与普适计算,https://dblp.org/db/conf/badc/index.html,https://ccf.atom.im\n"
                    "JSS,Journal of Systems and Software,B,journal,软件工程/系统软件/程序设计语言,https://dblp.org/db/journals/jss/index.html,https://ccf.atom.im\n"
                )
            real_pool = build_pool(sjr_file, use_sjr=True, cfg=cfg, ccf_catalog=ccf_csv)
            assert any(r["acronym"] == "CHI" and r["rank_or_quartile"] == "CCF-A" for r in real_pool), real_pool
            assert not any(r["acronym"] == "BADC" for r in real_pool), real_pool

    print("self-test ok: VM-HC-1/VM-HC-2 config constraints, SJR Q1-Q3 CS filtering, CCF-C conference exclusion, CCF-over-SJR dedup, and --ccf-catalog forwarding verified")
    return 0


def main() -> None:
    ap = argparse.ArgumentParser(description="Build venue candidate pool")
    ap.add_argument("--output", "-o", default=None, help="output CSV path")
    ap.add_argument("--sjr-csv", help="local SJR CSV file (skips download)")
    ap.add_argument("--ccf-catalog", default=None, help="local CCF catalog CSV forwarded to ccf-paper-search (or set CCF_CATALOG_CSV)")
    ap.add_argument("--no-sjr", action="store_true", help="skip SJR supplementary pool")
    ap.add_argument("--self-test", action="store_true", help="run offline pool-gate self-tests")
    args = ap.parse_args()

    if args.self_test:
        raise SystemExit(self_test())
    if not args.output:
        ap.error("the following arguments are required: --output/-o (or pass --self-test)")
    if not args.no_sjr and args.sjr_csv and not os.path.isfile(args.sjr_csv):
        raise SystemExit(f"[error] SJR CSV file not found: {args.sjr_csv}")
    if args.ccf_catalog and not os.path.isfile(args.ccf_catalog):
        raise SystemExit(f"[error] CCF catalog CSV file not found: {args.ccf_catalog}")

    cfg = load_config()
    pool = build_pool(args.sjr_csv, use_sjr=not args.no_sjr, cfg=cfg, ccf_catalog=args.ccf_catalog)
    if not pool:
        raise SystemExit("[error] empty pool; check network / CCF CLI availability")

    fields = [
        "acronym", "name", "type", "rank_or_quartile",
        "field_or_categories", "source", "source_url",
    ]
    with open(args.output, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(pool)

    n_conf = sum(1 for r in pool if r["type"] == "conference")
    n_ccf = sum(1 for r in pool if r["source"] == "ccf")
    n_sjr = sum(1 for r in pool if r["source"] == "sjr")
    print(
        f"[done] {len(pool)} venues -> {args.output} "
        f"(ccf: {n_ccf} [{n_conf} conferences, {n_ccf - n_conf} journals], sjr: {n_sjr})",
        file=sys.stderr,
    )


if __name__ == "__main__":
    main()
