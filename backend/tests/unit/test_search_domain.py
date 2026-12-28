from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st

from ledgerlens.modules.search.domain import (
    HIGHLIGHT_END,
    HIGHLIGHT_START,
    PageWords,
    WordBox,
    chunk_pages,
    context_line,
    or_tsquery,
    parse_snippet,
    query_terms,
    reciprocal_rank_fusion,
)

# --------------------------------------------------------------------------- RRF


def test_rrf_scores_are_the_sum_of_reciprocal_ranks() -> None:
    fused = reciprocal_rank_fusion([["a", "b", "c"], ["b", "d"]], k=60)
    scores = dict(fused)
    assert fused[0][0] == "b"
    assert scores["b"] == 1 / 62 + 1 / 61
    assert scores["a"] == 1 / 61
    assert scores["d"] == 1 / 62
    assert [key for key, _ in fused] == ["b", "a", "c", "d"] or [k for k, _ in fused][:2] == [
        "b",
        "a",
    ]


def test_rrf_ties_break_by_best_rank_then_first_seen() -> None:
    fused = reciprocal_rank_fusion([["x", "y"], ["y", "x"]])
    assert dict(fused)["x"] == dict(fused)["y"]
    assert [key for key, _ in fused] == ["x", "y"]
    assert [k for k, _ in reciprocal_rank_fusion([["p"], ["q"]])] == ["p", "q"]


def test_rrf_ignores_duplicates_within_one_list_and_handles_empty_lists() -> None:
    assert reciprocal_rank_fusion([[], []]) == []
    fused = dict(reciprocal_rank_fusion([["a", "a", "b"]]))
    assert fused == {"a": 1 / 61, "b": 1 / 62}


@given(
    st.lists(st.integers(0, 30), unique=True, max_size=15),
    st.lists(st.integers(0, 30), unique=True, max_size=15),
)
def test_rrf_an_item_in_both_lists_beats_one_with_the_same_rank_in_one_list(
    left: list[int], right: list[int]
) -> None:
    fused = reciprocal_rank_fusion([left, right])
    assert {key for key, _ in fused} == set(left) | set(right)
    scores = dict(fused)
    for key in set(left) & set(right):
        alone = [k for k in left if k not in right and left.index(k) >= left.index(key)]
        for other in alone:
            assert scores[key] > scores[other]
    values = [score for _, score in fused]
    assert values == sorted(values, reverse=True)


# --------------------------------------------------------------------------- queries


def test_or_tsquery_only_contains_plain_terms() -> None:
    assert or_tsquery("What's the notice period for Atlas?") == "notice | period | atlas"
    hostile = "fee' | !(rent) & <-> :* drop table"
    expression = or_tsquery(hostile)
    assert expression is not None
    assert set(expression) <= set("abcdefghijklmnopqrstuvwxyz0123456789 |")
    assert or_tsquery("the of and") is None
    assert len(query_terms(" ".join(f"word{i}" for i in range(100)))) == 32


def test_parse_snippet_splits_matches_without_html() -> None:
    text = (
        f"The {HIGHLIGHT_START}annual{HIGHLIGHT_END} fee is <b>{HIGHLIGHT_START}EUR{HIGHLIGHT_END}"
    )
    assert parse_snippet(text) == [
        {"text": "The ", "match": False},
        {"text": "annual", "match": True},
        {"text": " fee is <b>", "match": False},
        {"text": "EUR", "match": True},
    ]
    assert parse_snippet(f"unterminated {HIGHLIGHT_START}x") == [
        {"text": "unterminated x", "match": False}
    ]


# --------------------------------------------------------------------------- chunking


def _line(y: float, *words: tuple[str, float]) -> list[WordBox]:
    return [WordBox(text, x, y, x + len(text) * 5, y + 10) for text, x in words]


def _prose(y: float, text: str) -> list[WordBox]:
    out = []
    x = 50.0
    for word in text.split():
        out.append(WordBox(word, x, y, x + len(word) * 5, y + 10))
        x += len(word) * 5 + 3
    return out


def _page(number: int, rows: list[list[WordBox]]) -> PageWords:
    return PageWords(number, 595.0, 842.0, tuple(w for row in rows for w in row))


def test_tables_are_kept_whole_with_their_header_and_heading() -> None:
    page = _page(
        1,
        [
            _prose(50, "1. Fees"),
            _prose(70, "The annual fee is EUR 48,000.00, invoiced annually."),
            _prose(90, "Schedule 1 - Charges"),
            _line(110, ("Item", 50), ("Quantity", 300), ("Charge", 450)),
            _line(130, ("Licences", 50), ("200", 300), ("42,000.00", 450)),
            _line(150, ("Support", 50), ("1", 300), ("6,000.00", 450)),
            _prose(170, "Credits are deducted from the next invoice."),
            _prose(800, "REF-1 - Confidential Page 1"),
        ],
    )
    chunks = chunk_pages([page])
    tables = [c for c in chunks if c.kind == "table"]
    assert len(tables) == 1
    assert tables[0].text.splitlines() == [
        "Schedule 1 - Charges",
        "Item Quantity Charge",
        "Licences 200 42,000.00",
        "Support 1 6,000.00",
    ]
    assert all("Confidential Page" not in c.text for c in chunks)
    assert any("Credits are deducted" in c.text for c in chunks if c.kind == "text")
    assert chunks[0].section_title == "1. Fees"


def test_long_sections_split_between_lines_with_page_spans_and_boxes() -> None:
    sentence = "The supplier keeps records of every service activity for the customer."
    pages = [
        _page(
            n,
            [_prose(50, f"{n}. Section {n}")] + [_prose(70 + i * 14, sentence) for i in range(50)],
        )
        for n in (1, 2)
    ]
    chunks = chunk_pages(pages, target_tokens=300)
    assert len(chunks) > 2
    assert all(c.token_count <= 330 for c in chunks)
    for chunk in chunks:
        spans = chunk.page_spans()
        for span in spans:
            assert chunk.text[span["start"] : span["end"]].strip()
        boxes = chunk.boxes({1: (595.0, 842.0), 2: (595.0, 842.0)})
        assert [b["page"] for b in boxes] == sorted({line.page for line in chunk.lines})
        assert all(b["x0"] < b["x1"] and b["top"] < b["bottom"] for b in boxes)
    assert chunks[-1].text_with_page_markers().startswith("[page 2]")


def test_small_sections_share_a_chunk_and_context_names_the_document() -> None:
    page = _page(
        1,
        [
            _prose(50, "1. Scope"),
            _prose(70, "The Provider cleans the offices."),
            _prose(90, "2. Assignment"),
            _prose(110, "Neither party may assign this Agreement."),
        ],
    )
    (chunk,) = chunk_pages([page])
    assert chunk.section_title == "1. Scope; 2. Assignment"
    line = context_line(
        title="Cleaning Agreement",
        filename="c.pdf",
        document_type="contract",
        vendor_name="BrightClean",
        section_title=chunk.section_title,
        page_start=1,
        page_end=2,
    )
    assert line == (
        "Contract: Cleaning Agreement | vendor BrightClean | section 1. Scope; 2. Assignment"
        " | pages 1-2"
    )
    assert (
        context_line(
            title=None,
            filename="x.pdf",
            document_type="other",
            vendor_name=None,
            section_title=None,
            page_start=3,
            page_end=3,
        )
        == "Document: x.pdf | page 3"
    )
