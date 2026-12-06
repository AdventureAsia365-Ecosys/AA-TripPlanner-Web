"""AA-1280 (S306): TripPlanner resilient to provider refusals.

1. The acc1 hop: a deployment on an assume_role connection that names BEDROCK_ACCT_PAYER (the CIS connection `acc1`,
   migration 406) is callable when the Lambda env carries that account, with the _PAYER role and ExternalId; when acc3
   refuses, the route answers from it. Without the env it is left out before any attempt.
2. The connection share stops calls: every deployment left out by TripPlanner's share (over it, or unreadable: fail
   closed) and nothing attempted -> AiPaused('connection_cap'); the default of the switch is on.
3. The failover drill op (assembly/failover_drill.py): dry run plans the hops without a call; apply drills each hop with
   the earlier ones switched off for the request only, records every attempt and reports a verdict per request (a
   refusing hop is 'refused' even when a later hop answered in the same request; one usable hop is drilled alone).
4. The US rule (shared/inference_geo.py, root ADR 0009 decision 10): TripPlanner text calls the us. twin of a global.
   profile, never another geography; embedding deployments pass unchanged.
Fakes only (no AWS, no DB); invented account ids, model, connection and wire names."""
from __future__ import annotations

import dataclasses
from contextlib import asynccontextmanager

import pytest

from backend import config
from backend.assembly import failover_drill as fd
from backend.assembly import handler
from backend.shared import connection_share as cs
from backend.shared import inference_geo as geo
from backend.shared import llm_gateway as gw
from backend.shared import settings
from backend.tests.test_llm_gateway_deployments import DENIED, Stub, StubSts, _setup  # noqa: F401 — autouse setup

PRIMARY_ID, PAYER_ID = "111111111111", "333333333333"


@pytest.fixture(autouse=True)
def _payer(monkeypatch):
    monkeypatch.setattr(config, "BEDROCK_ACCT_PAYER", PAYER_ID)
    monkeypatch.setattr(config, "BEDROCK_ROLE_NAME_PAYER", "ZzPayerInvoker")
    monkeypatch.setattr(config, "BEDROCK_EXTERNAL_ID_PAYER", "zz-payer-external")


def sat(key: str, env: str, prio: int) -> gw.Deployment:
    return gw.Deployment(key, f"wire.{key}", prio, kind="bedrock", auth_mode="assume_role", account_id_env=env,
                         data_scope="aws_only")


def sonnet(*deps) -> gw.Model:
    return gw.Model("zz-sonnet", "anthropic", "anthropic_native", {}, 3.0, 15.0, deployments=deps)


def chat_route(model) -> gw.Route:
    return gw.Route("tp_compose", "writer", (model,), None)


MODEL = sonnet(sat("zz-acc3", gw.SATELLITE_ACCOUNT_ENV, 10), sat("zz-acc1", gw.PAYER_ACCOUNT_ENV, 90))


def by_account(stubs: dict, seen: list):
    """STS records every AssumeRole; the runtime client is the stub of the account the creds came from."""
    last: dict = {}

    class Sts(StubSts):
        def assume_role(self, **kwargs):
            seen.append(kwargs)
            last["account"] = kwargs["RoleArn"].split(":")[4]
            return super().assume_role(**kwargs)

    def make(service, *, creds=None, region=None):
        if service == "sts":
            return Sts([])
        return stubs[last["account"]]

    return make


# --- 1. the acc1 hop ------------------------------------------------------------------------------------------------

def test_acc1_answers_when_acc3_refuses():
    acc3, acc1, seen, failures = Stub(DENIED), Stub(), [], []
    text, call = gw.generate_text(chat_route(MODEL), "s", "u", 100,
                                  client_factory=by_account({PRIMARY_ID: acc3, PAYER_ID: acc1}, seen),
                                  failures=failures)
    assert text and call.account == "zz-acc1" and acc1.calls == ["wire.zz-acc1"]
    assert [f.account for f in failures] == ["zz-acc3"] and failures[0].status == "refused"
    assert seen[1]["RoleArn"] == f"arn:aws:iam::{PAYER_ID}:role/ZzPayerInvoker"
    assert seen[1]["ExternalId"] == "zz-payer-external"
    assert seen[0]["RoleArn"].split(":")[4] == PRIMARY_ID


