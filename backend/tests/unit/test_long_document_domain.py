from __future__ import annotations

from decimal import Decimal

from ledgerlens.modules.contracts.domain.long_document import (
    IDENTITY_FIELDS,
    build_parts,
    detect_agreements,
    estimate_cost,
    merge_parts,
    plan_long_document,
    route_fields,
    split_sections,
)
from ledgerlens.modules.contracts.domain.summary import (
    faithfulness,
    offline_sections,
    summary_status,
)

FIELDS = ["title", "vendor_name", "end_date", "notice_period_days", "annual_value", "governing_law"]


def _page(number: int, *lines: str) -> tuple[int, str]:
    return number, "\n".join([*lines, f"REF - Confidential Page {number}"])


PAGES = [
    _page(
        1,
        "SERVICES AGREEMENT",
        "Agreement Reference: REF-1",
        "1. Definitions",
        '"Fee" means the annual fee.',
        "2. Term",
        "The initial term ends on 1 May 2030.",
    ),
    _page(
        2,
        "3. Charges",
        "The annual fee is EUR 10,000.00.",
        "Item Quantity Charge",
        "Support 1 EUR 10,000.00",
        "4. Governing Law",
        "This Agreement is governed by the laws of Ireland.",
    ),
    _page(3, "5. Service Desk", "The provider runs a service desk.", "The desk opens at nine."),
    _page(
        4,
        "AMENDMENT NO. 1 TO THE SERVICES AGREEMENT",
        "Amendment Reference: REF-1-A1",
        "1. Changes",
        "The annual fee is EUR 12,000.00.",
        "The notice period for non-renewal is reduced to sixty (60) days.",
    ),
]


def test_sections_start_at_headings_and_page_footers_are_dropped() -> None:
    sections = split_sections(PAGES)
    titles = [s.title for s in sections]
    assert titles[:5] == [None, "1. Definitions", "2. Term", "3. Charges", "4. Governing Law"]
    assert all("Confidential Page" not in text for s in sections for _, text in s.lines)
    charges = next(s for s in sections if s.title == "3. Charges")
    # The table rows stay in the clause they belong to.
    assert [text for _, text in charges.lines][-2:] == [
        "Item Quantity Charge",
        "Support 1 EUR 10,000.00",
    ]
    kinds = {s.title: s.kind for s in sections}
    assert kinds["1. Definitions"] == "definitions"
    assert kinds["AMENDMENT NO. 1 TO THE SERVICES AGREEMENT"] == "amendment"
    assert kinds["1. Changes"] == "amendment"


def test_parts_never_cut_a_section_and_an_amendment_starts_its_own_part() -> None:
    sections = split_sections(PAGES)
    parts = build_parts(sections, part_chars=120)
    flattened = [s for p in parts for s in p.sections]
    assert flattened == sections  # every section in exactly one part, in order
    assert parts[-1].kind == "amendment"
    assert all(s.kind == "amendment" for s in parts[-1].sections)
    big = build_parts(sections, part_chars=10)
    assert len(big) == len(sections)  # a section larger than the limit is a part of its own


def test_fields_are_routed_to_the_parts_that_mention_them() -> None:
    plan = plan_long_document(PAGES, FIELDS, part_chars=150)
    routes = plan.routes
    first = plan.parts[0].index
    for name in IDENTITY_FIELDS:
        if name in FIELDS:
            assert name in routes[first]
    amended = {n for p in plan.parts if p.kind == "amendment" for n in routes[p.index]}
    assert {"annual_value", "notice_period_days"} <= amended
    law = [i for i, names in routes.items() if "governing_law" in names]
    assert law
    assert all("governed by" in plan.parts[i].text().casefold() for i in law)
    assert [s.title for s in plan.definitions] == ["1. Definitions"]
    nothing = route_fields(plan.parts, ["payment_terms_days"])
    assert nothing[first] == ("payment_terms_days",)  # nothing mentions it: the first part


def test_merge_prefers_the_amendment_and_flags_the_conflict_with_both_quotes() -> None:
    plan = plan_long_document(PAGES, FIELDS, part_chars=150)
    base = next(p for p in plan.parts if p.kind == "base")
    amendment = next(p for p in plan.parts if p.kind == "amendment")
    answers = [
        (
            base,
            {
                "fields": [
                    {
                        "name": "title",
                        "value": "Services Agreement",
                        "currency": None,
                        "page": 1,
                        "quote": "SERVICES AGREEMENT",
                    },
                    {
                        "name": "annual_value",
                        "value": "10000.00",
                        "currency": "EUR",
                        "page": 2,
                        "quote": "The annual fee is EUR 10,000.00",
                    },
                    {
                        "name": "governing_law",
                        "value": "Ireland",
                        "currency": None,
                        "page": 2,
                        "quote": "governed by the laws of Ireland",
                    },
                ],
                "clauses": [
                    {
                        "clause_type": "governing_law",
                        "title": "Law",
                        "summary": "s",
                        "page": 2,
                        "quote": "governed by the laws of Ireland",
                    }
                ],
            },
        ),
        (
            amendment,
            {
                "fields": [
                    {
                        "name": "title",
                        "value": "Amendment No. 1",
                        "currency": None,
                        "page": 4,
                        "quote": "AMENDMENT NO. 1",
                    },
                    {
                        "name": "annual_value",
                        "value": "12,000.00",
                        "currency": "EUR",
                        "page": 4,
                        "quote": "The annual fee is EUR 12,000.00",
                    },
                ],
                "clauses": [
                    {
                        "clause_type": "governing_law",
                        "title": "Law",
                        "summary": "s",
                        "page": 2,
                        "quote": "governed by the laws of Ireland",
                    }
                ],
            },
        ),
    ]
    merged = merge_parts(answers, FIELDS)
    values = {f["name"]: f for f in merged.fields}
    assert values["annual_value"]["value"] == "12,000.00"
    assert values["annual_value"]["page"] == 4
    assert values["title"]["value"] == "Services Agreement"  # identity: never the amendment
    assert values["end_date"]["value"] is None
    (conflict,) = merged.conflicts
    assert conflict["field"] == "annual_value"
    assert conflict["resolution"] == "amendment_prevails"
    assert {c["quote"] for c in conflict["candidates"]} == {
        "The annual fee is EUR 10,000.00",
        "The annual fee is EUR 12,000.00",
    }
    assert len(merged.clauses) == 1  # the same clause found twice is kept once


