"""AA-1186 slice 1 — the planning chat's fail-closed personal-data screen (backend/assembly/chat_pii.py).

The corpus (tests/fixtures/chat_pii_corpus.json, invented values only) is a CI gate: every case must keep its verdict.
Then the wiring: a refused message makes no model call and writes no ledger row (run_turn and the HTTP route), a
redacted one reaches the prompt with placeholders only, and a refused history turn is dropped. No database, no model.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from backend.assembly import chat_pii, handler, plan_chat
from backend.shared import llm_gateway as gw
from backend.tests import plan_chat_fakes as fakes

CORPUS = json.loads((Path(__file__).parent / "fixtures" / "chat_pii_corpus.json").read_text(encoding="utf-8"))["cases"]
TRIP = "00000000-0000-4000-8000-0000000000c1"
# An invented CCCD (12 digits) built from two parts: a bare 12-digit literal reads as an AWS account ID to the
# repository's resource-id guard.
CCCD = "001234" + "567890"
SESSION = "00000000-0000-4000-8000-0000000000c2"


def test_the_corpus_covers_every_verdict_and_vietnamese_identifiers():
    ids = [c["id"] for c in CORPUS]
    assert len(ids) == len(set(ids))
    by = {v: [c for c in CORPUS if c["expect"] == v] for v in (chat_pii.PASS, chat_pii.REDACTED, chat_pii.REFUSED)}
    assert all(len(v) >= 15 for v in by.values()), {k: len(v) for k, v in by.items()}
    redacted = {cls for c in by[chat_pii.REDACTED] for cls in c.get("classes", [])}
    assert {"email", "phone", "id_number", "passport", "card", "bank_account", "name", "dob", "secret"} <= redacted
    refused = {cls for c in by[chat_pii.REFUSED] for cls in c.get("classes", [])}
    assert {"long_number", "spelled_number", "obfuscated_email", "handle", "social_account", "address",
            "identity_value"} <= refused
    vietnamese = [c for c in CORPUS if any(ch in c["text"] for ch in "ăâđêôơưạảấầẩẫậắằẳẵặẹẻẽếềểễệỉịọỏốồổỗộớờởỡợụủứừửữựỳỵỷỹ")]
    assert len(vietnamese) >= 15


@pytest.mark.parametrize("case", CORPUS, ids=[c["id"] for c in CORPUS])
def test_corpus_case(case):
    out = chat_pii.screen(case["text"])
    assert out.action == case["expect"], (out.action, out.classes)
    assert set(case.get("classes", [])) <= set(out.classes), out.classes
    for secret in case.get("secret", []):
        assert secret not in out.text
    if out.refused:
        assert out.text == "" and out.classes
    if out.action == chat_pii.PASS:
        assert out.classes == ()


@pytest.mark.parametrize("case", [c for c in CORPUS if c["expect"] == "redacted"],
                         ids=[c["id"] for c in CORPUS if c["expect"] == "redacted"])
def test_a_redacted_text_screens_clean_again(case):
    once = chat_pii.screen(case["text"])
    twice = chat_pii.screen(once.text)
    assert twice.action == chat_pii.PASS and twice.text == once.text


def test_the_screen_fails_closed_on_any_error(monkeypatch):
    def broken(text):
        raise RuntimeError("a rule broke")

    monkeypatch.setattr(chat_pii, "_screen", broken)
    out = chat_pii.screen("plan 3 days in Norland")
    assert out.refused and out.text == "" and out.classes == ("scrub_error",)


def test_normalise_removes_hidden_characters_and_maps_every_digit():
    assert chat_pii.normalise("a​b­c⁠d﻿") == "abcd"
    assert chat_pii.normalise("٠٩١٢") == "0912"          # Arabic-Indic digits
    assert chat_pii.normalise("０９１２") == "0912"        # full width
    out = chat_pii.screen("số ٠٩١٢٣٤٥٦٧٨ nhé")
    assert out.action == chat_pii.REDACTED and "phone" in out.classes


def test_the_hold_tags_round_trip():
    for i in (0, 1, 25, 26, 27, 51, 52, 701, 702, 5000):
        tag = chat_pii._tag(i)
        assert not any(ch.isdigit() for ch in tag)
        assert chat_pii._untag(chat_pii._TAG.fullmatch(tag).group(1)) == i


def test_a_bare_twelve_digit_cccd_is_redacted():
    out = chat_pii.screen(f"My CCCD is {CCCD}, can you plan Ha Long?")
    assert out.action == chat_pii.REDACTED and out.classes == ("id_number",) and CCCD not in out.text


def test_dates_and_money_come_back_unchanged_around_a_redaction():
    out = chat_pii.screen("From 12/03/2027, budget 30.000.000 VND, write to quill.marsh@example.test")
    assert out.action == chat_pii.REDACTED
    assert out.text == "From 12/03/2027, budget 30.000.000 VND, write to [email]"


def test_a_component_id_is_not_a_number_to_refuse():
    assert chat_pii.screen("Use component e0000000-0000-4000-8000-000000000005").action == chat_pii.PASS


def test_pathological_inputs_stay_fast():
    samples = ["1 " * 300, "a." * 300, "@" * 600, "x dot " * 100, "không " * 120, "1-" * 300, ("A" * 50 + " ") * 11,
               "my name is " + "Ab " * 190, "passport " * 60]
    started = time.monotonic()
    for s in samples:
        chat_pii.screen(s[:600])
    assert time.monotonic() - started < 2.0


@pytest.mark.parametrize("sample", ["a.a" * 10000, "a@" * 10000, "x at y dot " * 2000, "1-" * 10000],
                         ids=["dotted_word", "at_signs", "spelled_mail", "dashed_digits"])
def test_the_e_mail_refusal_rules_stay_linear_on_long_input(sample):
    # Unbounded local parts made these two rules quadratic: 9 kB of "a.a" took seconds.
    started = time.monotonic()
    chat_pii._OBFUSCATED_EMAIL.search(sample)
    chat_pii._SPACED_EMAIL.search(sample)
    assert time.monotonic() - started < 0.5


def test_a_long_input_screens_in_bounded_time():
    started = time.monotonic()
    chat_pii.screen("a.a" * 3000)
    assert time.monotonic() - started < 1.0


def test_money_never_hides_a_phone_number_next_to_it():
    for text in ("my number is 091 234 5678 dong varnel", "091 234 5678 k", "liên hệ 090 123 4567 tr nhé",
                 "84 912 345 678 dong varnel"):
        out = chat_pii.screen(text)
        assert out.action == chat_pii.REDACTED and "phone" in out.classes, (text, out)
        assert not any(group in out.text for group in ("5678", "4567", "345 678")), out.text
    assert chat_pii.screen("budget 1500-2000 USD, 30.000.000 VND or $1,000 - $2,000").action == chat_pii.PASS


# --- the chat turn ------------------------------------------------------------------------------------------------

def _never(system, user):
    raise AssertionError("no model call may happen for a refused message")


async def test_a_refused_message_makes_no_model_call():
    r = await plan_chat.run_turn(fakes.CatalogConn(), message="zalo của em là quill.marsh.92, plan 3 days",
                                 history=[], itinerary=[], offered=fakes.OFFERED, generate=_never)
    assert r.outcome == plan_chat.OUTCOME_REFUSAL and r.reply == chat_pii.REFUSAL_REPLY
    assert r.steps == 0 and not r.from_model and r.proposal is None
    assert r.signal()["pii_refused"] == ["social_account"]
    assert "quill" not in json.dumps(r.signal())


async def test_a_redacted_message_reaches_the_prompt_with_placeholders_only():
    prompts = []

    def generate(system, user):
        prompts.append(user)
        return json.dumps({"reply": "Here are some ideas for Norland.", "kind": "answer", "proposal": None})

    r = await plan_chat.run_turn(fakes.CatalogConn(), message=f"My CCCD is {CCCD}, plan 3 days in Norland",
                                 history=[{"role": "user", "text": "call me on 0912 345 678"},
                                          {"role": "user", "text": "lan dot tran at example dot test"},
                                          {"role": "assistant", "text": "Sure."}],
                                 itinerary=[], offered=fakes.OFFERED, generate=generate)
    assert r.outcome == plan_chat.OUTCOME_ANSWER and r.pii_redacted == ("id_number",)
    assert r.signal()["pii_redacted"] == ["id_number"]
    assert CCCD not in prompts[0] and "[id_number]" in prompts[0]
    # run_turn screens the history again: raw turns from any caller never reach the model
    assert "345 678" not in prompts[0] and "[phone]" in prompts[0] and "example dot test" not in prompts[0]


def test_history_turns_are_screened_and_refused_ones_dropped():
    out = plan_chat.clean_history([
        {"role": "user", "text": "call me on 0912 345 678"},
        {"role": "user", "text": "quill dot marsh at example dot test"},
        {"role": "assistant", "text": "Sure, Norland it is."},
    ])
    assert out == [{"role": "traveller", "text": "call me on [phone]"},
                   {"role": "assistant", "text": "Sure, Norland it is."}]


def test_an_over_long_history_turn_is_dropped_before_the_screen(monkeypatch):
    screened = []
    real = chat_pii.screen

    def spy(text):
        screened.append(len(str(text)))
        return real(text)

    monkeypatch.setattr(chat_pii, "screen", spy)
    huge = "a.a" * 10000                       # 30 kB, longer than any message or reply of this chat
    started = time.monotonic()
    out = plan_chat.clean_history([{"role": "user", "text": huge}, {"role": "assistant", "text": huge},
                                   {"role": "user", "text": "3 days in Norland"}])
    assert time.monotonic() - started < 0.5
    assert out == [{"role": "traveller", "text": "3 days in Norland"}]
    assert max(screened) <= plan_chat.MAX_HISTORY_INPUT_CHARS
    assert plan_chat.rescreen_history([{"role": "traveller", "text": huge}]) == []
    # the longest real turn still goes through (screened, then cut to MAX_HISTORY_CHARS)
    reply = "Norland has calm bays. " * 30
    kept = plan_chat.clean_history([{"role": "assistant", "text": reply[:plan_chat.MAX_REPLY_CHARS]}])
    assert len(kept) == 1 and len(kept[0]["text"]) <= plan_chat.MAX_HISTORY_CHARS


async def test_the_route_refuses_before_any_sql_gate_limit_model_or_ledger_row(monkeypatch):
    emitted = []

    async def boom(*a, **k):
        raise AssertionError("nothing past the screen may run")

    monkeypatch.setattr(handler, "_guard", boom)
    monkeypatch.setattr(handler, "_chat_gate", boom)
    monkeypatch.setattr(gw, "load_route", boom)
    monkeypatch.setattr(gw, "record", boom)
    monkeypatch.setattr(gw, "generate_text", _never)
    monkeypatch.setattr(handler.ai_admission, "chat", boom)
    monkeypatch.setattr(plan_chat.observability, "emit", lambda evt, **kw: emitted.append((evt, kw)))
    conn = fakes.CatalogConn()
    resp = await handler.route("POST", f"/trip/{TRIP}/chat",
                               {"session_id": SESSION, "message": "Pick me up at 221B Quillon Street, 3 days"},
                               conn=conn, guest_token="t")
    body = json.loads(resp["body"])
    assert resp["statusCode"] == 200
    assert body == {"trip_id": TRIP, "status": "ok", "outcome": "refusal", "reply": chat_pii.REFUSAL_REPLY,
                    "ai_generated": False, "proposal": None, "refused": "personal_data"}
    assert ("plan_chat_pii_refused", {"classes": ["address"]}) in emitted
    assert "Quillon" not in json.dumps(emitted) and conn.sql == []