def test_acc1_is_left_out_when_the_lambda_has_no_payer_account(monkeypatch):
    monkeypatch.setattr(config, "BEDROCK_ACCT_PAYER", "")
    plan = gw.deployment_plan(chat_route(MODEL), MODEL)
    assert [d.connection_key for d in plan.items] == ["zz-acc3"]
    assert any("BEDROCK_ACCT_PAYER is unset" in n for n in plan.notes)


def test_another_account_env_is_still_never_called():
    other = sonnet(sat("zz-other", "BEDROCK_ACCT_SOMEWHERE", 5))
    plan = gw.deployment_plan(chat_route(other), other)
    assert plan.items == [] and "no TripPlanner credentials" in plan.notes[0]


# --- 2. connection caps stop calls ----------------------------------------------------------------------------------

@pytest.fixture
def enforce(monkeypatch):
    values = {settings.CONNECTION_SHARE_ENFORCE: True, settings.SPEND_ENVIRONMENT: "dev"}
    monkeypatch.setattr(settings, "get", lambda key, tenant_id=None: values[key])
    return values


def _share(key: str, stops: bool) -> dict:
    return {"connection_key": key, "share_usd": 5.0, "in_cis_pool": False, "month_spent_usd": 5.0 if stops else 1.0,
            "cis_pool_spent_usd": 0.0, "hard_stop": True, "over_cap": stops, "stops": stops}


async def _load(monkeypatch, rows=None, error=None):
    async def fetch(db):
        if error is not None:
            raise error
        return rows

    monkeypatch.setattr(cs, "_fetch", fetch)
    await cs.refresh(object(), now=100.0)


async def test_over_share_on_every_hop_stops_the_call_before_any_attempt(monkeypatch, enforce):
    await _load(monkeypatch, [_share("zz-acc3", True), _share("zz-acc1", True)])
    acc = Stub()
    with pytest.raises(gw.AiPaused) as e:
        gw.generate_text(chat_route(MODEL), "s", "u", 100, client_factory=by_account({PRIMARY_ID: acc, PAYER_ID: acc},
                                                                                       []))
    assert e.value.reason == gw.CONNECTION_CAP and acc.calls == []


async def test_over_share_on_one_hop_moves_to_the_next(monkeypatch, enforce):
    await _load(monkeypatch, [_share("zz-acc3", True), _share("zz-acc1", False)])
    acc1 = Stub()
    _text, call = gw.generate_text(chat_route(MODEL), "s", "u", 100,
                                   client_factory=by_account({PRIMARY_ID: Stub(), PAYER_ID: acc1}, []))
    assert call.account == "zz-acc1" and call.fallback_used is False


async def test_an_unreadable_share_fails_closed(monkeypatch, enforce):
    await _load(monkeypatch, error=RuntimeError("connection reset"))
    plan = gw.deployment_plan(chat_route(MODEL), MODEL)
    assert plan.items == [] and plan.cap_skips == ["zz-acc3", "zz-acc1"]
    assert all("cannot be read (fail closed)" in n for n in plan.notes)
    with pytest.raises(gw.AiPaused):
        gw.generate_text(chat_route(MODEL), "s", "u", 100, client_factory=by_account({}, []))


async def test_prod_rules_only_log(monkeypatch, enforce):
    enforce[settings.SPEND_ENVIRONMENT] = "prod"
    await _load(monkeypatch, error=RuntimeError("connection reset"))
    assert [d.connection_key for d in gw.deployment_plan(chat_route(MODEL), MODEL).items] == ["zz-acc3", "zz-acc1"]


def test_the_switch_defaults_on():
    assert config.TP_CONNECTION_SHARE_ENFORCE is True
    assert settings.SETTINGS[settings.CONNECTION_SHARE_ENFORCE].fallback() is True


# --- 3. the failover drill op ---------------------------------------------------------------------------------------

class Conn:
    async def fetchrow(self, *_a, **_k):
        return {"spent": 0.0}


