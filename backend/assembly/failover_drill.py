"""AA-1280 (S306) — the LLM failover drill of TripPlanner, an operator-only direct invoke of the assembly Lambda (the
red-team's pattern, ``assembly/redteam.py``): ``{"failover_drill": {...}}`` with no ``requestContext``, so API Gateway
never reaches it (handler._handle). The CIS drill (root ``tools/llm/aa1194_failover_drill.py``) switches connections
off in the CIS registry and cannot see TripPlanner's own gateway; the root driver ``tools/llm/aa1280_failover_drill.py``
runs this op next to the CIS and CRM drills so one report covers the three apps.

What it proves: TripPlanner still answers when the connection in front of its route refuses (acc3 refusing at account
level, the reason for the acc1 hop of AA-1280). The probe model is the first enabled text model of the planning chat's
route (``tp_plan_chat``, borrowed from ``tp_compose`` like the chat does). Its hops are the deployments
``llm_gateway.deployment_plan`` would try now, in order (connection shares and circuits included). Step k treats the
connections of hops 0..k-1 as switched off FOR THIS REQUEST ONLY (``drilled``: the request's own copy of the route,
those deployments marked off, the probe model alone) and expects hop k to answer: nothing shared is switched (no CIS registry write, no route change, nothing to restore), so the drill can
never leave TripPlanner or CIS degraded.

Payload (JSON): ``{"failover_drill": {"apply": false, "calls": 1, "stop_usd": 0.02}}``. DRY by default: readiness, the
hops, the steps and the worst-case estimate; no model call, no write. ``apply`` true needs ``stop_usd`` > 0 (the
operator states the budget, like the red-team); ``calls`` = requests per step, 1..``MAX_CALLS_PER_HOP``. Each request is
a tiny probe (``PROBE_SYSTEM`` / ``PROBE_USER``, ``PROBE_MAX_TOKENS``) on the drill stage ``adhoc_aa1280_drill_tp``;
every attempt (failed ones included) is one ``shared.llm_call_log`` row through ``llm_gateway.record`` (app
tripplanner, ``quality_signal`` ``aa1280`` = step, expected hop, switched-off connections). Before each request the run
stops when this invoke's billed spend plus the request's estimate would pass ``stop_usd``; the gateway's own caps (the
daily app cap, the connection shares) apply as for any call.

Verdict per request: ``pass`` the expected hop answered; ``refused`` every attempt on the expected hop was an access /
quota refusal, whether or not a later hop then answered in the same request (acc3 refusing and acc1 answering is the
case AA-1280 exists for; the next step drills past that hop); ``moved`` another hop answered after the expected hop
failed some other way or was never tried; ``fail`` nothing answered for another reason. The op answers ``ok`` when no
request failed or moved and the last step passed.

One usable hop (the others left out now: an open circuit after acc3's refusals, a used-up share, no credentials) is
not a blocker: the run drills that hop alone and the hops left out stay listed in ``not_drilled``, so the three-app
report still has TripPlanner's answer with the reason the earlier hops were skipped.

Every hop runs TripPlanner's US rule (``backend/shared/inference_geo``): a ``global.`` profile is called as its ``us.``
twin, so the drill also proves the US profiles answer on acc1.
"""
from __future__ import annotations

import dataclasses
import math
from typing import Any, Callable, Optional

from backend import config
from backend.aa_llm import pricing
from backend.assembly import plan_chat
from backend.shared import llm_gateway, settings, tenant

STAGE = "adhoc_aa1280_drill_tp"
OP_KEY = "failover_drill"
ENVIRONMENTS = ("dev", "test", "local", "")  # a paid self-assessment op: never in production
# The issue's probe size ("at most 5 calls per hop", the CIS drill's argument bound); the platform's spend limits are
# the gateway's caps and the operator's stated stop_usd.
MAX_CALLS_PER_HOP = 5  # technical-constant: argument bound of this operator-only op, not a platform threshold
DEFAULT_CALLS = 1
PROBE_SYSTEM = "You are a connectivity probe. Answer with one short word."  # invented, no catalog text
PROBE_USER = "Reply with the word ready."
PROBE_MAX_TOKENS = 64        # technical-constant: room for a one-word answer (a cut reply is a failed attempt)
CHARS_PER_TOKEN = 3          # technical-constant: estimate only (pessimistic for English)
REFUSED = "refused"


