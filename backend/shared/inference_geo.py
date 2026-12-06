"""AA-1280 review (S306) — TripPlanner's text stages run in the US only.

Root ADR 0009 decision 10 (accepted by the tech lead on 17/11/2026): "Tenant and TripPlanner stages use only makers
named in the AI register and the tenant terms, and no `global.` profile until the terms cover it." The planning chat
(`tp_plan_chat`) carries the traveller's own words and the narration (`tp_compose`) a traveller's trip, yet every
Bedrock deployment of the CIS registry they read is a `global.` inference profile (CIS 406 seeds acc1 with
`global.<model>`, acc3's rows are `global.` too), which may serve a request from any commercial region. The CRM keeps
its tenant stage on a `us.` profile the same way (AA-CIS-Infra accounts/acc1-bedrock `crm_us_models`).

The registry keeps one deployment per (model, connection) and CIS's own stages may use the global profile, so the row
cannot change. TripPlanner therefore calls the same model through its US cross-region profile instead: `global.<id>`
becomes `us.<id>` (routed to US regions only; the acc1 invoker role grants these profiles, AA-CIS-Infra
`tp_us_models`). A `us.` profile and an in-region model id on a `us-*` connection stay as they are; a profile of
another geography (`eu.`, `apac.`, `us-gov.` ...) and a model id on a connection outside the US are left out of the
route with a note. The geography forms are CIS's `data_scope.deployment_geo` (CIS 373). A wire id in none of these
forms (no geography prefix, no known Bedrock provider: only test doubles have one, the registry holds Bedrock profile
and model ids) is called as it is: the rule targets the decision's `global.` profile, not unknown names.

Embedding stages are not covered here: the search embed runs on acc2's `global.cohere.embed-v4:0` because the `us.`
profile's quota is 20 requests a minute and cannot be raised (CIS 238). Moving search queries to the US is a tech-lead
choice between residency and search capacity (a follow-up of AA-1280), not part of this rule.
"""
from __future__ import annotations

import dataclasses
from typing import Any, Iterable, Iterator, Optional

from backend import config

GLOBAL_PREFIX = "global."
US_PREFIX = "us."
# Bedrock cross-region profile prefixes (CIS data_scope._GEOS); `us-gov.` is GovCloud, not a commercial US profile.
_GEO_HEADS = frozenset({"global", "us", "us-gov", "eu", "apac", "jp", "au", "ca"})
# Provider prefixes of an in-region Bedrock model id (CIS data_scope._BEDROCK_PROVIDERS): such an id runs in its
# connection's region, so it is left out on a connection outside the US.
_BEDROCK_PROVIDERS = frozenset({
    "ai21", "amazon", "anthropic", "cohere", "deepseek", "google", "luma", "meta", "minimax", "mistral", "moonshot",
    "moonshotai", "nvidia", "openai", "qwen", "stability", "twelvelabs", "writer",
})


def us_wire_id(wire_id: Optional[str], region: Optional[str]) -> Optional[str]:
    """The wire id that keeps a request in the US, None when there is none: a `global.` profile as the `us.` profile
    of the same model; a profile of another geography: None; a model id of a known provider: as is on a `us-*` region
    (the Lambda's BEDROCK_REGION when the connection names none), else None; anything else as is."""
    wire = wire_id or ""
    head, dot, rest = wire.partition(".")
    head = head.lower()
    if not dot or not rest or head == "us":
        return wire_id
    if head == "global":
        return US_PREFIX + rest
    if head in _GEO_HEADS:
        return None
    in_us = (region or config.BEDROCK_REGION or "").lower().startswith("us-")
    return None if head in _BEDROCK_PROVIDERS and not in_us else wire_id


def in_us(model: Any, deployments: Iterable[Any], notes: list) -> Iterator[Any]:
    """The deployments of a text model as TripPlanner calls them (US wire ids); one note per deployment left out.
    An embedding model's deployments pass unchanged (see the module docstring)."""
    for d in deployments:
        if model.api_style == "embed":
            yield d
            continue
        wire = us_wire_id(d.wire_id, d.region)
        if wire is None:
            notes.append(f"{model.key}@{d.connection_key}: {d.wire_id} is not a US inference profile "
                         "(TripPlanner text stays in the US)")
            continue
        yield d if wire == d.wire_id else dataclasses.replace(d, wire_id=wire)