class FakeGateway:
    """generate_text stand-in: answers from the first hop not switched off, unless that hop is in ``refuse`` (an access
    refusal) or ``broken`` (another error)."""

    def __init__(self, refuse=(), cost=0.0004, broken=()):
        self.refuse, self.broken, self.cost, self.calls = set(refuse), set(broken), cost, []

    def __call__(self, route, system, user, max_tokens, *, failures=None):
        model = route.models[0]
        assert len(route.models) == 1 and route.stage == fd.STAGE
        self.calls.append(sorted(d.connection_key for d in model.deployments if not d.connection_enabled))
        for d in gw.deployment_plan(route, model).items:
            if d.connection_key in self.refuse | self.broken:
                error = DENIED if d.connection_key in self.refuse else "simulated failure"
                failures.append(gw._failed(route, model, d, 0, error))  # noqa: SLF001
                continue
            return "ready", gw.Call(route.stage, route.role, model.key, d.connection_key, 30, 2, self.cost, False,
                                    stop_reason="end_turn")
        raise gw.BedrockError("All models failed")


@pytest.fixture
def drill_env(monkeypatch):
    recorded, budget = [], {"exhausted": False}

    async def load_route(db, stage, *, borrow_from=None):
        assert (stage, borrow_from) == ("tp_plan_chat", "tp_compose")
        return gw.Route("tp_plan_chat", "writer", (MODEL,), None)

    async def budget_status(db, stage=None):
        return dict(budget)

    async def record(db, call, signal, *, tenant_id=None):
        recorded.append((call, signal))

    monkeypatch.setattr(gw, "load_route", load_route)
    monkeypatch.setattr(gw, "budget_status", budget_status)
    monkeypatch.setattr(gw, "record", record)
    return recorded, budget


@pytest.mark.parametrize("raw,error", [
    ({"apply": True}, "stop_usd"), ({"apply": True, "stop_usd": 0}, "stop_usd"), ({"calls": 0}, "calls"),
    ({"calls": 6}, "calls"), ({"calls": "2"}, "calls"), ({"calls": True}, "calls")])
def test_parse_spec_refuses(raw, error):
    with pytest.raises(ValueError, match=error):
        fd.parse_spec(raw)


async def test_dry_run_plans_every_hop_without_a_call(drill_env):
    recorded, _ = drill_env
    gate = FakeGateway()
    out = await fd.run(Conn(), fd.parse_spec({"calls": 2}), gate)
    assert out["status"] == 200 and out["dry_run"] and out["model"] == "zz-sonnet"
    assert out["hops"] == ["zz-acc3", "zz-acc1"]
    assert out["steps"] == [{"step": 0, "switch_off": [], "expect": "zz-acc3"},
                            {"step": 1, "switch_off": ["zz-acc3"], "expect": "zz-acc1"}]
    assert out["bound_usd"] == pytest.approx(out["per_call_usd"] * 4) and out["per_call_usd"] > 0
    assert gate.calls == [] and recorded == [] and out["blockers"] == []


async def test_apply_drills_each_hop_and_records_every_attempt(drill_env):
    recorded, _ = drill_env
    gate = FakeGateway()
    out = await fd.run(Conn(), fd.parse_spec({"apply": True, "stop_usd": 0.05}), gate)
    assert out["ok"] is True and [r["verdict"] for r in out["results"]] == ["pass", "pass"]
    assert [r["answered"] for r in out["results"]] == ["zz-acc3", "zz-acc1"]
    assert gate.calls == [[], ["zz-acc3"]]
    assert [c.stage for c, _ in recorded] == [fd.STAGE, fd.STAGE]
    assert recorded[1][1]["aa1280"] == {"step": 1, "expected": "zz-acc1", "switched_off": ["zz-acc3"],
                                        "model": "zz-sonnet"}
    assert out["spent_usd"] == pytest.approx(0.0008)


async def test_a_refusing_first_hop_is_reported_and_the_next_step_answers(drill_env):
    recorded, _ = drill_env
    out = await fd.run(Conn(), fd.parse_spec({"apply": True, "stop_usd": 0.05}), FakeGateway(refuse={"zz-acc3"}))
    # step 0: acc3 refuses and the gateway itself answers from acc1 in the same request (the AA-1280 case: refused);
    # step 1: acc1 with acc3 switched off (pass). TripPlanner answered while acc3 refused: ok.
    assert [r["verdict"] for r in out["results"]] == ["refused", "pass"] and out["ok"] is True
    assert out["results"][0]["answered"] == "zz-acc1"
    assert [c.account for c, _ in recorded] == ["zz-acc3", "zz-acc1", "zz-acc1"]


