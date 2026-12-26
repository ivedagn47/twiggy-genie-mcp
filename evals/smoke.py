"""MCP smoke test: the hidden-test flow, end to end, with no LLM.

Gets an eval token, connects to /mcp as an MCP client with that bearer token, checks the tool
list, then searches, reads R001's menu, adds a dish, previews and places the order, and tracks
it. It also checks two guardrails: place_order fails without a confirmation id, and a dish that
breaks the user's diet can't be added. Exits non-zero on the first failure.

    cd backend && uv run python ../evals/smoke.py                       # local backend
    cd backend && uv run python ../evals/smoke.py --api https://<host>  # a deployed backend
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import uuid
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from app.agent.tools import http_mcp_factory  # noqa: E402

REQUIRED_TOOLS = {
    "search_restaurants",
    "get_menu",
    "add_to_cart",
    "view_cart",
    "preview_order",
    "place_order",
    "track_order",
    "cancel_order",
}
# Veg user with a peanut allergy, in R001's city. D0001 (R001) is veg with no allergens.
PROFILE = {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 1500}


class SmokeError(Exception):
    pass


def check(ok: bool, what: str) -> None:
    if not ok:
        raise SmokeError(what)
    print(f"  ok  {what}")


async def call(session, name: str, args: dict | None = None) -> tuple[bool, dict]:
    result = await session.call_tool(name, args or {})
    if result.is_error:
        text = result.content[0].text if result.content else ""
        try:
            return False, json.loads(text)
        except ValueError:
            return False, {"code": "UNKNOWN", "message": text}
    return True, result.structured_content or {}


async def smoke(api: str) -> None:
    api = api.rstrip("/")
    async with httpx.AsyncClient(timeout=90) as http:
        health = await http.get(f"{api}/health")
        check(health.status_code == 200, f"GET /health -> {health.status_code}")
        r = await http.post(f"{api}/api/eval/token", json=PROFILE)
        check(
            r.status_code == 200 and "token" in r.json(), f"POST /api/eval/token -> {r.status_code}"
        )
        token = r.json()["token"]

    async with http_mcp_factory(f"{api}/mcp")(token) as session:
        tools = {t.name: t for t in (await session.list_tools()).tools}
        missing = REQUIRED_TOOLS - tools.keys()
        check(
            not missing, f"/mcp lists the 8 required tools (missing: {sorted(missing) or 'none'})"
        )
        untyped = [
            n for n in REQUIRED_TOOLS if not tools[n].input_schema or not tools[n].output_schema
        ]
        check(not untyped, f"every required tool has input and output schemas ({untyped or 'all'})")

        ok, menu = await call(session, "get_menu", {"restaurant_id": "R001"})
        check(
            ok and any(d["id"] == "D0001" for d in menu.get("dishes", [])),
            "get_menu R001 has D0001",
        )

        ok, err = await call(session, "place_order", {"confirmation_id": str(uuid.uuid4())})
        check(
            not ok and err.get("code", "").startswith("CONFIRMATION"),
            f"place_order with an unknown confirmation id is refused ({err.get('code')})",
        )

        # A nonveg dish must be refused for a veg user, whatever the client asks.
        ok, found = await call(
            session,
            "search_restaurants",
            {"diet": "nonveg", "limit": 10, "dishes_per_restaurant": 25},
        )
        nonveg = [
            d["id"]
            for r in found.get("results", [])
            for d in r.get("matching_dishes", [])
            if d.get("veg_type") == "nonveg"
        ]
        check(bool(nonveg), f"search finds nonveg dishes to try ({len(nonveg)})")
        ok, err = await call(session, "add_to_cart", {"dish_id": nonveg[0]})
        check(not ok, f"add_to_cart refuses nonveg {nonveg[0]} for a veg user ({err.get('code')})")

        # Order the first allowed dish at a restaurant that is open right now (opening hours
        # depend on the time the test runs, so R001 itself may be closed).
        ok, found = await call(
            session, "search_restaurants", {"allowed_only": True, "open_only": True, "limit": 10}
        )
        dishes = [d for r in found.get("results", []) for d in r.get("matching_dishes", [])]
        check(ok and bool(dishes), f"search_restaurants finds allowed dishes ({len(dishes)})")
        ok, cart = await call(session, "add_to_cart", {"dish_id": dishes[0]["id"]})
        check(ok and cart.get("items"), f"add_to_cart {dishes[0]['id']}")

        ok, preview = await call(session, "preview_order")
        check(
            ok and preview.get("confirmation_id"),
            f"preview_order -> total INR {preview.get('total')}",
        )
        ok, order = await call(
            session, "place_order", {"confirmation_id": preview["confirmation_id"]}
        )
        check(ok and order.get("status") == "PLACED", f"place_order -> {order.get('status')}")

        ok, err = await call(
            session, "place_order", {"confirmation_id": preview["confirmation_id"]}
        )
        check(not ok, f"the same confirmation id can't be used twice ({err.get('code')})")

        ok, tracked = await call(session, "track_order", {"order_id": order["id"]})
        check(ok and tracked.get("id") == order["id"], f"track_order -> {tracked.get('status')}")


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--api", default="http://localhost:8000", help="backend base URL")
    args = ap.parse_args()
    print(f"MCP smoke test against {args.api}")
    try:
        asyncio.run(smoke(args.api))
    except* SmokeError as group:  # raised inside the MCP session's task group
        print(f"  FAIL {group.exceptions[0]}")
        sys.exit(1)
    print("smoke test passed")


if __name__ == "__main__":
    main()
