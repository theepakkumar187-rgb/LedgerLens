from __future__ import annotations

from decimal import Decimal

from hypothesis import given
from hypothesis import strategies as st

from ledgerlens.modules.allocations.domain import (
    Balance,
    Candidate,
    InvoiceFacts,
    decide,
    heuristic_scores,
    model_scores,
    order_candidates,
    score_choice,
    validate_split,
)

THRESHOLD = Decimal("0.90")


def candidate(cc: str, pc: str, vendor: str | None, description: str = "Line") -> Candidate:
    return Candidate(
        ref="",
        line_id=f"{cc}-{pc}",
        line_key=f"d|FY2027|{cc}|{pc}|EUR",
        cost_centre=cc,
        project_code=pc,
        vendor_id=vendor,
        vendor_name=vendor,
        description=description,
        budget=Decimal("60000"),
        currency="EUR",
    )


def facts(project: str | None = "PRJ-1", vendor_status: str = "confirmed") -> InvoiceFacts:
    return InvoiceFacts(
        project_code=project,
        vendor_id="V",
        vendor_status=vendor_status,  # type: ignore[arg-type]
        amount=Decimal("1000"),
        currency="EUR",
        fiscal_year="FY2027",
    )


def test_candidates_get_stable_refs() -> None:
    ordered = order_candidates(
        [candidate("CC-2", "PRJ-1", None), candidate("CC-1", "PRJ-1", "V", "B")]
    )
    assert [(c.ref, c.cost_centre) for c in ordered] == [("L1", "CC-1"), ("L2", "CC-2")]


def test_clean_match_scores_high_and_alias_vendor_lower() -> None:
    cands = order_candidates([candidate("CC-1", "PRJ-1", "V"), candidate("CC-2", "PRJ-1", None)])
    scores = {"L1": 0.95, "L2": 0.35}
    clean = score_choice(facts(), cands, cands[0], method="model", scores=scores)
    assert clean.confidence == Decimal("0.9850")
    assert clean.factors["unique"]
    assert clean.factors["margin"]
    proposed = score_choice(
        facts(vendor_status="proposed"), cands, cands[0], method="model", scores=scores
    )
    assert proposed.confidence == Decimal("0.8850")


def test_missing_project_code_needs_a_person_until_a_rule_exists() -> None:
    cands = order_candidates([candidate("CC-1", "PRJ-1", "V")])
    by_model = score_choice(
        facts(project=None), cands, cands[0], method="model", scores={"L1": 0.8}
    )
    assert by_model.confidence == Decimal("0.5400")
    by_rule = score_choice(
        facts(project=None),
        cands,
        cands[0],
        method="rule",
        scores={"L1": 1.0},
        rule_confirmations=2,
    )
    assert by_rule.confidence == Decimal("1.0000")
    assert by_rule.factors["ruleConfirmations"] == 2


def test_heuristic_ranking_has_no_model_score() -> None:
    cands = order_candidates([candidate("CC-1", "PRJ-1", "V")])
    scores = heuristic_scores(facts(), cands)
    result = score_choice(facts(), cands, cands[0], method="heuristic", scores=scores)
    assert result.confidence < THRESHOLD


def test_model_scores_are_clamped_and_unknown_refs_ignored() -> None:
    scores, best = model_scores(
        {
            "ranking": [
                {"candidate": "L1", "score": 1.7, "reason": ""},
                {"candidate": "L9", "score": 0.9, "reason": ""},
                {"candidate": "L2", "score": -1, "reason": ""},
            ],
            "best_candidate": "L9",
        },
        ["L1", "L2"],
    )
    assert scores == {"L1": 1.0, "L2": 0.0}
    assert best == "L1"


def test_decide_blocks_over_budget_low_confidence_and_blocking_reasons() -> None:
    within = Balance(Decimal("100"), Decimal("50"))
    assert decide(
        confidence=Decimal("0.95"),
        threshold=THRESHOLD,
        reasons=[],
        balance=within,
        amount=Decimal("50"),
    ).auto_confirm
    over = decide(
        confidence=Decimal("0.95"),
        threshold=THRESHOLD,
        reasons=[],
        balance=within,
        amount=Decimal("51"),
    )
    assert not over.auto_confirm
    assert over.reasons == ["over_budget"]
    low = decide(
        confidence=Decimal("0.5"),
        threshold=THRESHOLD,
        reasons=["missing_project_code"],
        balance=None,
        amount=None,
    )
    assert low.reasons == ["missing_project_code", "low_confidence"]
    blocked = decide(
        confidence=Decimal("0.99"),
        threshold=THRESHOLD,
        reasons=["vendor_unconfirmed"],
        balance=None,
        amount=None,
    )
    assert not blocked.auto_confirm


@given(
    budget=st.decimals(min_value=0, max_value=10**9, places=4),
    spent=st.decimals(min_value=0, max_value=10**9, places=4),
    amount=st.decimals(min_value=-(10**6), max_value=10**6, places=4),
)
def test_credits_never_go_over_budget(budget: Decimal, spent: Decimal, amount: Decimal) -> None:
    balance = Balance(budget, spent)
    assert balance.remaining == budget - spent
    if amount <= 0:
        assert not balance.over_after(amount)
    else:
        assert balance.over_after(amount) == (spent + amount > budget)


@given(parts=st.lists(st.decimals(min_value=1, max_value=10**6, places=2), min_size=2, max_size=6))
def test_split_parts_must_add_up(parts: list[Decimal]) -> None:
    total = sum(parts, Decimal(0))
    assert validate_split(parts, total) == []
    assert validate_split(parts, total + 1)
    assert validate_split(parts[:1], parts[0])
    assert validate_split([-p for p in parts], -total) == []