async def test_another_error_on_the_first_hop_is_moved_and_fails_the_drill(drill_env):
    out = await fd.run(Conn(), fd.parse_spec({"apply": True, "stop_usd": 0.05}), FakeGateway(broken={"zz-acc3"}))
    assert [r["verdict"] for r in out["results"]] == ["moved", "pass"] and out["ok"] is False


async def test_a_failing_last_hop_fails_the_drill(drill_env):
    out = await fd.run(Conn(), fd.parse_spec({"apply": True, "stop_usd": 0.05}),
                       FakeGateway(refuse={"zz-acc1"}))
    assert [r["verdict"] for r in out["results"]] == ["pass", "refused"] and out["ok"] is False


async def test_apply_is_refused_over_budget_or_when_a_cap_refuses(drill_env):
    _, budget = drill_env
    gate = FakeGateway()
    out = await fd.run(Conn(), fd.parse_spec({"apply": True, "stop_usd": 0.0000001}), gate)
    assert out["status"] == 409 and out["error"] == "over_budget" and gate.calls == []
    budget.update(exhausted=True, reason="daily_cap")
    out = await fd.run(Conn(), fd.parse_spec({"apply": True, "stop_usd": 0.05}), gate)
    assert out["status"] == 409 and out["error"] == "not_ready" and gate.calls == []


async def test_one_usable_hop_is_drilled_alone_and_the_others_are_listed(drill_env, monkeypatch):
    # acc3 behind an open CIS circuit (after its refusals): the route has acc1 only. The drill runs that hop and keeps
    # the reason acc3 was skipped, so the three-app report still has TripPlanner's answer.
    acc3 = dataclasses.replace(MODEL.deployments[0], connection_circuit_class="access_denied",
                               circuit_open_until=4102444800.0)
    model = dataclasses.replace(MODEL, deployments=(acc3, MODEL.deployments[1]))

    async def load_route(db, stage, *, borrow_from=None):
        return gw.Route("tp_plan_chat", "writer", (model,), None)

    monkeypatch.setattr(gw, "load_route", load_route)
    dry = await fd.run(Conn(), fd.parse_spec({}), FakeGateway())
    assert dry["hops"] == ["zz-acc1"] and dry["blockers"] == []
    assert any("zz-acc3: circuit open" in n for n in dry["not_drilled"])
    out = await fd.run(Conn(), fd.parse_spec({"apply": True, "stop_usd": 0.05}), FakeGateway())
    assert out["status"] == 200 and [r["verdict"] for r in out["results"]] == ["pass"] and out["ok"] is True


async def test_no_usable_hop_is_a_blocker(drill_env, monkeypatch):
    monkeypatch.setattr(config, "BEDROCK_ACCT_PAYER", "")
    monkeypatch.setattr(config, "BEDROCK_ACCT_PRIMARY", "")
    lone = sonnet(sat("zz-acc1", gw.PAYER_ACCOUNT_ENV, 90))

    async def load_route(db, stage, *, borrow_from=None):
        return gw.Route("tp_plan_chat", "writer", (lone,), None)

    monkeypatch.setattr(gw, "load_route", load_route)
    out = await fd.run(Conn(), fd.parse_spec({"apply": True, "stop_usd": 0.05}), FakeGateway())
    assert out["status"] == 409 and out["error"] == "not_ready" and "no hop to drill" in out["blockers"][0]


async def test_the_op_is_dev_only_and_validates_its_payload(monkeypatch):
    monkeypatch.setattr(config, "ENVIRONMENT", "prod")
    assert (await fd.run_event({}))["status"] == 403
    monkeypatch.setattr(config, "ENVIRONMENT", "dev")
    assert (await fd.run_event({"apply": True}))["status"] == 400


async def test_run_event_binds_the_default_tenant_and_loads_settings(drill_env, monkeypatch):
    monkeypatch.setattr(config, "ENVIRONMENT", "dev")
    seen = []

    @asynccontextmanager
    async def bound(conn, tenant_id, *, source=None):
        seen.append(tenant_id)
        yield tenant_id

    async def refresh(conn, force=False):
        seen.append("settings")
        return "view"

    monkeypatch.setattr(fd.tenant, "bound", bound)
    monkeypatch.setattr(fd.settings, "refresh", refresh)

    @asynccontextmanager
    async def acquire():
        yield Conn()

    out = await fd.run_event({"calls": 1}, acquire=acquire, generate_text=FakeGateway())
    assert out["status"] == 200 and out["dry_run"] and seen == [config.DEFAULT_TENANT_ID, "settings"]