def test_equal_values_written_differently_are_not_a_conflict() -> None:
    plan = plan_long_document(PAGES, FIELDS, part_chars=150)
    a, b = plan.parts[0], plan.parts[1]
    merged = merge_parts(
        [
            (
                a,
                {
                    "fields": [
                        {
                            "name": "annual_value",
                            "value": "10000.00",
                            "currency": "EUR",
                            "page": 2,
                            "quote": "x",
                        }
                    ],
                    "clauses": [],
                },
            ),
            (
                b,
                {
                    "fields": [
                        {
                            "name": "annual_value",
                            "value": "10,000",
                            "currency": "EUR",
                            "page": 3,
                            "quote": "y",
                        }
                    ],
                    "clauses": [],
                },
            ),
        ],
        FIELDS,
    )
    assert merged.conflicts == []
    assert {f["name"]: f for f in merged.fields}["annual_value"]["page"] == 2


def test_bundles_are_split_at_new_agreement_references_only() -> None:
    bundle = [
        (1, "CLEANING AGREEMENT\nAgreement Reference: A-1\nText"),
        (2, "More text"),
        (3, "SECURITY AGREEMENT\nAgreement Reference: B-2\nText"),
        (4, "AMENDMENT NO. 1\nAmendment Reference: B-2-A1\nText"),
        (5, "LEASE\nLease Reference: C-3"),
    ]
    assert detect_agreements(bundle) == [(1, 2, "A-1"), (3, 4, "B-2"), (5, 5, "C-3")]
    assert detect_agreements(PAGES) == [(1, 4, "REF-1")]
    assert detect_agreements([]) == []


def test_cost_estimate_counts_parts_and_definitions() -> None:
    plan = plan_long_document(PAGES, FIELDS, part_chars=150)
    estimate = estimate_cost(
        plan,
        page_count=4,
        model_id="claude-sonnet-4-5",
        input_price_per_mtok=Decimal(3),
        output_price_per_mtok=Decimal(15),
        approval_page_limit=150,
    )
    assert estimate["parts"] == len(plan.parts)
    assert estimate["outputTokens"] == 1500 * len(plan.parts)
    assert Decimal(estimate["costUsd"]) > 0


def test_offline_summary_uses_verified_values_and_clauses_only() -> None:
    sections = offline_sections(
        [
            {
                "name": "vendor_name",
                "value": "Atlas Ltd",
                "page": 1,
                "quote": "Atlas Ltd (the",
                "status": "verified",
            },
            {
                "name": "annual_value",
                "value": {"amount": "21600.0000", "currency": "GBP"},
                "page": 1,
                "quote": "fee",
                "status": "confirmed",
            },
            {
                "name": "end_date",
                "value": "2027-01-01",
                "page": 1,
                "quote": "ends",
                "status": "needs_review",
            },
            {"name": "title", "value": "T", "page": 1, "quote": "T", "status": "verified"},
        ],
        [
            {
                "clause_type": "liability",
                "title": "Liability",
                "summary": "Capped at fees",
                "page": 2,
                "quote": "q",
                "verified": True,
            },
            {
                "clause_type": "sla",
                "title": "SLA",
                "summary": "s",
                "page": 2,
                "quote": "q2",
                "verified": False,
            },
        ],
    )
    by_key = {s["key"]: s["lines"] for s in sections}
    assert [line["text"] for line in by_key["parties"]] == ["Supplier: Atlas Ltd."]
    assert by_key["money"][0]["text"] == "Annual value: GBP 21,600.00."
    assert by_key["term_and_renewal"] == []
    assert by_key["risks"][0]["text"] == "Liability: Capped at fees."
    assert by_key["obligations"] == []
    assert faithfulness([]) is None
    assert faithfulness([True, True, False, True]) == Decimal("0.7500")
    assert summary_status(Decimal("0.95")) == "ready"
    assert summary_status(Decimal("0.75")) == "needs_review"
    assert summary_status(None) == "needs_review"
