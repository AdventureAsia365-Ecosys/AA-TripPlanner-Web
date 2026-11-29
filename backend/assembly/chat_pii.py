"""AA-1186 slice 1 — the fail-closed personal-data screen of the planning chat (stage ``tp_plan_chat``).

The planning chat is public and anonymous, and it needs no personal data: it plans with catalog facts only. Every
piece of traveller text (the message and each history turn the browser sends back) passes :func:`screen` before it
can reach a prompt. The screen has three outcomes:

* ``pass``     nothing personal was found; the text goes on (normalised).
* ``redacted`` personal data with a clean shape was found and replaced by a placeholder (``[email]``, ``[phone]``,
               ``[id_number]``, ``[passport]``, ``[card]``, ``[bank_account]``, ``[name]``, ``[dob]``, ``[secret]``,
               ``[jwt]``); the redacted text goes on.
* ``refused``  something that looks personal is left that a pattern cannot cut out cleanly (a long digit run of no
               known shape, spelled-out digits, an obfuscated e-mail address, a handle, a street address, an
               identity or secret keyword followed by a value, a profile link), or the screen itself failed. The
               turn makes NO model call and writes no ledger row: the traveller gets :data:`REFUSAL_REPLY`. A
               refused history turn is dropped from the prompt (the browser keeps what the traveller typed).

Vietnamese identifiers are covered on purpose (the planner serves Vietnamese agencies): mobile and landline numbers
with ``0`` / ``84`` / ``+84`` and any separators, CMND (9 digits) and CCCD (12 digits), passport numbers (one letter
and 7 digits), bank account numbers after "STK" / "số tài khoản", Vietnamese self-introductions ("tên tôi là ..."),
Vietnamese address words (số nhà, ngõ, ngách, hẻm, kiệt, đường ...) and spelled-out Vietnamese digits.

What is NOT treated as personal (a trip planner needs it): travel dates (12/03, 12/03/2027, 2027-03-12), year ranges,
day and people counts, times, and amounts of money with a currency (``30.000.000 VND``, ``$1,500``, ``5 triệu``).

Codes only leave this module (``Screen.classes``): never the matched text. The rules are a detection algorithm, kept
in step with the corpus ``backend/tests/fixtures/chat_pii_corpus.json`` (CI runs every case); they are not policy
values, so they are not admin settings. Over-refusing is the safe side: a refused traveller can retype without the
detail, a leaked identifier cannot be taken back.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Any, Callable, Optional

from backend.shared.scrub import scrub_text

PASS = "pass"
REDACTED = "redacted"
REFUSED = "refused"

REFUSAL_REPLY = (
    "For your privacy I cannot read messages with personal details such as phone numbers, e-mail addresses, "
    "ID, passport, card or bank numbers, social media handles or home addresses. Please send your question again "
    "without them; I only need the places, dates and kind of trip you have in mind."
)


@dataclass(frozen=True)
class Screen:
    action: str                 # PASS | REDACTED | REFUSED
    text: str                   # the text a prompt may carry ("" when refused)
    classes: tuple = ()         # what was redacted or why it was refused (codes only, sorted)

    @property
    def refused(self) -> bool:
        return self.action == REFUSED


# --- normalisation ------------------------------------------------------------------------------------------------


def normalise(text: Any) -> str:
    """NFKC (full-width digits and letters fold to ASCII), format characters (zero-width spaces and joiners, soft
    hyphens, bidi marks) removed, every Unicode decimal digit mapped to its ASCII digit, so no digit run can hide."""
    s = unicodedata.normalize("NFKC", str(text or ""))
    out = []
    for ch in s:
        if unicodedata.category(ch) == "Cf":
            continue
        if not ("0" <= ch <= "9"):
            d = unicodedata.decimal(ch, None)
            if d is not None:
                out.append(str(d))
                continue
        out.append(ch)
    return "".join(out).strip()


# --- redaction rules (a clean shape: cut out, the rest goes on) ------------------------------------------------------

_SEP = r"[\s.\-()]"     # separators people put inside a number


def _luhn(digits: str) -> bool:
    total, alt = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
        alt = not alt
    return total % 10 == 0


def _only_digits(s: str) -> str:
    return re.sub(r"\D", "", s)


_CARD = re.compile(r"(?<![\w+])(?<!\d[ .\-])\d(?:[ \-]?\d){12,18}(?!\w|[ .\-]\d)")
_IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,4})?\b")
# Vietnamese numbers: 0 / 84 / +84 (an optional "(0)"), then 9-10 more digits, any separators between them.
_VN_PHONE = re.compile(r"(?<![\w+])(?<!\d[ .\-])(?:\+?84|0)" + _SEP + r"*(?:\(0\)" + _SEP + r"*)?[1-9](?:" + _SEP
                       + r"?\d){7,9}(?!\d|[ .\-]\d)")
# CMND 9 digits, CCCD 12 digits (separators allowed); other lengths fall to the refusal rule below.
_ID_NUMBER = re.compile(r"(?<![\w+])(?<!\d[ .\-])(?:\d(?:[ .\-]?\d){11}|\d(?:[ .\-]?\d){8})(?!\w|[ .\-]\d)")
_PASSPORT = re.compile(r"\b[A-Z]\d{7,8}\b")
_PASSPORT_KEYWORD = re.compile(
    r"(?i)\b(passport|hộ chiếu|ho chieu)(?:\s+(?:number|no\.?|số|là|is))*\s*[:#]?\s*((?=(?:[A-Z]*\d){5})[A-Z0-9]{6,9})\b")
_BANK_KEYWORD = re.compile(
    r"(?i)\b(stk|số tài khoản|so tai khoan|tài khoản ngân hàng|bank account|account (?:number|no\.?)|acct)"
    r"(?:\s+(?:là|is|number|no\.?))*\s*[:#]?\s*(\d(?:[ .\-]?\d){5,19})(?!\d)")
_DOB = re.compile(
    r"(?i)\b(date of birth|born on|d\.?o\.?b\.?|ngày sinh|sinh ngày|sinh năm|năm sinh)\s*(?:là|is)?\s*[:\-]?\s*"
    r"(⟦[a-z]+⟧|\d{1,4}[/.\-]\d{1,2}(?:[/.\-]\d{1,4})?|\d{4})")
_NAME_INTRO = re.compile(
    r"(?i)\b(my name is|my name's|i am called|my full name is|"
    r"tên (?:tôi|mình|em|anh|chị|con|cháu|tớ) là|(?:tôi|mình|em|tớ) tên(?: là)?|họ tên(?: là)?|name\s*:)\s+"
    r"([^\W\d_][\w'’-]*(?:[ \t]+[^\W\d_][\w'’-]*){0,3})")
_NAME_STOP = frozenset({"and", "và", "but", "nhưng", "i", "we", "tôi", "mình", "chúng", "want", "muốn", "would", "from",
                        "đến", "là", "is", "on", "at", "in", "to", "for", "with", "by", "via", "qua", "ở", "từ", "số",
                        "please", "nhé", "ạ", "and", "or", "hoặc"})
_PASSWORD = re.compile(
    r"(?i)\b(password|passcode|mật khẩu|mat khau|mã otp|otp|mã pin|pin code|cvv|cvc|security code|mã bảo mật)"
    r"(?:\s+(?:is|là|of|của)(?:\s+(?:tôi|mình|em|my))?)?\s*[:=]?\s*(\S*\d\S*|\S{4,})")
_PASSWORD_WEAK = re.compile(r"(?i)\b(pin|mk)\s*(?:is|là|:|=)\s*\S+")


def _name_sub(m: re.Match) -> str:
    words = m.group(2).split()
    n = 0
    while n < len(words) and words[n].lower().strip("'’-") not in _NAME_STOP:
        n += 1
    if n == 0:
        return m.group(0)
    return " ".join([m.group(1), "[name]", *words[n:]])


Rule = tuple  # (class, regex, replacement: str | Callable[[re.Match], Optional[str]])


def _card_sub(m: re.Match) -> Optional[str]:
    return "[card]" if _luhn(_only_digits(m.group(0))) else None


def _keyword_value(placeholder: str) -> Callable[[re.Match], str]:
    def sub(m: re.Match) -> str:
        return m.group(0)[: m.start(2) - m.start(0)] + placeholder
    return sub


# Order matters: secrets, then the most specific number shapes, then the generic ones.
_REDACTIONS: tuple = (
    ("secret", _PASSWORD, _keyword_value("[secret]")),
    ("secret", _PASSWORD_WEAK, lambda m: m.group(1) + " [secret]"),
    ("dob", _DOB, _keyword_value("[dob]")),
    ("bank_account", _BANK_KEYWORD, _keyword_value("[bank_account]")),
    ("passport", _PASSPORT_KEYWORD, _keyword_value("[passport]")),
    ("card", _CARD, _card_sub),
    ("bank_account", _IBAN, "[bank_account]"),
    ("phone", _VN_PHONE, "[phone]"),
    ("id_number", _ID_NUMBER, "[id_number]"),
    ("passport", _PASSPORT, "[passport]"),
    ("name", _NAME_INTRO, _name_sub),
)


def _apply(rule: tuple, text: str) -> tuple:
    cls, rx, repl = rule
    hit = False

    def sub(m: re.Match) -> str:
        nonlocal hit
        out = repl if isinstance(repl, str) else repl(m)
        if out is None or out == m.group(0):
            return m.group(0)
        hit = True
        return out

    return rx.sub(sub, text), hit


# --- refusal rules (something personal is left that no pattern can cut out cleanly) ---------------------------------

# Masked before the digit-run check: travel dates, year ranges, money with a currency, placeholders.
_D = r"(?:0?[1-9]|[12]\d|3[01])"
_M = r"(?:0?[1-9]|1[0-2])"
_Y = r"(?:19|20)\d{2}"
_ALONE_L = r"(?<![\w/.\-])"            # nothing number-like glued on the left ...
_ALONE_R = r"(?![\w]|[/.\-]\d)"        # ... or on the right (a phone number is not a run of dates)
_DATE_FULL = re.compile(_ALONE_L + r"(?:" + _D + r"[/.\-]" + _M + r"[/.\-](?:" + _Y + r"|\d{2})|" + _Y + r"-" + _M + r"-"
                        + _D + r"|" + _M + r"/" + _D + r"/" + _Y + r")" + _ALONE_R)
_DATE_SHORT = re.compile(_ALONE_L + _D + r"[/.]" + _D + _ALONE_R)
_YEAR_RANGE = re.compile(_ALONE_L + _Y + r"\s*[-–/]\s*" + _Y + _ALONE_R)
_AMOUNT = r"[1-9]\d{0,2}(?:[.,\s]\d{3})*(?:[.,]\d{1,2})?|[1-9]\d{0,8}"
_RANGE_TO = r"\s*(?:[-–]|to|đến)\s*"
_CURRENCY = r"(?:[$€£¥₫]|\b(?:usd|vnd|vnđ|eur)\b)"
# A money match never starts or ends next to another digit (one separator away counts as next to): it could
# otherwise take the last group of a phone number as an amount ("091 234 5678 dong hoi") and hide it from the number
# rules. A range ("1500-2000 USD", "$1,000 - $2,000") is one match, so its first amount is not a loose digit run.
_MONEY = re.compile(
    r"(?i)" + _CURRENCY + r"\s*(?P<a1>" + _AMOUNT + r")(?:" + _RANGE_TO + r"(?:" + _CURRENCY + r"\s*)?(?P<a2>"
    + _AMOUNT + r"))?(?!\d|[.,\-]\d| \d{2})"
    r"|(?<![\d.,])(?<!\d[ .\-])(?P<a3>" + _AMOUNT + r")(?:" + _RANGE_TO + r"(?P<a4>" + _AMOUNT + r"))?"
    r"\s*(?:[$€£¥₫]|đ\b|(?:usd|vnd|vnđ|eur|dollars?|đồng|dong|triệu|trieu|tr|k|nghìn|ngàn|million|m|bn|tỷ|ty)\b)")
# The most digits one amount may hold and still be money (a 1.500.000.000 VND budget has 10). A longer amount is
# left to the number rules: with space or dot groups a phone number ("84 912 345 678 k", 11 digits) has the shape of
# an amount. This is part of the detection algorithm (like the corpus), not a policy value.
_MONEY_MAX_DIGITS = 10  # technical-constant: longest amount read as money; 11+ digits is a phone or id shape, never a budget


def _is_money(m: re.Match) -> bool:
    """A _MONEY match is set aside as money only when no amount in it is long enough to be a phone number."""
    amounts = [m.group(g) for g in ("a1", "a2", "a3", "a4") if m.group(g)]
    return all(len(_only_digits(a)) <= _MONEY_MAX_DIGITS for a in amounts)
_PLACEHOLDER = re.compile(r"\[[a-z_]+\]")
_DIGIT_RUN = re.compile(r"\d(?:[\s().\-/_]*\d){6,}")

_DIGIT_WORDS_EN = "zero|oh|one|two|three|four|five|six|seven|eight|nine"
_DIGIT_WORDS_VI = "không|khong|một|mot|mốt|hai|ba|bốn|bon|tư|năm|nam|lăm|sáu|sau|bảy|bay|tám|tam|chín|chin|linh|lẻ"
_SPELLED = re.compile(
    r"(?i)(?<!\w)(?:(?:" + _DIGIT_WORDS_EN + "|" + _DIGIT_WORDS_VI + r"|\d)(?:[\s,.\-]+|$)){7,}")
# The local part and each domain label are bounded (64 and 63 characters, the e-mail limits): unbounded, the regex
# retries every start inside a long "a.a.a..." run and the screen turns quadratic on long input.
_OBFUSCATED_EMAIL = re.compile(
    r"(?i)\b[\w.+-]{1,64}\s*[(\[{<]?\s*(?:at|@|a còng|còng|a móc)\s*[)\]}>]?\s*[\w-]{1,63}\s*[(\[{<]?\s*"
    r"(?:dot|chấm|cham)\s*[)\]}>]?\s*[a-z]{2,63}\b")
_SPACED_EMAIL = re.compile(
    r"(?i)[\w.+-]{1,64}\s*@\s*[\w-]{1,63}(?:\s*\.\s*[\w-]{1,63})*\s*\.\s*[a-z]{2,63}\b")
_HANDLE = re.compile(r"(?<![\w\[])@[A-Za-z0-9_.]{2,}")
_SOCIAL = re.compile(
    r"(?i)\b(?:zalo|whatsapp|whats app|telegram|viber|wechat|line id|facebook|fb|instagram|insta|ig|skype|tiktok|"
    r"messenger|kakaotalk|kakao|signal)\b(?:\s+(?:id|account|nick|của (?:tôi|mình|em)|is|là|me))*\s*[:=\-]?\s*"
    r"(?=[\w.@]{4,})[\w@]*(?:\d|_|@|\.\w)[\w.@]*")
_PROFILE_LINK = re.compile(
    r"(?i)\b(?:(?:www\.|m\.)?(?:facebook\.com|fb\.com|fb\.me|instagram\.com|zalo\.me|wa\.me|t\.me|tiktok\.com|"
    r"linkedin\.com/in|x\.com|twitter\.com))/\S+")
_ID_KEYWORD = re.compile(
    r"(?i)\b(?:passport|hộ chiếu|ho chieu|cccd|cmnd|căn cước|can cuoc|chứng minh|chung minh|id card|id number|id no|"
    r"national id|identity card|số định danh|mã số thuế|tax code|tax id|ssn|social security|driver'?s licen[cs]e|"
    r"bằng lái|visa number|số visa|số thẻ|card number|credit card|thẻ tín dụng|số tài khoản|stk|bank account)\b"
    r"\W{0,6}(?:[^\W\d_]+\W+){0,3}?(?=(?:[A-Za-z\-]*\d){5})[A-Za-z0-9\-]{5,}")
_SECRET_KEYWORD = re.compile(
    r"(?i)\b(?:password|passcode|mật khẩu|mat khau|cvv|cvc|otp)\b\s*(?:is|là|:|=)\s*(?!\[secret\])\S")
_ADDRESS = (
    re.compile(r"(?i)\b(?:số nhà|so nha|địa chỉ nhà|dia chi nha|địa chỉ (?:của )?(?:tôi|mình|em|nhà)|"
               r"nhà (?:tôi|mình|em) ở|my (?:home |house |street |postal )?address|our (?:home |house )?address)\b"),
    re.compile(r"(?i)\b(?:ngõ|ngo|ngách|ngach|hẻm|hem|kiệt|kiet)\s+\d{1,4}"),
    re.compile(r"(?i)\b\d{1,5}[a-z]?(?:/\d{1,4})*\s+(?:đường|duong|phố|pho)\s+[^\W\d_]"),
    re.compile(r"\b\d{1,5}[A-Za-z]?\s+(?:[A-Z][\w'’-]*\s+){1,3}(?:Street|St|Road|Rd|Avenue|Ave|Lane|Ln|Boulevard|Blvd|"
               r"Drive|Dr|Way|Close|Crescent)\b\.?"),
)


def _mask_safe(text: str) -> str:
    for rx in (_PLACEHOLDER, _MONEY, _DATE_FULL, _YEAR_RANGE, _DATE_SHORT):
        text = rx.sub(lambda m, rx=rx: " ‹ok› " if rx is not _MONEY or _is_money(m) else m.group(0), text)
    return text


# (code, check on (text, masked text)); masked = placeholders, dates and money with a currency set aside.
_REFUSALS: tuple = (
    ("long_number", lambda t, m: _DIGIT_RUN.search(m)),
    ("spelled_number", lambda t, m: _SPELLED.search(t)),
    ("obfuscated_email", lambda t, m: _OBFUSCATED_EMAIL.search(t) or _SPACED_EMAIL.search(t)),
    ("handle", lambda t, m: _HANDLE.search(t)),
    ("social_account", lambda t, m: _SOCIAL.search(t) or _PROFILE_LINK.search(t)),
    ("identity_value", lambda t, m: _ID_KEYWORD.search(m)),
    ("secret_value", lambda t, m: _SECRET_KEYWORD.search(t)),
    ("address", lambda t, m: any(rx.search(t) for rx in _ADDRESS)),
)


def _refusals(text: str) -> list:
    masked = _mask_safe(text)
    return [code for code, check in _REFUSALS if check(text, masked)]


# UUIDs, travel dates, year ranges and money with a currency are set aside before the number rules run (a "30.000.000 VND"
# budget is not a CMND, a "12-03-2027" date is not a phone number) and put back in the text that goes on. The tag holds
# no digit, so it can neither join nor break a digit run.
# A UUID (a component id a traveller pastes from the planner) is no personal data either.
_UUID = re.compile(r"(?i)\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b")
_PROTECT = (_UUID, _MONEY, _DATE_FULL, _YEAR_RANGE)
_TAG = re.compile(r"⟦([a-z]+)⟧")


def _tag(i: int) -> str:
    out = ""
    while True:
        i, r = divmod(i, 26)
        out = chr(97 + r) + out
        if i == 0:
            return f"⟦{out}⟧"
        i -= 1


def _untag(name: str) -> int:
    i = 0
    for ch in name:
        i = i * 26 + (ord(ch) - 96)
    return i - 1


def _protect(text: str) -> tuple:
    kept: list = []

    def sub(m: re.Match) -> str:
        if m.re is _MONEY and not _is_money(m):
            return m.group(0)
        kept.append(m.group(0))
        return _tag(len(kept) - 1)

    for rx in _PROTECT:
        text = rx.sub(sub, text)
    return text, kept


def _restore(text: str, kept: list) -> str:
    return _TAG.sub(lambda m: kept[_untag(m.group(1))], text)


# --- the screen ---------------------------------------------------------------------------------------------------


def _screen(text: Any) -> Screen:
    s = normalise(text)
    if not s:
        return Screen(PASS, "")
    redacted: set = set()
    before = s
    s = scrub_text(s)               # JWTs, Bearer tokens, key-like parameters, e-mail addresses, "+" phone numbers
    if s != before:
        for code, mark in (("jwt", "[jwt]"), ("secret", "[Filtered]"), ("secret", "=***"), ("email", "[email]"),
                           ("phone", "[phone]")):
            if mark in s and mark not in before:
                redacted.add(code)
        s = s.replace("[Filtered]", "[secret]").replace("=***", "=[secret]")
    s, kept = _protect(s)
    for rule in _REDACTIONS:
        s, hit = _apply(rule, s)
        if hit:
            redacted.add(rule[0])
    reasons = _refusals(s)
    if reasons:
        return Screen(REFUSED, "", tuple(sorted(set(reasons))))
    s = _restore(s, kept)
    if redacted:
        return Screen(REDACTED, s, tuple(sorted(redacted)))
    return Screen(PASS, s)


def screen(text: Any) -> Screen:
    """The verdict on one piece of traveller text. Fails closed: any error refuses (class ``scrub_error``)."""
    try:
        return _screen(text)
    except Exception:  # noqa: BLE001 — a defect in a rule must never let raw text through
        return Screen(REFUSED, "", ("scrub_error",))
