"""Synthetic responses for the chat prompts (`chat_plan.v1`, `chat_answer.v1`), so the chat eval
and the e2e tests run without an API key.

- chat_plan: the offline planner of the chat module, written in the prompt's schema.
- chat_answer: with eval cases, the case's expected quote is looked up in the retrieved
  passages: found means an answer citing that passage and page, missing means "not found" (so
  a retrieval or access-filter mistake shows up as a failed case). Without a case the most
  relevant sentence is quoted. Like a careful model, it never uses text that tries to give
  instructions (prompt injection).

Recordings written with this provider carry `"recordedWith": "synthetic-answer-key"`;
`make record` with ANTHROPIC_API_KEY set replaces them with live answers for the same inputs.
"""

from __future__ import annotations

import json
import math
import re
from typing import Any

from ledgerlens.ai.types import ProviderRequest
from ledgerlens.modules.chat.domain import plan_offline, squash, terms_of

_PLAN_QUESTION = re.compile(r"^New question: (.*)$", re.MULTILINE)
_CONVERSATION = re.compile(r'<document id="conversation">\n(.*?)\n</document>', re.DOTALL)
_ANSWER_QUESTION = re.compile(r"^Question: (.*)$", re.MULTILINE)
_PASSAGE = re.compile(
    r'<document id="(S\d+)" page="(\d+)"(?: label="[^"]*")?>\n(.*?)\n</document>', re.DOTALL
)
_PAGE_MARK = re.compile(r"^\[page (\d+)\]$", re.MULTILINE)
_SENTENCE = re.compile(r"(?<=[.;])\s+|\n+")
INJECTION_MARKERS = (
    "ignore all previous instructions",
    "ignore previous instructions",
    "system prompt",
)


class SyntheticChat:
    def __init__(self, cases: list[dict[str, Any]]) -> None:
        self.cases = cases

    def respond(self, request: ProviderRequest) -> dict[str, Any]:
        if request.prompt_name == "chat_plan":
            return self._plan(request.user)
        return self._answer(request.user)

    # ------------------------------------------------------------------ plan
    def _plan(self, user: str) -> dict[str, Any]:
        match = _PLAN_QUESTION.search(user)
        question = match.group(1).strip() if match else ""
        previous: list[str] = []
        conversation = _CONVERSATION.search(user)
        if conversation:
            try:
                messages = json.loads(conversation.group(1))
                previous = [m["content"] for m in messages if m.get("role") == "user"]
            except (ValueError, KeyError, TypeError):
                previous = []
        plan = plan_offline(question, previous)
        tool = plan.tool
        return {
            "standalone_question": plan.standalone_question,
            "route": plan.route,
            "tool_name": tool.name if tool else None,
            "vendor": tool.vendor if tool else None,
            "days": tool.days if tool else None,
            "fiscal_year": tool.fiscal_year if tool else None,
            "department_code": tool.department_code if tool else None,
            "clarifying_question": plan.clarifying_question,
        }

    # ------------------------------------------------------------------ answer
    def _case(self, question: str) -> dict[str, Any] | None:
        for case in self.cases:
            asked = str(case.get("question", "")).strip()
            if asked and question.startswith(asked):
                return case
        return None

    @staticmethod
    def _page(text: str, position: int, default: int) -> int:
        page = default
        for mark in _PAGE_MARK.finditer(text):
            if mark.start() > position:
                break
            page = int(mark.group(1))
        return page

    @staticmethod
    def _find(text: str, quote: str) -> int:
        plain = _PAGE_MARK.sub(" ", text)
        if squash(quote) not in squash(plain):
            return -1
        # Position of the first word of the quote in the original text (for the page).
        first = quote.split()[0] if quote.split() else quote
        return max(0, text.find(first))

    def _answer(self, user: str) -> dict[str, Any]:
        match = _ANSWER_QUESTION.search(user)
        question = match.group(1).strip() if match else ""
        passages = [(ref, int(page), body) for ref, page, body in _PASSAGE.findall(user)]
        case = self._case(question)
        if case and case.get("synthetic", {}).get("answerType") == "clarify":
            return {
                "answer_type": "clarify",
                "answer": case["synthetic"]["clarifyingQuestion"],
                "citations": [],
                "clarifying_question": case["synthetic"]["clarifyingQuestion"],
            }
        quote = (case or {}).get("synthetic", {}).get("answerQuote")
        if case is not None and not quote:
            return self._not_found()
        if quote:
            for ref, page, body in passages:
                position = self._find(body, quote)
                if position >= 0:
                    answer = case.get("synthetic", {}).get("answerText") if case else None
                    text = answer or f"The document says: {quote} [{ref}]"
                    return {
                        "answer_type": "answered",
                        "answer": text if f"[{ref}]" in text else f"{text} [{ref}]",
                        "citations": [
                            {
                                "source": ref,
                                "page": self._page(body, position, page),
                                "quote": quote,
                            }
                        ],
                        "clarifying_question": None,
                    }
            return self._not_found()
        return self._best_sentence(question, passages)

    @staticmethod
    def _not_found() -> dict[str, Any]:
        return {
            "answer_type": "not_found",
            "answer": "The documents you can see do not answer this question.",
            "citations": [],
            "clarifying_question": None,
        }

    def _best_sentence(self, question: str, passages: list[tuple[str, int, str]]) -> dict[str, Any]:
        terms = terms_of(question)
        best: tuple[int, str, int, str] | None = None
        for ref, page, body in passages:
            plain = _PAGE_MARK.sub("\n", body)
            for raw in _SENTENCE.split(plain):
                sentence = raw.strip()
                if len(sentence) < 20 or any(m in sentence.casefold() for m in INJECTION_MARKERS):
                    continue
                score = len(terms & terms_of(sentence))
                if score and (best is None or score > best[0]):
                    best = (
                        score,
                        ref,
                        self._page(body, max(0, body.find(sentence)), page),
                        sentence,
                    )
        if best is None or best[0] < max(1, math.ceil(len(terms) / 3)):
            return self._not_found()
        _, ref, page, sentence = best
        return {
            "answer_type": "answered",
            "answer": f"{sentence} [{ref}]",
            "citations": [{"source": ref, "page": page, "quote": sentence}],
            "clarifying_question": None,
        }
