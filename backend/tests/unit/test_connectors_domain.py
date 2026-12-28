"""Connector sources replayed from fixtures, retry-after parsing, admin rules and the monthly
burn rows (no database)."""

from __future__ import annotations

import copy
import json
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from ledgerlens.core.config import REPO_ROOT
from ledgerlens.modules.admin.domain import check_grant, check_retention_rule, like_prefix
from ledgerlens.modules.allocations.domain.burn import (
    BurnLine,
    csv_text,
    fiscal_months,
    monthly_rows,
)
from ledgerlens.modules.connectors.domain import (
    ConnectorMisconfigured,
    DeltaTokenExpired,
    SourceUnavailable,
    Throttled,
    TokenExpired,
    file_allowed,
    parse_retry_after,
    safe_fixture_name,
    status_after_failure,
)
from ledgerlens.modules.connectors.service.sources import (
    DropFolderSource,
    MailboxSource,
    ManageEngineSource,
    PpmSource,
    SharePointDeltaSource,
)

FIXTURES = REPO_ROOT / "samples" / "connectors"
FILES = REPO_ROOT / "samples" / "out"
NOW = datetime(2026, 12, 30, 12, 0, tzinfo=UTC)


def fixture(name: str) -> dict[str, object]:
    data: dict[str, object] = json.loads((FIXTURES / name).read_text(encoding="utf-8"))
    return data


# --------------------------------------------------------------------------- rules


def test_retry_after_accepts_seconds_dates_and_defaults() -> None:
    assert parse_retry_after("120", NOW, 60) == 120
    assert parse_retry_after(30, NOW, 60) == 30
    assert parse_retry_after(None, NOW, 60) == 60
    assert parse_retry_after("Wed, 30 Dec 2026 12:05:00 GMT", NOW, 60) == 300
    assert parse_retry_after("Wed, 30 Dec 2026 11:00:00 GMT", NOW, 60) == 0
    assert parse_retry_after("soon", NOW, 45) == 45
    assert parse_retry_after("999999", NOW, 60) == 6 * 3600


def test_status_after_repeated_failures() -> None:
    assert status_after_failure(1) == "degraded"
    assert status_after_failure(2) == "degraded"
    assert status_after_failure(3) == "error"


def test_file_types_and_fixture_names() -> None:
    assert file_allowed("Contract.PDF")
    assert file_allowed("scan.tiff")
    assert not file_allowed("notes.txt")
    assert not file_allowed("payload.exe")
    assert safe_fixture_name("sharepoint.json")
    assert not safe_fixture_name("../secrets.json")
    assert not safe_fixture_name("a/b.json")
    assert not safe_fixture_name(".hidden")


def test_local_grant_rules() -> None:
    every = frozenset({"Admin", "Finance"})
    assert check_grant("Viewer", "dept", every) == []
    assert check_grant("Finance", None, every) == []
    assert [p.pointer for p in check_grant("Viewer", None, every)] == ["/departmentId"]
    assert [p.pointer for p in check_grant("Admin", "dept", every)] == ["/departmentId"]
    assert [p.pointer for p in check_grant("Root", None, every)] == ["/role"]


def test_retention_rule_rules_and_like_escaping() -> None:
    assert check_retention_rule("contract", 3650) == []
    assert len(check_retention_rule("poem", 0)) == 2
    assert like_prefix("user_role%") == "user\\_role\\%%"


# --------------------------------------------------------------------------- SharePoint delta


def test_sharepoint_full_listing_pages_and_returns_latest_versions() -> None:
    source = SharePointDeltaSource(fixture("sharepoint.json"), files_root=FILES)
    first = source.list_changes(None)
    assert [i.external_id for i in first.items] == ["01SP7QUANTIX", "01SP10SENTINEL"]
    assert first.items[1].version == '"{6A1F10},2"'
    assert first.cursor == "delta:4"
    assert not first.has_more
    later = source.list_changes(first.cursor)
    assert [(i.external_id, i.deleted) for i in later.items] == [("01SPNOTES", True)]
    assert later.cursor == "delta:5"
    empty = source.list_changes(later.cursor)
    assert empty.items == ()
    assert empty.cursor == "delta:5"


def test_sharepoint_delta_pages_from_a_token() -> None:
    source = SharePointDeltaSource(fixture("sharepoint.json"), files_root=FILES)
    page = source.list_changes("delta:0")
    assert len(page.items) == 2
    assert page.has_more
    assert page.cursor == "delta:2"
    rest = source.list_changes(page.cursor)
    assert [i.external_id for i in rest.items] == ["01SPNOTES", "01SP10SENTINEL"]


def test_sharepoint_expired_token_and_garbage_token() -> None:
    data = copy.deepcopy(fixture("sharepoint.json"))
    data["oldestValidChange"] = 3
    source = SharePointDeltaSource(data, files_root=FILES)
    with pytest.raises(DeltaTokenExpired):
        source.list_changes("delta:1")
    with pytest.raises(DeltaTokenExpired):
        source.list_changes("not-a-token")


