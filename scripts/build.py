#!/usr/bin/env python3
"""Build README.md + data exports from data/deals.yml.

Part of infosec-holiday-deals-2026 by v3nomtech (https://github.com/v3nomtech).
Christmas & New Year deals only: Black Friday / Cyber Monday offers are rejected.

Usage:
    python scripts/build.py            # regenerate README.md, data/deals.json, data/deals.csv
    python scripts/build.py --check    # validate only; exit 1 on errors (used in CI for PRs)
    python scripts/build.py --today 2026-11-28   # pretend it's another day (for testing)
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import re
import sys
from pathlib import Path
from urllib.parse import urlparse

import yaml

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data" / "deals.yml"
README = ROOT / "README.md"
START, END = "<!-- DEALS:START -->", "<!-- DEALS:END -->"

CATEGORIES = {
    "certification": "🎓 Certifications & Exam Vouchers",
    "training": "📚 Training & Courses",
    "labs": "🧪 Labs & Platforms",
    "tools": "🔐 Password Managers, VPNs & Security Software",
    "hardware": "🔑 Security Hardware",
    "books": "📖 Books & Ebooks",
    "free": "🎁 Free Holiday Events & CTFs",
}
REQUIRED = ("vendor", "category", "offer", "discount", "url", "source", "last_checked")
AFFILIATE_HINTS = ("ref=", "aff=", "affiliate", "utm_", "via=", "fpr=", "tag=")
# This list is Christmas / New Year only — Black Friday deals belong in infosec-cert-black-friday-2026.
BF_PATTERN = re.compile(r"black[\s_-]*friday|cyber[\s_-]*(monday|week|weekend)|bfcm|blkfri", re.I)
BF_FIELDS = ("offer", "discount", "code", "url")
CHRISTMAS, NEW_YEAR = (12, 25), (1, 1)


# ───────────────────────────── helpers ─────────────────────────────
def as_date(value) -> dt.date | None:
    if value in (None, ""):
        return None
    if isinstance(value, dt.date):
        return value
    return dt.date.fromisoformat(str(value))


def status(deal: dict, today: dt.date) -> tuple[str, str]:
    """Return (sort_key, label)."""
    if deal.get("expected"):
        return "4", "👀 Not announced"
    starts, ends = as_date(deal.get("starts")), as_date(deal.get("ends"))
    if ends and ends < today:
        return "5", "❌ Expired"
    if starts and starts > today:
        return "2", f"⏳ Starts {starts:%b %d}"
    if ends and (ends - today).days <= 2:
        return "0", "🔥 Ending soon"
    return "1", "✅ Live"


def fmt_date(value) -> str:
    d = as_date(value)
    return f"{d:%b %d, %Y}" if d else "—"


def cell(text) -> str:
    return str(text or "").replace("|", "\\|").replace("\n", " ").strip()


def logo_html(deal: dict, width: int = 140) -> str:
    """Linked vendor logo for the Featured table; swaps to logo_dark in GitHub dark mode."""
    if not deal.get("logo"):
        return ""
    alt = cell(deal["vendor"]).replace('"', "&quot;")
    img = f'<img src="{deal["logo"]}" alt="{alt}" width="{width}">'
    if deal.get("logo_dark"):
        img = f'<picture><source media="(prefers-color-scheme: dark)" srcset="{deal["logo_dark"]}">{img}</picture>'
    return f'<a href="{deal["url"]}">{img}</a><br>'


def countdown(today: dt.date) -> str:
    """'🎄 24 days to Christmas · 🎆 31 days to New Year' — rolls over to next season automatically."""
    def next_day(month: int, day: int) -> dt.date:
        d = dt.date(today.year, month, day)
        return d if d >= today else dt.date(today.year + 1, month, day)

    parts = []
    for emoji, name, (m, d) in (("🎄", "Christmas", CHRISTMAS), ("🎆", "New Year", NEW_YEAR)):
        days = (next_day(m, d) - today).days
        parts.append(f"{emoji} **{name} is today!**" if days == 0 else f"{emoji} {days} days to {name}")
    return "> " + " · ".join(parts)


# ───────────────────────────── validation ─────────────────────────────
def validate(deals: list[dict]) -> list[str]:
    errors, seen = [], set()
    for i, d in enumerate(deals):
        tag = f"deal #{i + 1} ({d.get('vendor', '?')})"
        for key in REQUIRED:
            if not d.get(key):
                errors.append(f"{tag}: missing required field '{key}'")
        if d.get("category") not in CATEGORIES:
            errors.append(f"{tag}: category must be one of {list(CATEGORIES)}")
        if d.get("source") not in ("vendor", "third-party"):
            errors.append(f"{tag}: source must be 'vendor' or 'third-party'")
        for key in ("starts", "ends", "last_checked"):
            try:
                as_date(d.get(key))
            except ValueError:
                errors.append(f"{tag}: '{key}' must be YYYY-MM-DD")
        try:
            s, e = as_date(d.get("starts")), as_date(d.get("ends"))
            if s and e and e < s:
                errors.append(f"{tag}: ends before it starts")
        except ValueError:
            pass
        url = str(d.get("url", ""))
        if urlparse(url).scheme != "https":
            errors.append(f"{tag}: url must be https")
        if any(h in url.lower() for h in AFFILIATE_HINTS):
            errors.append(f"{tag}: url looks like an affiliate/tracking link — use the plain vendor URL")
        for key in BF_FIELDS:
            if BF_PATTERN.search(str(d.get(key) or "")):
                errors.append(f"{tag}: '{key}' looks like a Black Friday / Cyber Monday deal — "
                              "this list is Christmas & New Year only")
        if "featured" in d and not isinstance(d["featured"], bool):
            errors.append(f"{tag}: 'featured' must be true or false")
        if "pinned" in d and not isinstance(d["pinned"], bool):
            errors.append(f"{tag}: 'pinned' must be true or false")
        if d.get("pinned") and not d.get("featured"):
            errors.append(f"{tag}: 'pinned' needs 'featured: true'")
        if d.get("featured") and d.get("expected"):
            errors.append(f"{tag}: watchlist (expected) deals can't be featured")
        for key in ("logo", "logo_dark"):
            if d.get(key) and not (ROOT / str(d[key])).is_file():
                errors.append(f"{tag}: '{key}' file not found: {d[key]}")
        if d.get("logo_dark") and not d.get("logo"):
            errors.append(f"{tag}: 'logo_dark' needs 'logo' too")
        key = (d.get("vendor"), d.get("offer"))
        if key in seen:
            errors.append(f"{tag}: duplicate vendor+offer")
        seen.add(key)
    return errors


# ───────────────────────────── rendering ─────────────────────────────
def render(deals: list[dict], today: dt.date) -> str:
    out: list[str] = []
    rows = [(status(d, today), d) for d in deals]
    live = [r for r in rows if r[0][0] in ("0", "1")]
    soon = [r for r in rows if r[0][0] == "2"]
    watch = [r for r in rows if r[0][0] == "4"]
    expired = [r for r in rows if r[0][0] == "5"]

    out.append(
        f"**{len(live)} live** · **{len(soon)} upcoming** · **{len(watch)} not announced yet** · "
        f"{len(expired)} expired — _statuses auto-refreshed {today:%b %d, %Y}_\n"
    )
    out.append(countdown(today) + "\n")

    featured = sorted(
        (r for r in rows if r[1].get("featured") and (r[1].get("pinned") or r[0][0] in ("0", "1", "2"))),
        key=lambda r: (not r[1].get("pinned"), r[0][0], r[1]["vendor"].lower()),
    )
    if featured:
        out.append("## ⭐ Featured deals\n")
        out.append("> Hand-picked by the maintainer: the best value right now.\n")
        out.append("| Vendor | Deal |")
        out.append("|---|---|")
        for (key, label), d in featured:
            certs = f"<br><sub>{', '.join(d['certs'])}</sub>" if d.get("certs") else ""
            note = f"<br><sub>⭐ {cell(d['featured_note'])}</sub>" if d.get("featured_note") else ""
            # featured_text replaces the Deal cell in this block; one line per text line.
            if d.get("featured_text"):
                deal = "<br>".join(cell(line) for line in str(d["featured_text"]).strip().splitlines())
            else:
                deal = f"{cell(d['discount'])}{note}"
            out.append(f"| {logo_html(d)}**[{cell(d['vendor'])}]({d['url']})**{certs} | {deal} |")
        out.append("")

    ending = sorted(
        (r for r in live if as_date(r[1].get("ends"))),
        key=lambda r: as_date(r[1]["ends"]),
    )[:5]
    if ending:
        out.append("### ⏰ Ending next\n")
        for (_, label), d in ending:
            code = f" — code `{d['code']}`" if d.get("code") else ""
            out.append(f"- **[{d['vendor']}]({d['url']})** · {d['discount']}{code} · ends {fmt_date(d['ends'])}")
        out.append("")

    for cat, title in CATEGORIES.items():
        items = sorted(
            (r for r in rows if r[1]["category"] == cat and r[0][0] not in ("4", "5")),
            key=lambda r: (r[0][0], r[1]["vendor"].lower()),
        )
        if not items:
            continue
        out.append(f"## {title}\n")
        out.append("| Status | Vendor | Offer | Discount | Code | Ends | Verified |")
        out.append("|---|---|---|---|---|---|---|")
        for (_, label), d in items:
            certs = f"<br><sub>{', '.join(d['certs'])}</sub>" if d.get("certs") else ""
            note = f"<br><sub>ℹ️ {cell(d['notes'])}</sub>" if d.get("notes") else ""
            code = f"`{cell(d['code'])}`" if d.get("code") else (
                "—" if d["discount"] == "TBA" or d["category"] == "free" else "_auto_")
            verified = "✔️ vendor" if d["source"] == "vendor" else "⚠️ unconfirmed"
            out.append(
                f"| {label} | **[{cell(d['vendor'])}]({d['url']})** | {cell(d['offer'])}{certs}{note} "
                f"| {cell(d['discount'])} | {code} | {fmt_date(d.get('ends'))} | {verified} |"
            )
        out.append("")

    if watch:
        out.append("## 👀 Watchlist — not announced yet\n")
        out.append("These vendors ran a Christmas / holiday / New Year sale **last season (Dec 2025 – Jan 2026)** "
                   "but haven't announced 2026–27 terms yet. Last season's offers are shown only as a guide "
                   "and are **not** current. Open an issue or PR as soon as one goes live.\n")
        order = list(CATEGORIES)
        for cat in order:
            group = sorted((r for r in watch if r[1]["category"] == cat), key=lambda r: r[1]["vendor"].lower())
            if not group:
                continue
            out.append(f"#### {CATEGORIES[cat]}\n")
            out.append("| Vendor | What's usually on sale | Last season (Dec 2025 – Jan 2026) | Notes |")
            out.append("|---|---|---|---|")
            for _, d in group:
                certs = f"<br><sub>{', '.join(d['certs'])}</sub>" if d.get("certs") else ""
                out.append(
                    f"| **[{cell(d['vendor'])}]({d['url']})** | {cell(d['offer'])}{certs} "
                    f"| {cell(d.get('last_year')) or '—'} | {cell(d.get('notes')) or '—'} |"
                )
            out.append("")

    if expired:
        out.append("<details><summary>❌ Expired deals</summary>\n")
        out.append("| Vendor | Offer | Discount | Ended |")
        out.append("|---|---|---|---|")
        for _, d in sorted(expired, key=lambda r: r[1]["vendor"].lower()):
            out.append(f"| [{cell(d['vendor'])}]({d['url']}) | {cell(d['offer'])} | {cell(d['discount'])} | {fmt_date(d['ends'])} |")
        out.append("\n</details>\n")

    return "\n".join(out)


def splice(path: Path, start: str, end: str, body: str) -> bool:
    text = path.read_text()
    if start not in text or end not in text:
        print(f"{path.name} is missing the {start} / {end} markers", file=sys.stderr)
        return False
    head, rest = text.split(start, 1)
    _, tail = rest.split(end, 1)
    path.write_text(f"{head}{start}\n{body}\n{end}{tail}")
    return True


def export(deals: list[dict], today: dt.date) -> None:
    clean = []
    for d in deals:
        row = {k: (v.isoformat() if isinstance(v, dt.date) else v) for k, v in d.items()}
        row["status"] = status(d, today)[1]
        clean.append(row)
    (ROOT / "data" / "deals.json").write_text(json.dumps(clean, indent=2, ensure_ascii=False) + "\n")
    fields = ["status", "vendor", "category", "offer", "certs", "discount", "code",
              "starts", "ends", "url", "source", "source_url", "featured", "featured_note", "featured_text", "pinned", "logo", "logo_dark", "last_year", "notes", "last_checked"]
    with open(ROOT / "data" / "deals.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        for row in clean:
            row = dict(row)
            row["certs"] = "; ".join(row.get("certs") or [])
            w.writerow(row)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="validate only")
    ap.add_argument("--today", type=dt.date.fromisoformat, default=dt.date.today())
    args = ap.parse_args()

    deals = (yaml.safe_load(DATA.read_text()) or {}).get("deals") or []
    errors = validate(deals)
    if errors:
        print("❌ data/deals.yml has problems:\n  - " + "\n  - ".join(errors), file=sys.stderr)
        return 1
    print(f"✅ {len(deals)} deals valid")
    if args.check:
        return 0

    if not splice(README, START, END, render(deals, args.today)):
        return 1
    export(deals, args.today)
    print("📝 README.md, data/deals.json, data/deals.csv regenerated")
    return 0


if __name__ == "__main__":
    sys.exit(main())
