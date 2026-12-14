#!/usr/bin/env python3
"""Non-blocking quantitative assistant for venue-matcher Stage-5 deliverables.

Design contract (ASSIST mode):
  - Inspects the Markdown submission-matching report (`venue-match-report.md`)
    and optional `pool.csv` against `config/constraints.json` across all bound
    ASSIST rules:
      VM-HC-1 (CCF-C conference exclusion check in shortlisted recommendations)
      VM-HC-2 (CAS zone 1-3 verified vs `分区未验证（SJR 口径）` disclosure ratio)
      VM-HC-3 (deep-dive top-15 count, community tier table rows, eliminated trace coverage)
      VM-HC-5 (deadline proximity distribution & `较紧`/`较远`/expired tag audit)
      VM-AH-1 (per-venue official CFP URL + retrieval date + verified/unverified status)
      VM-AH-3 (per-venue exemplar count vs 3-5 target + D1-D5 & impact-peak completeness)
  - Always exits 0 on valid inputs; never overrides community-specific tier judgement.

Usage:
  python3 scripts/assist_venue_report.py --report venue-match-report.md [--pool pool.csv] [--as-of YYYY-MM-DD]
  python3 scripts/assist_venue_report.py --report venue-match-report.md --json
  python3 scripts/assist_venue_report.py --self-test
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import tempfile
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable

SKILL_DIR = Path(__file__).resolve().parent.parent
CONFIG_PATH = SKILL_DIR / "config" / "constraints.json"

ALL_ASSIST_RULES = (
    "VM-HC-1", "VM-HC-2", "VM-HC-3", "VM-HC-5", "VM-AH-1", "VM-AH-3",
)


def parse_date(s: str | None) -> date | None:
    if not s:
        return None
    try:
        return datetime.strptime(s.strip()[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


class VenueReportContext:
    def __init__(self, report_path: Path, pool_path: Path | None, as_of: date):
        self.report_path = report_path
        self.text = report_path.read_text(encoding="utf-8", errors="ignore")
        self.pool_path = pool_path
        self.as_of = as_of
        self.config = json.loads(CONFIG_PATH.read_text(encoding="utf-8")) if CONFIG_PATH.is_file() else {}
        self.rec_blocks = self._extract_recommended_blocks()
        self.tier_table_rows = self._extract_table_rows(r"分社区档位表|Community\s+Tier")
        self.elim_table_rows = self._extract_table_rows(r"落选清单|淘汰清单|Eliminated")
        self.pool_rows = self._load_pool(pool_path)

    def _extract_recommended_blocks(self) -> list[dict[str, str]]:
        # Slice Section 1 (推荐排序 / Shortlist / Recommendations) before Section 2 (分社区档位表 / 落选清单)
        end_m = re.search(r"^##\s+(?:二、|三、|2\.|3\.|分社区档位表|落选清单|淘汰清单|Eliminated)", self.text, re.M | re.I)
        sec1 = self.text[:end_m.start()] if end_m else self.text
        heads = list(re.finditer(r"^#{3,4}\s+(?!首选\s*$|备选\s*$|Primary\s*$|Backup\s*$)([^\n]+)", sec1, re.M | re.I))
        blocks = []
        for i, m in enumerate(heads):
            nxt = heads[i + 1].start() if i + 1 < len(heads) else len(sec1)
            blocks.append({
                "heading": m.group(1).strip(),
                "body": sec1[m.end(): nxt].strip(),
            })
        if blocks:
            return blocks
        # Fallback for compact table-based shortlist (`## Shortlist`)
        for r in self._extract_table_rows(r"Shortlist|推荐"):
            if len(r) >= 2 and not re.match(r"^(?:Venue|期刊|会议)\b", r[0], re.I):
                blocks.append({"heading": f"{r[0]} ({r[1]})", "body": " | ".join(r[1:])})
        return blocks

    def _extract_table_rows(self, section_pat: str) -> list[list[str]]:
        m = re.search(rf"^##\s+[^\n]*(?:{section_pat})[^\n]*", self.text, re.M | re.I)
        if not m:
            return []
        nxt = re.search(r"^##\s+", self.text[m.end():], re.M)
        chunk = self.text[m.end(): m.end() + nxt.start()] if nxt else self.text[m.end():]
        rows = []
        for ln in chunk.splitlines():
            s = ln.strip()
            if not s.startswith("|"):
                continue
            cells = [c.strip() for c in s.strip("|").split("|")]
            if not cells or all(re.fullmatch(r"[-:\s]*", c) for c in cells):
                continue
            if re.search(r"^(?:venue|共同体|贡献点)\b", cells[0], re.I):
                continue
            rows.append(cells)
        return rows

    @staticmethod
    def _load_pool(p: Path | None) -> list[dict[str, str]]:
        if not p or not p.is_file():
            return []
        with p.open(encoding="utf-8", errors="ignore") as f:
            return list(csv.DictReader(f))


HANDLERS: dict[str, Callable[[VenueReportContext], dict[str, Any]]] = {}


def register(rid: str):
    def deco(fn: Callable[[VenueReportContext], dict[str, Any]]):
        HANDLERS[rid] = fn
        return fn
    return deco


@register("VM-HC-1")
def _vm_hc_1(ctx: VenueReportContext) -> dict[str, Any]:
    suspects = []
    for b in ctx.rec_blocks:
        full = b["heading"] + " " + b["body"][:240]
        if re.search(r"CCF[-\s]*C\b", full, re.I) and re.search(r"会议|conference|\bconf\b", full, re.I):
            if not re.search(r"期刊|journal", b["heading"], re.I):
                suspects.append(b["heading"])
    return {
        "shortlisted_venues": len(ctx.rec_blocks),
        "ccf_c_conference_suspects_in_shortlist": suspects,
        "summary": f"shortlisted={len(ctx.rec_blocks)}, CCF-C conference suspects={suspects}",
    }


@register("VM-HC-2")
def _vm_hc_2(ctx: VenueReportContext) -> dict[str, Any]:
    journals = [b for b in ctx.rec_blocks if re.search(r"期刊|journal|Transactions|TOCHI|IJHCS|IJHCI|SQJ|JISA|TRC", b["heading"] + " " + b["body"][:160], re.I)]
    cas_verified = 0
    sjr_unverified_labelled = 0
    unlabelled = []
    for b in journals:
        full = b["heading"] + "\n" + b["body"]
        if re.search(r"分区未验证|SJR\s*口径|unverified\s+CAS", full, re.I):
            sjr_unverified_labelled += 1
        elif re.search(r"中科院\s*[1-4一二三四]\s*区|CAS\s*(?:Zone|Q)?\s*[1-3]", full, re.I):
            cas_verified += 1
        elif not re.search(r"CCF[-\s]*[ABC]\b", b["heading"], re.I):
            unlabelled.append(b["heading"])
    return {
        "journal_recommendations": len(journals),
        "cas_zone_verified": cas_verified,
        "sjr_unverified_explicitly_labelled": sjr_unverified_labelled,
        "non_ccf_journals_missing_cas_label": unlabelled,
        "summary": (
            f"journals={len(journals)} (CAS_verified={cas_verified}, "
            f"SJR_unverified_labelled={sjr_unverified_labelled}, missing_label={unlabelled})"
        ),
    }


@register("VM-HC-3")
def _vm_hc_3(ctx: VenueReportContext) -> dict[str, Any]:
    target_n = int((ctx.config.get("screening") or {}).get("deep_dive_top_n", 15))
    coarse_elim = sum(1 for r in ctx.elim_table_rows if len(r) >= 2 and re.search(r"粗筛|闸口零|coarse|rank", r[1], re.I))
    gate_elim = len(ctx.elim_table_rows) - coarse_elim
    accounted = len(ctx.rec_blocks) + len(ctx.elim_table_rows)
    return {
        "configured_deep_dive_top_n": target_n,
        "shortlisted_blocks": len(ctx.rec_blocks),
        "community_tier_table_rows": len(ctx.tier_table_rows),
        "eliminated_table_rows": len(ctx.elim_table_rows),
        "coarse_downgraded_logged": coarse_elim,
        "gate1_or_gate2_eliminated_logged": gate_elim,
        "total_venues_accounted": accounted,
        "pool_csv_rows": len(ctx.pool_rows),
        "summary": (
            f"shortlisted={len(ctx.rec_blocks)}, tier_table={len(ctx.tier_table_rows)}, "
            f"eliminated={len(ctx.elim_table_rows)} (coarse={coarse_elim}, gate1/2={gate_elim}); "
            f"target deep_dive_top_n={target_n}"
        ),
    }


@register("VM-HC-5")
def _vm_hc_5(ctx: VenueReportContext) -> dict[str, Any]:
    checked = []
    mismatches = []
    for b in ctx.rec_blocks:
        full = b["body"]
        dm = re.search(r"(?:截稿|Deadline)[^\n]*?(20\d{2}-\d{2}-\d{2})", full, re.I)
        if not dm:
            continue
        dt = parse_date(dm.group(1))
        if not dt:
            continue
        days = (dt - ctx.as_of).days
        line = dm.group(0)
        if days < 0:
            mismatches.append(f"{b['heading']}: past deadline {dt} ({days}d)")
        elif days <= 14 and "较紧" not in line and "tight" not in line.lower():
            mismatches.append(f"{b['heading']}: {days}d (<=14d) missing '较紧'")
        elif days > 62 and "较远" not in line and "far" not in line.lower():
            mismatches.append(f"{b['heading']}: {days}d (>2m) missing '较远'")
        checked.append({"venue": b["heading"], "deadline": str(dt), "days_from_as_of": days})
    rolling = sum(1 for b in ctx.rec_blocks if re.search(r"rolling|常年|随时", b["body"], re.I))
    return {
        "dated_deadlines_checked": len(checked),
        "rolling_venues": rolling,
        "tag_or_expiry_flags": mismatches,
        "summary": f"dated deadlines={len(checked)}, rolling={rolling}, annotation/expiry flags={mismatches}",
    }


@register("VM-AH-1")
def _vm_ah_1(ctx: VenueReportContext) -> dict[str, Any]:
    with_url = 0
    with_fetch_date = 0
    with_status = 0
    for b in ctx.rec_blocks:
        body = b["body"]
        if re.search(r"https?://\S+", body):
            with_url += 1
        if re.search(r"(?:抓取|retrieved|fetched|查询)\s*[:：]?\s*20\d{2}-\d{2}-\d{2}", body, re.I):
            with_fetch_date += 1
        if re.search(r"已验证|待验证|基于上一届|verified|unverified", b["heading"] + "\n" + body, re.I):
            with_status += 1
    n = len(ctx.rec_blocks)
    return {
        "shortlisted_venues": n,
        "with_official_url": with_url,
        "with_retrieval_date": with_fetch_date,
        "with_verification_status": with_status,
        "summary": f"shortlisted={n}: URL={with_url}/{n}, fetch_date={with_fetch_date}/{n}, status_tag={with_status}/{n}",
    }


@register("VM-AH-3")
def _vm_ah_3(ctx: VenueReportContext) -> dict[str, Any]:
    per_venue = []
    for b in ctx.rec_blocks:
        body = b["body"]
        urls = re.findall(r"https?://\S+", body)
        # Subtract 1 CFP URL estimate when counting exemplar links, or count numbered exemplar lines
        ex_lines = len(re.findall(r"^\s*\d+\.\s+.+", body, re.M))
        no_ex_disclosed = bool(re.search(r"未找到[^\n]*范文|no\s+close\s+exemplar", body, re.I))
        has_peak = bool(re.search(r"影响峰值|撑档贡献|impact\s+peak", body, re.I))
        d_dims = len(set(re.findall(r"\bD[1-5]\b", body)))
        per_venue.append({
            "venue": b["heading"][:35],
            "exemplar_items": ex_lines,
            "urls_total": len(urls),
            "no_exemplar_disclosed": no_ex_disclosed,
            "impact_peak_present": has_peak,
            "d1_d5_count": d_dims,
        })
    full_d5 = sum(1 for v in per_venue if v["d1_d5_count"] == 5 and v["impact_peak_present"])
    return {
        "per_venue_audit": per_venue,
        "venues_with_impact_peak_and_all_D1_D5": full_d5,
        "summary": (
            f"venues with impact-peak + D1..D5={full_d5}/{len(per_venue)}; "
            + ", ".join(f"{v['venue']}(ex={v['exemplar_items']},D={v['d1_d5_count']})" for v in per_venue[:4])
        ),
    }


def format_markdown(payload: dict[str, Any]) -> str:
    lines = [
        f"# venue-matcher quantitative assistant report (as of `{payload['as_of']}`)",
        "",
        f"- **Mode**: {payload['mode']}",
        f"- **Report**: `{payload['report']}` ({payload['shortlisted_venues']} shortlisted venues)",
        "",
        "## Per-rule quantitative diagnostics",
        "",
        "| Rule | Diagnostic summary (advisory, matcher/user decides) |",
        "|---|---|",
    ]
    for rid, res in payload["diagnostics"].items():
        lines.append(f"| `{rid}` | {str(res.get('summary', '')).replace('|', '\\|')} |")
    lines.append("")
    return "\n".join(lines)


def self_test() -> int:
    missing = [r for r in ALL_ASSIST_RULES if r not in HANDLERS]
    assert not missing, missing

    with tempfile.TemporaryDirectory() as td:
        rep = Path(td) / "report.md"
        rep.write_text(
            "# 投稿匹配报告：测试\n## 一、推荐排序\n### 首选\n"
            "#### CHI 2027（CCF-A，会议）\n"
            "- **截稿**：2026-12-22（正常）· CFP 来源：https://chi2027.acm.org（抓取 2026-12-15）\n"
            "- **范文**：\n  1. Paper A — https://doi.org/10.1145/1\n  2. Paper B — https://doi.org/10.1145/2\n  3. Paper C — https://doi.org/10.1145/3\n"
            "- **三重比对结论**：影响峰值：撑档贡献 n=182。五维定位：D1 · D2 · D3 · D4 · D5\n"
            "- **状态**：已验证（官网确认）\n"
            "#### SomeJournal（分区未验证（SJR 口径），期刊）\n"
            "- **截稿**：rolling · CFP 来源：https://example.org（抓取 2026-12-15）\n"
            "- **状态**：待验证\n"
            "#### BadConf（CCF-C，会议）\n"
            "- **截稿**：2027-05-01（较远）\n"
            "## 二、分社区档位表\n| 共同体 | 档位 | 范文 | 原因 |\n|---|---|---|---|\n| CHI | 达到 -> A | 3 | ok |\n"
            "## 三、落选清单\n| venue | 淘汰闸口 | 原因 |\n|---|---|---|\n| IJHCS | 闸口零：粗筛降权 | 排后 |\n",
            encoding="utf-8",
        )
        ctx = VenueReportContext(rep, None, date(2026, 12, 15))
        diag = {r: HANDLERS[r](ctx) for r in ALL_ASSIST_RULES}
        assert len(diag["VM-HC-1"]["ccf_c_conference_suspects_in_shortlist"]) == 1
        assert diag["VM-HC-2"]["sjr_unverified_explicitly_labelled"] == 1
        assert diag["VM-HC-3"]["coarse_downgraded_logged"] == 1
        # 2026-12-22 is 7 days from 2026-12-15 -> missing '较紧' flagged!
        assert any("missing '较紧'" in x for x in diag["VM-HC-5"]["tag_or_expiry_flags"]), diag["VM-HC-5"]
        assert diag["VM-AH-3"]["venues_with_impact_peak_and_all_D1_D5"] == 1

    print("self-test ok: 6 venue-matcher ASSIST handlers verified (CCF-C conf, CAS/SJR ratio, deadline tag, D1-D5 & URLs)")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Non-blocking quantitative assistant for venue-matcher reports")
    ap.add_argument("--report", help="path to venue-match-report.md")
    ap.add_argument("--pool", help="optional path to pool.csv")
    ap.add_argument("--as-of", help="reference date YYYY-MM-DD (default: today)")
    ap.add_argument("--rule", action="append", help="specific VM-* rule ID(s)")
    ap.add_argument("--out", help="write Markdown report to path")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args(argv)

    if args.self_test:
        return self_test()
    if not args.report:
        ap.print_help()
        return 2

    rep_p = Path(args.report).resolve()
    if not rep_p.is_file():
        print(f"error: report file not found: {rep_p}", file=sys.stderr)
        return 2

    pool_p = Path(args.pool).resolve() if args.pool else None
    as_of = parse_date(args.as_of) or date.today()
    ctx = VenueReportContext(rep_p, pool_p, as_of)

    wanted = list(ALL_ASSIST_RULES)
    if args.rule:
        wanted = [r.strip().upper() for item in args.rule for r in item.split(",") if r.strip()]

    diagnostics = {rid: (HANDLERS[rid](ctx) if rid in HANDLERS else {"error": f"unknown ASSIST rule {rid}"}) for rid in wanted}
    payload = {
        "skill": "venue-matcher",
        "mode": "ASSIST (non-blocking quantitative diagnostics; exit 0)",
        "as_of": str(as_of),
        "report": str(rep_p),
        "shortlisted_venues": len(ctx.rec_blocks),
        "diagnostics": diagnostics,
    }
    md = format_markdown(payload)
    if args.out:
        op = Path(args.out)
        op.parent.mkdir(parents=True, exist_ok=True)
        op.write_text(md, encoding="utf-8")
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(md, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
