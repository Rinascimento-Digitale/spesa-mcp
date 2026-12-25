import asyncio
import json
from pathlib import Path

import pytest

from spesa_mcp import flyers
from spesa_mcp.db import SpesaDB
from spesa_mcp.planner import ShoppingPlanner
from spesa_mcp.server import create_server

READ_ONLY = (True, False)
WRITES_WITHOUT_LOSS = (False, False)
DESTRUCTIVE = (False, True)

HINTS_BY_TOOL = {
    "get_remaining_items": READ_ONLY,
    "add_item": WRITES_WITHOUT_LOSS,
    "mark_in_cart": WRITES_WITHOUT_LOSS,
    "import_receipts": WRITES_WITHOUT_LOSS,
    "plan_shopping_trip": DESTRUCTIVE,
    "finish_trip": DESTRUCTIVE,
    "sync_offers": DESTRUCTIVE,
    "import_flyer": DESTRUCTIVE,
}

FLYER_PAGE = """
Dall'8 al 21 ottobre
PASTA DI SEMOLA GAROFALO
€ 1,09
invece di € 1,79
RISPARMI € 0,70
"""


def _published_annotations(server) -> dict:
    return {tool.name: tool.annotations for tool in asyncio.run(server.list_tools())}


def _database_content(database_path: Path) -> list[str]:
    with SpesaDB(database_path).connect() as connection:
        return list(connection.iterdump())


@pytest.fixture
def database_path(tmp_path: Path) -> Path:
    path = tmp_path / "spesa.db"
    database = SpesaDB(path)
    database.upsert_offer(store="Lidl", product_name="Mele", promo_price=1.0, regular_price=2.0)
    ShoppingPlanner(database).plan_shopping_trip(items=["Latte", "Pane"])
    return path


@pytest.fixture
def arguments_by_tool(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, dict]:
    offers_path = tmp_path / "offers.json"
    offers_path.write_text(
        json.dumps([{"store": "Coop", "product_name": "Burro", "promo_price": 1.5, "regular_price": 2.5}]),
        encoding="utf-8",
    )
    receipts_path = tmp_path / "receipts.json"
    receipts_path.write_text(
        json.dumps([{"receipt_id": "receipt-1", "store": "Coop", "items": [{"name": "Uova", "price": 2.0}]}]),
        encoding="utf-8",
    )
    monkeypatch.setattr(flyers, "extract_pdf_pages", lambda *_args, **_kwargs: [FLYER_PAGE])
    return {
        "get_remaining_items": {"current_store": "Coop"},
        "add_item": {"name": "Yogurt"},
        "mark_in_cart": {"item_names": ["Latte"]},
        "import_receipts": {"path": str(receipts_path), "format": "json"},
        "plan_shopping_trip": {"items": ["Burro"]},
        "finish_trip": {},
        "sync_offers": {"json_path": str(offers_path)},
        "import_flyer": {"pdf_path": str(tmp_path / "flyer.pdf"), "store": "Coop"},
    }


def test_every_tool_publishes_its_hints(tmp_path: Path):
    annotations_by_tool = _published_annotations(create_server(tmp_path / "spesa.db"))

    assert {
        name: annotations and (annotations.read_only_hint, annotations.destructive_hint)
        for name, annotations in annotations_by_tool.items()
    } == HINTS_BY_TOOL


@pytest.mark.parametrize("tool_name", HINTS_BY_TOOL)
def test_only_a_tool_that_leaves_the_database_unchanged_is_read_only(
    tool_name: str, database_path: Path, arguments_by_tool: dict[str, dict]
):
    server = create_server(database_path)
    content_before = _database_content(database_path)

    asyncio.run(server.call_tool(tool_name, arguments_by_tool[tool_name]))

    is_unchanged = _database_content(database_path) == content_before
    assert _published_annotations(server)[tool_name].read_only_hint is is_unchanged


def test_read_only_tool_does_not_create_a_trip(tmp_path: Path):
    database_path = tmp_path / "spesa.db"
    server = create_server(database_path)
    content_before = _database_content(database_path)

    asyncio.run(server.call_tool("get_remaining_items", {}))

    assert _database_content(database_path) == content_before
