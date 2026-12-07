"""Free, real Web Search acceptance probe (no paid search key, no GPU).

Runs the three scenarios the directive names:
  A. a current technical topic;
  B. the latest changes of a specific product;
  C. current vulnerability advisories for a dependency;

then fetches the first result of each to prove the page itself is readable and relevant.
Writes `search-live.json`. A PASS requires real results, primary-source preference, real page text
and query-term overlap — never two links and 300 characters.
"""

from __future__ import annotations

import asyncio
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(REPO / "apps" / "backend"))

from app.agent.webclient import fetch_page  # noqa: E402
from app.tools.search.chain import free_search, parse_query, query_terms  # noqa: E402

CASES = {
    # No `site:` here: the release intent is what the answer must satisfy, and the official CPython
    # release tag is a primary source. The earlier query forced python.org and accepted the generic
    # downloads page; that is exactly the false PASS this probe must not repeat.
    "technical_topic": "Python 3.13 release notes",
    "product_changes": "FastAPI latest release changelog release notes",
    "dependency_advisory": "urllib3 2.2.1 CVE vulnerability advisory",
}
PRIMARY = ("python.org", "github.com", "nvd.nist.gov", "osv.dev")
VERSION = re.compile(r"\b(\d+\.\d+(?:\.\d+)?)\b")
CVE = re.compile(r"cve-\d{4}-\d{4,7}", re.IGNORECASE)


def primary(url: str) -> bool:
    host = (urlsplit(url).hostname or "").lower()
    return any(host == item or host.endswith("." + item) for item in PRIMARY)


def main() -> int:
    report: dict = {
        "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "cases": {},
    }
    for name, query in CASES.items():
        clean, sites = parse_query(query)
        outcome = asyncio.run(free_search(query, top=5))
        terms = query_terms(clean)
        case: dict = {
            "query": query,
            "cleaned_query": clean,
            "site_filter": sites,
            "providers": outcome.providers,
            "errors": outcome.errors,
            "sources": outcome.sources,
            "relevant": [],
        }
        for source in outcome.sources:
            text = f"{source.get('title') or ''} {source.get('excerpt') or ''}".lower()
            overlap = sorted(term for term in terms if term in text)
            case["relevant"].append({"url": source["url"], "overlap": overlap})
        case["primary_first"] = bool(
            outcome.sources and primary(outcome.sources[0]["url"])
        )
        case["site_respected"] = not sites or all(
            any(
                (urlsplit(source["url"]).hostname or "").lower() == site
                or (urlsplit(source["url"]).hostname or "").lower().endswith("." + site)
                for site in sites
            )
            for source in outcome.sources
        )
        case["ok"] = bool(
            outcome.sources
            and case["primary_first"]
            and case["site_respected"]
            and all(item["overlap"] for item in case["relevant"])
        )
        version = VERSION.search(clean)
        if name == "technical_topic" and version and outcome.sources:
            first_text = " ".join(
                str(outcome.sources[0].get(key) or "")
                for key in ("url", "title", "excerpt")
            ).lower()
            case["version_named"] = version.group(1) in first_text
            case["ok"] = case["ok"] and case["version_named"]
        if name == "product_changes" and outcome.sources:
            first_url = str((outcome.sources or [{}])[0].get("url") or "").lower()
            case["release_page"] = any(
                marker in first_url for marker in ("/releases", "/tag/", "/changelog")
            )
            case["ok"] = case["ok"] and case["release_page"]
        if outcome.sources:
            first = outcome.sources[0]
            try:
                page = fetch_page(first["url"])
                case["fetched"] = {
                    "url": page.url,
                    "chars": len(page.text),
                    "head": page.text[:400],
                    "contains_query_term": any(
                        term in page.text.lower() for term in terms
                    ),
                }
                case["ok"] = (
                    case["ok"]
                    and len(page.text) >= 200
                    and case["fetched"]["contains_query_term"]
                )
                if name == "technical_topic" and version:
                    case["page_names_version"] = version.group(1) in page.text
                    case["ok"] = case["ok"] and case["page_names_version"]
                if name == "dependency_advisory":
                    found = {item.upper() for item in CVE.findall(page.text)}
                    case["cve_ids"] = sorted(found)[:5]
                    case["page_states_applicability"] = any(
                        marker in page.text.lower()
                        for marker in ("affected", "fixed", "before", "prior to", "version")
                    )
                    case["ok"] = (
                        case["ok"]
                        and bool(found)
                        and case["page_states_applicability"]
                    )
            except Exception as error:  # noqa: BLE001
                case["fetched"] = {"error": f"{type(error).__name__}: {error}"[:200]}
                case["ok"] = False
        report["cases"][name] = case
    report["finished_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    report["ok"] = all(case["ok"] for case in report["cases"].values())
    (HERE / "search-live.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    print(
        json.dumps(
            {
                name: {
                    "ok": case["ok"],
                    "first": (case["sources"] or [{}])[0].get("url"),
                }
                for name, case in report["cases"].items()
            },
            ensure_ascii=False,
            indent=1,
        )
    )
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
