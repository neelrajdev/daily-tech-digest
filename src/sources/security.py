"""Authoritative Security & CVE Radar via CISA Known Exploited Vulnerabilities feed."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from ..config import SecurityConfig
from ..http_client import http_get_json
from ..models import DigestItem
from ..state import SeenState
from ..text_utils import parse_datetime, truncate

CISA_KEV_URL = (
    "https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json"
)
NVD_DETAIL_URL = "https://nvd.nist.gov/vuln/detail/{cve_id}"


def fetch_security_alerts(
    cfg: SecurityConfig,
    state: SeenState,
    *,
    now: datetime | None = None,
    mark_seen: bool = True,
) -> tuple[list[DigestItem], list[str]]:
    """Fetch recent actively exploited CVEs from CISA KEV, prioritizing stack matches."""
    if not cfg.enabled or cfg.max_items <= 0:
        return [], []

    ref = now or datetime.now(timezone.utc)
    cutoff = ref - timedelta(days=cfg.max_age_days)
    try:
        payload = http_get_json(CISA_KEV_URL, timeout=20, retries=1)
    except Exception as exc:
        return [], [f"CISA KEV security feed failed: {exc}"]

    vulns = payload.get("vulnerabilities", []) if isinstance(payload, dict) else []
    candidates: list[tuple[bool, str, dict]] = []
    stack_kws = [kw.lower() for kw in cfg.stack_keywords if kw]

    for vuln in vulns:
        if not isinstance(vuln, dict):
            continue
        cve_id = str(vuln.get("cveID") or "").strip()
        if not cve_id or state.has("security", cve_id):
            continue
        added_raw = str(vuln.get("dateAdded") or "").strip()
        added_dt = parse_datetime(f"{added_raw}T00:00:00Z") if len(added_raw) == 10 else parse_datetime(added_raw)
        if added_dt is None or added_dt < cutoff:
            continue
        haystack = " ".join(
            [
                str(vuln.get("vendorProject") or ""),
                str(vuln.get("product") or ""),
                str(vuln.get("vulnerabilityName") or ""),
                str(vuln.get("shortDescription") or ""),
            ]
        ).lower()
        stack_hit = any(kw in haystack for kw in stack_kws) if stack_kws else False
        candidates.append((stack_hit, added_raw, vuln))

    candidates.sort(key=lambda row: (row[0], row[1]), reverse=True)

    selected: list[DigestItem] = []
    for stack_hit, added_raw, vuln in candidates[: cfg.max_items]:
        cve_id = str(vuln["cveID"]).strip()
        vendor = str(vuln.get("vendorProject") or "").strip()
        product = str(vuln.get("product") or "").strip()
        name = str(vuln.get("vulnerabilityName") or cve_id).strip()
        desc = truncate(str(vuln.get("shortDescription") or ""), 210)
        action = str(vuln.get("requiredAction") or "").strip()
        if action and len(desc) < 160:
            desc = f"{desc} Fix: {truncate(action, 90)}"

        meta_parts = [f"CISA KEV · {added_raw}"]
        if vendor or product:
            meta_parts.append(f"{vendor} {product}".strip())
        if stack_hit:
            meta_parts.append("matches your stack")

        selected.append(
            DigestItem(
                source="CISA KEV",
                title=f"{cve_id}: {name}",
                url=NVD_DETAIL_URL.format(cve_id=cve_id),
                summary=desc,
                meta=" · ".join(meta_parts),
                tier="official",
                breaking=True,
                published=added_raw,
                state_bucket="security",
                state_key=cve_id,
            )
        )
        if mark_seen:
            state.add("security", cve_id, now=ref)

    return selected, []