def test_the_handler_routes_the_op_only_without_request_context():
    import inspect

    src = inspect.getsource(handler._handle)  # noqa: SLF001
    assert '"requestContext" not in event and any(op in event for op in ("extraction", "redteam", "failover_drill"))' \
        in src


async def test_direct_op_dispatches_the_drill(monkeypatch):
    from backend.assembly import redteam

    seen = []

    async def run_event(raw):
        seen.append(raw)
        return {"status": 200}

    monkeypatch.setattr(fd, "run_event", run_event)
    assert await redteam.direct_op({"failover_drill": {"calls": 1}}) == {"status": 200}
    assert seen == [{"calls": 1}]


# --- 4. TripPlanner text stays in the US (root ADR 0009 decision 10) ------------------------------------------------

@pytest.mark.parametrize("wire,region,expected", [
    ("global.anthropic.zz-sonnet", "us-west-1", "us.anthropic.zz-sonnet"),
    ("global.anthropic.zz-sonnet", None, "us.anthropic.zz-sonnet"),
    ("us.anthropic.zz-sonnet", "us-west-1", "us.anthropic.zz-sonnet"),
    ("eu.anthropic.zz-sonnet", "us-west-1", None),
    ("apac.anthropic.zz-sonnet", "us-west-1", None),
    ("us-gov.anthropic.zz-sonnet", "us-west-1", None),
    ("anthropic.zz-sonnet", "us-west-1", "anthropic.zz-sonnet"),
    ("anthropic.zz-sonnet", "eu-west-1", None),
    ("wire.zz-double", "eu-west-1", "wire.zz-double"),
])
def test_us_wire_id(wire, region, expected):
    assert geo.us_wire_id(wire, region) == expected


def _geo(key: str, env: str, prio: int, wire: str) -> gw.Deployment:
    return dataclasses.replace(sat(key, env, prio), wire_id=wire)


GLOBAL_MODEL = sonnet(_geo("zz-acc3", gw.SATELLITE_ACCOUNT_ENV, 10, "global.anthropic.zz-sonnet"),
                      _geo("zz-acc1", gw.PAYER_ACCOUNT_ENV, 90, "global.anthropic.zz-sonnet"))


def test_the_plan_calls_the_us_twin_of_every_global_profile_and_leaves_other_geographies_out():
    plan = gw.deployment_plan(chat_route(GLOBAL_MODEL), GLOBAL_MODEL)
    assert [(d.connection_key, d.wire_id) for d in plan.items] == [("zz-acc3", "us.anthropic.zz-sonnet"),
                                                                  ("zz-acc1", "us.anthropic.zz-sonnet")]
    eu = sonnet(_geo("zz-acc1", gw.PAYER_ACCOUNT_ENV, 90, "eu.anthropic.zz-sonnet"))
    plan = gw.deployment_plan(chat_route(eu), eu)
    assert plan.items == [] and "is not a US inference profile" in plan.notes[0]


def test_acc1_answers_on_the_us_profile_when_acc3_refuses():
    acc3, acc1, failures = Stub(DENIED), Stub(), []
    _text, call = gw.generate_text(chat_route(GLOBAL_MODEL), "s", "u", 100,
                                   client_factory=by_account({PRIMARY_ID: acc3, PAYER_ID: acc1}, []),
                                   failures=failures)
    assert acc3.calls == ["us.anthropic.zz-sonnet"] and acc1.calls == ["us.anthropic.zz-sonnet"]
    assert call.account == "zz-acc1" and call.wire_id == "us.anthropic.zz-sonnet"
    assert failures[0].wire_id == "us.anthropic.zz-sonnet"


def test_an_embedding_deployment_keeps_its_global_profile():
    embed = gw.Model("zz-embed", "cohere", "embed", {}, 0.1, 0.0,
                     deployments=(gw.Deployment("zz-acc2", "global.cohere.zz-embed", 1, kind="bedrock",
                                                auth_mode="task_role", data_scope="aws_only"),))
    route = gw.Route("tp_search_embed", "embed", (embed,), None)
    assert [d.wire_id for d in gw.deployment_plan(route, embed).items] == ["global.cohere.zz-embed"]
