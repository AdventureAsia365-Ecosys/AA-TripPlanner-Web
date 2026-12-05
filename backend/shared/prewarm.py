"""AA-1267 — the container's one-time set-up runs in the Lambda init phase, not in its first request.

Before this, a cold browse request spent ~1.3 s before its route started (Logs Insights, 04/12): importing boto3,
reading the Sentry DSN secret and starting the SDK (``observability.setup``), then the edge key and the database DSN
secrets inside the request. Every cold invocation lasted ~2.1 s (p50 2,088 ms over 708 cold starts, 01-05/12), and with
more than 5 % of invocations cold that is the function's p95. The init phase runs with the full CPU of the host
instead of the 512 MB share an invocation gets, so the same imports and reads finish sooner there.

What runs here (each step on its own; a failure is logged by name and left to the first request, exactly as before):

- ``observability``: JSON logging, the Sentry DSN read and the SDK start (it also imports boto3 once);
- ``edge``: the edge shared secret (``auth.expected_key``), cached per container as before; a failed read is
  forgotten so the first request reads again instead of waiting out the retry pause;
- ``database``: the DSN secret (``db.prefetch_dsn``);
- ``connection`` (only when the caller passes ``warm``, the browse Lambda since the AA-1267 follow-up): the pool's one
  connection and the caller's warm-up statements (``db.open_at_init``), bounded by ``config.DB_INIT_TIMEOUT_S``. A cold
  request then starts on an open connection with warm statements. The cost: an instance Lambda initialises ahead of
  traffic holds an idle backend on the shared RDS; the reserved concurrency (15) caps that, the same connection
  budget a warm container already holds (AA-824). Without ``warm`` (assembly, jobs) no connection is opened here.

Nothing happens outside Lambda (``AWS_LAMBDA_FUNCTION_NAME`` unset): local runs and the unit tests import the handler
without any AWS call. No value is ever logged: one ``prewarm_done`` line with the time taken and ``outcome`` =
``observability:ok,edge:ok,database:ok`` (fields the log scrubber keeps; a field named after a key or a DSN would be
redacted).
"""
from __future__ import annotations

import os
import time
from typing import Any, Awaitable, Callable, Iterable, Optional

from backend.shared import observability

Step = tuple[str, Callable[[], object]]


Warm = Callable[[Any], Awaitable[Any]]


def _default_steps(service: str, warm: Optional[Warm] = None) -> list[Step]:
    from backend.shared import auth, db

    def edge_key() -> None:
        try:
            auth.expected_key()
        except Exception:
            auth.reset_cache()  # the first request reads it again, without the retry pause
            raise

    steps: list[Step] = [
        ("observability", lambda: observability.setup(service)),
        ("edge", edge_key),
        ("database", db.prefetch_dsn),
    ]
    if warm is not None:
        steps.append(("connection", lambda: db.open_at_init(warm)))
    return steps


def prewarm(service: str, steps: Optional[Iterable[Step]] = None, *, warm: Optional[Warm] = None) -> dict[str, str]:
    """Run the set-up steps when on Lambda; ``{step: "ok" | "failed:<ErrorClass>"}`` (empty off Lambda). Never raises.
    ``warm(pool)``: also open the pool connection and run these warm-up statements (the ``connection`` step)."""
    if not os.environ.get("AWS_LAMBDA_FUNCTION_NAME"):
        return {}
    started = time.perf_counter()
    outcome: dict[str, str] = {}
    for name, step in (steps if steps is not None else _default_steps(service, warm)):
        try:
            step()
            outcome[name] = "ok"
        except Exception as exc:  # noqa: BLE001 - init must never fail here; the request path keeps its own handling
            outcome[name] = f"failed:{type(exc).__name__}"
    try:
        observability.emit("prewarm_done", service=service,
                           duration_ms=round((time.perf_counter() - started) * 1000, 1),
                           outcome=",".join(f"{name}:{state}" for name, state in outcome.items()))
    except Exception:  # noqa: BLE001 - logging is best effort at init
        pass
    return outcome
