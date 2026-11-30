"""Explicit REST fallback probe; this is not the preferred MCP integration."""
import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

import httpx


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("query", nargs="?", default="AI Engineer")
    parser.add_argument("--country", default="IN")
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument("--detail-first", action="store_true")
    args = parser.parse_args()
    response = httpx.get(
        "https://freehire.me/api/v1/jobs/search",
        params={"q": args.query, "countries": args.country, "limit": min(args.limit, 100)},
        timeout=20,
    )
    response.raise_for_status()
    payload = response.json()
    result = {"source": "Freehire public REST API", "checked_at": datetime.now(timezone.utc).isoformat(), "query": vars(args), "response": payload}
    if args.detail_first and payload.get("data"):
        slug = payload["data"][0].get("public_slug")
        detail_response = httpx.get(f"https://freehire.me/api/v1/jobs/{slug}", timeout=20)
        detail_response.raise_for_status()
        result["first_job_detail"] = detail_response.json()
    output = Path(__file__).resolve().parents[2] / "data/jobs/freehire_rest_sample.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps({"status": "ok", "returned": len(payload.get("data", [])), "total": payload.get("meta", {}).get("total"), "detail_retrieved": bool(result.get("first_job_detail")), "saved": str(output)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