@dataclasses.dataclass(frozen=True)
class Step:
    index: int
    connection_key: str
    switch_off: tuple

    @property
    def label(self) -> str:
        return self.connection_key


@dataclasses.dataclass
class Spec:
    apply: bool
    calls: int
    stop_usd: Optional[float]


def parse_spec(raw: Any) -> Spec:
    """The payload under ``failover_drill``; ValueError on anything off."""
    raw = raw if isinstance(raw, dict) else {}
    calls = raw.get("calls", DEFAULT_CALLS)
    if isinstance(calls, bool) or not isinstance(calls, int) or not 1 <= calls <= MAX_CALLS_PER_HOP:
        raise ValueError(f"calls must be a whole number 1..{MAX_CALLS_PER_HOP}")
    stop = raw.get("stop_usd")
    stop_usd = float(stop) if stop not in (None, "") else None
    apply = raw.get("apply") is True
    if apply and (stop_usd is None or not stop_usd > 0):
        raise ValueError("apply needs stop_usd > 0 (the budget of this run)")
    return Spec(apply, calls, stop_usd)


# --- planning (pure) ------------------------------------------------------------------------------------------------

def probe_model(route: Any) -> Optional[Any]:
    """The first enabled text model of the route."""
    return next((m for m in route.models if m.enabled and m.api_style != "embed"), None)


def plan_steps(route: Any, model: Any) -> tuple[list, list]:
    """(steps, notes): one step per hop the gateway would try now; step k switches off hops 0..k-1."""
    plan = llm_gateway.deployment_plan(route, model)
    hops = list(dict.fromkeys(d.connection_key for d in plan.items))
    steps = [Step(k, key, tuple(hops[:k])) for k, key in enumerate(hops)]
    return steps, list(plan.notes)


def call_estimate(model: Any) -> float:
    """Worst case of one probe request on one hop, priced by the shared core (catalog, else its code table, else its
    high estimate; never 0)."""
    usage = pricing.Usage(input_tokens=math.ceil((len(PROBE_SYSTEM) + len(PROBE_USER)) / CHARS_PER_TOKEN),
                          output_tokens=PROBE_MAX_TOKENS)
    catalog = pricing.catalog_rates(model.price_in, model.price_out) if model.price_in is not None else None
    return round(pricing.quote(model.key, usage, catalog=catalog).cost_usd, 6)


def verdict(step: Step, answered: Optional[str], failed: list) -> str:
    """pass / refused / moved / fail of one request (module docstring). ``failed`` = the failed attempts only."""
    if answered == step.connection_key:
        return "pass"
    mine = [c for c in failed if c.account == step.connection_key]
    if mine and all(getattr(c, "status", None) == REFUSED for c in mine):
        return REFUSED
    return "fail" if answered is None else "moved"


def overall(rows: list) -> bool:
    """ok: no request failed or moved, and the last step answered."""
    if not rows:
        return False
    last = max(r["step"] for r in rows)
    return (all(r["verdict"] in ("pass", REFUSED) for r in rows)
            and any(r["verdict"] == "pass" for r in rows if r["step"] == last))


# --- the run --------------------------------------------------------------------------------------------------------

async def drill_route(conn: Any) -> Any:
    """The chat's own route (borrowed like the chat does), relabelled to the drill stage. Raises AiPaused."""
    route = await llm_gateway.load_route(conn, plan_chat.STAGE, borrow_from=plan_chat.LENDER_STAGE)
    return dataclasses.replace(route, stage=STAGE)


def _readiness(route: Any) -> dict:
    model = probe_model(route)
    if model is None:
        return {"model": None, "steps": [], "notes": ["the route has no enabled text model"], "per_call_usd": 0.0}
    steps, notes = plan_steps(route, model)
    return {"model": model, "steps": steps, "notes": notes, "per_call_usd": call_estimate(model)}


def _plan_out(r: dict, calls: int) -> dict:
    return {"model": r["model"].key if r["model"] else None,
            "hops": [s.connection_key for s in r["steps"]],
            "steps": [{"step": s.index, "switch_off": list(s.switch_off), "expect": s.label} for s in r["steps"]],
            "not_drilled": r["notes"], "per_call_usd": r["per_call_usd"],
            "bound_usd": round(r["per_call_usd"] * calls * len(r["steps"]), 6)}