def test_access_token_expires_after_its_lifetime_and_refresh_resets_it() -> None:
    source = SharePointDeltaSource(fixture("sharepoint.json"), files_root=FILES)
    for _ in range(3):
        source.list_changes(None)
    with pytest.raises(TokenExpired):
        source.list_changes(None)
    source.refresh_token()
    assert source.list_changes(None).items
    assert source.token_refreshes == 1


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        ("throttled", Throttled),
        ("unavailable", SourceUnavailable),
        ("token_expired", TokenExpired),
        ("delta_expired", DeltaTokenExpired),
    ],
)
def test_scripted_failures_fire_once_on_their_call(error: str, expected: type[Exception]) -> None:
    source = MailboxSource(
        fixture("mailbox.json"),
        files_root=FILES,
        failures=[{"call": 2, "error": error, "retryAfter": 90}],
    )
    source.list_changes(None)
    with pytest.raises(expected) as raised:
        source.list_changes(None)
    if isinstance(raised.value, Throttled):
        assert raised.value.retry_after_seconds == 90
    source.list_changes(None)  # the third call works again


def test_unknown_simulated_error_is_a_configuration_problem() -> None:
    with pytest.raises(ConnectorMisconfigured):
        PpmSource(fixture("ppm.json"), files_root=FILES, failures=[{"call": 1, "error": "x"}])


# --------------------------------------------------------------------------- other sources


def test_mailbox_lists_attachments_in_received_order_with_a_cursor() -> None:
    source = MailboxSource(fixture("mailbox.json"), files_root=FILES)
    first = source.list_changes(None)
    assert [i.external_id for i in first.items] == [
        "AAMk-0001/att-1",
        "AAMk-0001/att-2",
        "AAMk-0002/att-1",
        "AAMk-0002/att-2",
    ]
    assert first.items[0].data["inline"] is True
    assert first.has_more
    second = source.list_changes(first.cursor)
    assert [i.name for i in second.items] == ["I06-atlas-clean.pdf"]
    assert not second.has_more
    assert source.list_changes(second.cursor).items == ()


def test_manageengine_and_ppm_are_read_only() -> None:
    manage = ManageEngineSource(fixture("manageengine.json"), files_root=FILES)
    items = manage.list_changes(None).items
    assert [i.name for i in items] == ["C08-atlas-hardware-maintenance.pdf"]
    ppm = PpmSource(fixture("ppm.json"), files_root=FILES)
    page = ppm.list_changes(None)
    assert page.has_more
    assert all(i.item_kind == "record" for i in page.items)
    rest = ppm.list_changes(page.cursor)
    assert len(page.items) + len(rest.items) == 12
    assert all(call.startswith("GET ") for call in manage.calls + ppm.calls)


def test_fixture_file_references_cannot_escape_the_samples() -> None:
    data = copy.deepcopy(fixture("manageengine.json"))
    data["contracts"][0]["attachments"][0]["file"] = "../../.env"  # type: ignore[index]
    source = ManageEngineSource(data, files_root=FILES)
    item = source.list_changes(None).items[0]
    with pytest.raises(ConnectorMisconfigured):
        source.fetch(item)


def test_drop_folder_lists_top_level_files_only(tmp_path: Path) -> None:
    (tmp_path / "a.pdf").write_bytes(b"%PDF-1.4 a")
    (tmp_path / ".hidden.pdf").write_bytes(b"x")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "b.pdf").write_bytes(b"x")
    (tmp_path / "link.pdf").symlink_to(tmp_path / "a.pdf")
    source = DropFolderSource(tmp_path)
    batch = source.list_changes(None)
    assert [i.external_id for i in batch.items] == ["a.pdf"]
    assert source.fetch(batch.items[0]).content == b"%PDF-1.4 a"


# --------------------------------------------------------------------------- monthly burn


def test_fiscal_months_follow_the_start_month() -> None:
    months = fiscal_months("FY2027", 4)
    assert months[0] == date(2026, 4, 1)
    assert months[-1] == date(2027, 3, 1)
    assert fiscal_months("FY2026", 1)[0] == date(2026, 1, 1)


def test_monthly_rows_accumulate_spend_and_neutralise_formulas() -> None:
    line = BurnLine(
        line_key="k",
        fiscal_year="FY2027",
        department_code="IT",
        department_name="IT",
        cost_centre="CC-1",
        project_code="PRJ-1",
        vendor="=HYPERLINK(evil)",
        description="Software",
        currency="EUR",
        budget=Decimal("1000"),
    )
    months = fiscal_months("FY2027", 4)
    rows = monthly_rows(line, {date(2026, 5, 1): Decimal("250"), months[2]: Decimal("-50")}, months)
    assert len(rows) == 12
    assert rows[1][10:] == ["250.00", "250.00", "750.00", "25.0"]
    assert rows[2][10:] == ["-50.00", "200.00", "800.00", "20.0"]
    assert rows[0][6] == "'=HYPERLINK(evil)"
    assert csv_text("-1+1") == "'-1+1"
    assert csv_text("plain") == "plain"
