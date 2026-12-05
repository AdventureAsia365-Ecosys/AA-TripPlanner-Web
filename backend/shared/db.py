"""Async Postgres connection pool (asyncpg), shared by both Lambdas.

The same RDS instance is shared with AA-CIS-App. This module only ever
connects; the SQL it writes is confined to tripplanner.* user state and
shared.llm_call_log. CIS content is read only through the catalog.* views
(ADR 0001; the place pipeline moved to CIS, AA-712 / ADR 0007, and the frozen
tripplanner place tables were dropped in AA-712 X4).
"""
from __future__ import annotations

import asyncio
import os
from typing import Any, Awaitable, Callable, Optional

import asyncpg

from backend import config

_pool: Optional[asyncpg.Pool] = None
# AA-1267: the DSN read once per container, at init when backend.shared.prewarm runs.
_dsn: Optional[str] = None
# AA-1267: the container's one event loop. The pool is bound to the loop that opened it, so the init phase
# (open_at_init) and every request of the browse handler run on this loop and share the one connection.
_loop: Optional[asyncio.AbstractEventLoop] = None

Warm = Callable[[asyncpg.Pool], Awaitable[Any]]


def _resolve_dsn() -> str:
    """Return the Postgres DSN.

    Precedence:
      1. TRIPPLANNER_DATABASE_URL (a full DSN in the env) — used locally.
      2. TRIPPLANNER_DATABASE_URL_ARN — a Secrets Manager secret holding the
         DSN; fetched at runtime (production Lambda path, IAM-role auth, no
         plaintext DSN in the function config).
    """
    if config.DATABASE_URL:
        return config.DATABASE_URL

    secret_arn = os.environ.get("TRIPPLANNER_DATABASE_URL_ARN")
    if secret_arn:
        import boto3  # lazy: tests never hit this branch

        client = boto3.client("secretsmanager", region_name=config.BEDROCK_REGION)
        resp = client.get_secret_value(SecretId=secret_arn)
        dsn = resp.get("SecretString")
        if dsn and dsn != "REPLACE_ME":
            return dsn
        raise RuntimeError(
            f"Secret {secret_arn} has no usable DSN yet (value is empty or the "
            "REPLACE_ME placeholder) — set the real tripplanner DB connection "
            "string in Secrets Manager."
        )

    raise RuntimeError(
        "No DB config: set TRIPPLANNER_DATABASE_URL (DSN) or "
        "TRIPPLANNER_DATABASE_URL_ARN (Secrets Manager ARN)."
    )


def prefetch_dsn() -> str:
    """Resolve the DSN now and keep it for the container (AA-1267: called in the Lambda init phase, so the first
    request does not wait for the Secrets Manager read). Raises like :func:`_resolve_dsn`; nothing is kept then."""
    global _dsn
    if _dsn is None:
        _dsn = _resolve_dsn()
    return _dsn


async def get_pool() -> asyncpg.Pool:
    """Lazily create and return the process-wide connection pool.

    AA-824 (data standards C2.2, connection budget): one connection per Lambda instance. An
    instance serves one invocation at a time and every handler uses its connections one after
    another (no gather, no nested acquire), so a larger pool only held idle connections: with
    max_size=5 the 10 reserved instances could open 50 connections on the shared RDS. With 1,
    the TripPlanner budget is exactly the Lambdas' reserved concurrency.
    """
    global _pool
    if _pool is None:
        _pool = await asyncpg.create_pool(
            dsn=prefetch_dsn(),
            min_size=1,
            max_size=1,
            command_timeout=30,
            # Named per Lambda (aa-tripplanner-dev-browse / -assembly) so pg_stat_activity shows which
            # function holds the connections on the shared RDS (AA-824, data standards C2.2).
            server_settings={"application_name": os.environ.get("AWS_LAMBDA_FUNCTION_NAME", "tripplanner-local")[:63]},
        )
    return _pool


def event_loop() -> asyncio.AbstractEventLoop:
    """The container's event loop, created on first use and kept (AA-1267). A loop of its own, never the thread's
    default: ``asyncio.get_event_loop()`` outside a running loop is deprecated, and a loop another caller closed (a
    test, ``asyncio.run``) is never reused here."""
    global _loop
    if _loop is None or _loop.is_closed():
        _loop = asyncio.new_event_loop()
    return _loop


def open_at_init(warm: Optional[Warm] = None, *, timeout_s: Optional[float] = None) -> None:
    """Open the pool (its one connection) on :func:`event_loop` and run ``warm(pool)``, all within ``timeout_s``
    (default ``config.DB_INIT_TIMEOUT_S``). AA-1267: called from the browse Lambda's init phase, so a cold request
    starts with an open connection and warm statements instead of opening them itself.

    The DSN must already be resolved (:func:`prefetch_dsn`); raises RuntimeError at once otherwise.
    Raises on a failure or ``asyncio.TimeoutError`` (the caller, backend.shared.prewarm, logs the class and goes on).
    A connect that fails or runs out of time leaves no pool behind: the first request opens it as before. A warm-up
    that fails or runs out of time keeps the open pool (asyncpg resets or replaces the connection on release). The
    pool size is unchanged (one connection, AA-824)."""
    if _dsn is None:
        # The DSN read is a blocking Secrets Manager call the timeout below could not interrupt: when the init's
        # ``database`` step did not resolve it, leave the whole connection to the first request.
        raise RuntimeError("DSN not resolved at init")
    bound = config.DB_INIT_TIMEOUT_S if timeout_s is None else timeout_s

    async def _open() -> None:
        pool = await get_pool()
        if warm is not None:
            await warm(pool)

    event_loop().run_until_complete(asyncio.wait_for(_open(), bound))


async def close_pool() -> None:
    global _pool, _dsn
    _dsn = None
    if _pool is not None:
        await _pool.close()
        _pool = None