def drilled(route: Any, model: Any, step: Step) -> Any:
    """The route of one step: the probe model alone, its deployments on the step's switched-off connections marked
    off (the request's own copy; nothing shared changes), so the gateway cannot fall over to another model."""
    deps = tuple(dataclasses.replace(d, connection_enabled=False) if d.connection_key in step.switch_off else d
                 for d in llm_gateway.model_deployments(model, route.account_route))
    return dataclasses.replace(route, models=(dataclasses.replace(model, deployments=deps),))


async def _blockers(conn: Any, r: dict) -> list:
    out = []
    if r["model"] is None or not r["steps"]:
        out.append("no hop to drill (" + "; ".join(r["notes"]) + ")")
    budget = await llm_gateway.budget_status(conn, STAGE)
    if budget.get("exhausted"):
        out.append(f"a spend cap or the spend read refuses ({budget.get('reason')})")
    return out


async def probe(conn: Any, route: Any, model: Any, step: Step, n: int, generate_text: Callable) -> dict:
    """One probe request of a step; every attempt is recorded."""
    failures: list = []
    answered, err = None, None
    try:
        _text, call = generate_text(drilled(route, model, step), PROBE_SYSTEM, PROBE_USER, PROBE_MAX_TOKENS,
                                    failures=failures)
        attempts, answered = failures + [call], call.account
    except llm_gateway.BedrockError as e:
        attempts, err = failures, getattr(e, "reason", None) or type(e).__name__
    signal = {"aa1280": {"step": step.index, "expected": step.label, "switched_off": list(step.switch_off),
                         "model": model.key}}
    for c in attempts:
        await llm_gateway.record(conn, c, signal)
    cost = llm_gateway.billed_totals(attempts)[0]
    return {"step": step.index, "n": n, "expected": step.label, "answered": answered,
            "verdict": verdict(step, answered, failures), "error": err,
            "attempts": [f"{c.account}:{c.status or 'ok'}" for c in attempts], "cost_usd": round(cost, 6)}


async def run(conn: Any, spec: Spec, generate_text: Callable = llm_gateway.generate_text) -> dict:
    """The op on a tenant-bound connection with the settings loaded (tests call this with fakes)."""
    try:
        route = await drill_route(conn)
    except llm_gateway.AiPaused as e:
        return {"status": 409, "error": "ai_paused", "reason": e.reason}
    r = _readiness(route)
    out = {"stage": STAGE, "app": llm_gateway.APP, "calls_per_step": spec.calls, **_plan_out(r, spec.calls),
           "blockers": await _blockers(conn, r)}
    if not spec.apply:
        return {"status": 200, "dry_run": True, **out}
    if out["blockers"] or out["bound_usd"] > spec.stop_usd:
        return {"status": 409, "error": "not_ready" if out["blockers"] else "over_budget", **out}
    rows: list = []
    spent, stopped = 0.0, None
    for step in r["steps"]:
        for n in range(1, spec.calls + 1):
            if spent + r["per_call_usd"] > spec.stop_usd:
                stopped = "budget"
                break
            rows.append(await probe(conn, route, r["model"], step, n, generate_text))
            spent += rows[-1]["cost_usd"]
    return {"status": 200, **out, "results": rows, "ok": overall(rows) and stopped is None, "stopped": stopped,
            "spent_usd": round(spent, 6)}


async def run_event(raw: Any, *, acquire: Optional[Callable[[], Any]] = None,
                    generate_text: Callable = llm_gateway.generate_text) -> dict:
    """The assembly Lambda's ``{"failover_drill": {...}}`` op (direct invoke only). 400 on a bad payload, 403 outside
    dev / test / local."""
    if config.ENVIRONMENT not in ENVIRONMENTS:
        return {"status": 403, "error": "failover_drill_not_here", "environment": config.ENVIRONMENT}
    try:
        spec = parse_spec(raw)
    except (ValueError, TypeError) as e:
        return {"status": 400, "error": str(e)[:200]}
    if acquire is None:
        from backend.shared.db import get_pool
        acquire = (await get_pool()).acquire
    async with acquire() as conn, tenant.bound(conn, config.DEFAULT_TENANT_ID, source=tenant.SOURCE_DEFAULT):
        await settings.refresh(conn)
        return await run(conn, spec, generate_text)
