"""Bedrock transport — cross-account access for the satellite accounts.

acc2 (where the Lambdas run) is an AWS channel-program account that CANNOT invoke
Anthropic Claude, so Claude runs on a satellite account (acc3, and acc1 since AA-1280, ``TARGETS``):
assume its cross-account role (account ID and ExternalId from the Lambda environment, see
config), then call Bedrock with those temp creds. The trust is added via Terraform in AA-CIS-Infra
(human-applied); this module only consumes it. acc2 itself can invoke Cohere embeddings; AA-862
also sends Cohere embeddings to acc3 when acc2's 20 rpm quota throttles (catalog row
`cohere-embed-v4-acc3`, chained by the route), reusing `assume_credentials` with a
cached, no-retry client in `llm_gateway`.

AA-685: model choice, failover order, pricing and cost logging live in `llm_gateway` (driven by
the shared gateway tables). This module only builds clients.

Testability: all AWS access goes through an injectable client factory (`ClientFactory`); unit
tests pass a stub so no live AWS call is made and boto3 need not be installed. Nothing reads AWS
keys — creds come from the Lambda role's ambient chain (IAM role only).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Optional, Protocol

from backend import config


class BedrockError(RuntimeError):
    """Raised when a Bedrock call (or every model/account in a route) fails."""


class _StsClient(Protocol):
    def assume_role(self, **kwargs: Any) -> dict: ...


class _BedrockClient(Protocol):
    def invoke_model(self, *, modelId: str, body: str, **kwargs: Any) -> dict: ...
    def invoke_model_with_response_stream(
        self, *, modelId: str, body: str, **kwargs: Any
    ) -> dict: ...


@dataclass
class Credentials:
    access_key_id: str
    secret_access_key: str
    session_token: str
    # STS `Expiration` (timezone-aware datetime from boto3); None when the response has none
    # (test stubs). AA-862 uses it to refresh a cached satellite client before the creds expire.
    expiration: Optional[datetime] = None

    @classmethod
    def from_sts_response(cls, resp: dict) -> "Credentials":
        c = resp["Credentials"]
        exp = c.get("Expiration")
        return cls(
            access_key_id=c["AccessKeyId"],
            secret_access_key=c["SecretAccessKey"],
            session_token=c["SessionToken"],
            expiration=exp if isinstance(exp, datetime) else None,
        )


# A factory that, given a service name and (optional) credentials, returns
# a client. In production this wraps boto3.client; in tests it's a stub.
ClientFactory = Callable[..., Any]


def default_client_factory(service: str, *, creds: Optional[Credentials] = None,
                            region: Optional[str] = None, timeout_s: Optional[float] = None) -> Any:
    """A boto3 client. `timeout_s` (AA-642 S263 E1, the time left of a route deadline) bounds the client: connect
    and read timeouts of at most that many seconds and a single attempt (the gateway fails over to the next
    account / model itself), so one slow call cannot outlast the request's budget. None: boto3's defaults."""
    import boto3  # imported lazily so tests never need boto3 installed

    kwargs: dict[str, Any] = {"region_name": region or config.BEDROCK_REGION}
    if creds is not None:
        kwargs.update(
            aws_access_key_id=creds.access_key_id,
            aws_secret_access_key=creds.secret_access_key,
            aws_session_token=creds.session_token,
        )
    if timeout_s is not None:
        from botocore.config import Config

        seconds = max(float(timeout_s), 1.0)
        kwargs["config"] = Config(connect_timeout=min(seconds, 5.0), read_timeout=seconds,
                                  retries={"total_max_attempts": 1, "mode": "standard"})
    return boto3.client(service, **kwargs)


def _role_arn(account_id: str, role_name: str) -> str:
    role = role_name or config.BEDROCK_ROLE_NAME
    if not role:
        raise BedrockError(
            "No satellite role name configured for account "
            f"{account_id} — cannot assume a cross-account Bedrock role."
        )
    return f"arn:aws:iam::{account_id}:role/{role}"


def assume_credentials(
    account_id: str, role_name: str, external_id: str, client_factory: ClientFactory
) -> Credentials:
    """One STS AssumeRole into the satellite invoker role; temp creds with their expiry."""
    sts: _StsClient = client_factory("sts")
    kwargs: dict[str, Any] = {
        "RoleArn": _role_arn(account_id, role_name),
        "RoleSessionName": "tripplanner-bedrock",
    }
    if external_id:
        kwargs["ExternalId"] = external_id
    resp = sts.assume_role(**kwargs)
    return Credentials.from_sts_response(resp)


_assume = assume_credentials  # former private name, kept for existing callers


# AA-1280: the satellite connections TripPlanner holds credentials for, by the env var the CIS connection row names
# (``account_id_env``): acc3 (CIS 304) and acc1 (CIS 406). (account id, invoker role, ExternalId) from the Lambda env.
PRIMARY_ENV = "BEDROCK_ACCT_PRIMARY"   # acc3
PAYER_ENV = "BEDROCK_ACCT_PAYER"       # acc1 (AA-CIS-Infra tripplanner_llm_acc1.tf)
TARGETS: dict[str, Callable[[], tuple[str, str, str]]] = {
    PRIMARY_ENV: lambda: (config.BEDROCK_ACCT_PRIMARY, config.BEDROCK_ROLE_NAME_PRIMARY,
                          config.BEDROCK_EXTERNAL_ID_PRIMARY),
    PAYER_ENV: lambda: (config.BEDROCK_ACCT_PAYER, config.BEDROCK_ROLE_NAME_PAYER, config.BEDROCK_EXTERNAL_ID_PAYER),
}


def unconfigured(account_env: Optional[str]) -> Optional[str]:
    """Why a satellite connection is left out of a route before any attempt, None when it may be tried. acc3 stays
    callable with its account unset (the attempt records a clear error, AA-902); acc1 is left out without its account
    (a Lambda without the AA-1280 grant never spends an attempt on it)."""
    if account_env == PAYER_ENV and not TARGETS[PAYER_ENV]()[0]:
        return f"no TripPlanner credentials for this connection ({PAYER_ENV} is unset)"
    return None


def target(connection_key: str, account_env: Optional[str]) -> tuple[str, str, str]:
    """(account id, invoker role name, ExternalId) of the satellite whose account comes from ``account_env``. The
    account ID has no default (AA-902, public repo): an unset one raises before any STS call."""
    make = TARGETS.get(account_env or "")
    if make is None:
        raise BedrockError(f"{connection_key}: no TripPlanner credentials for this connection")
    found = make()
    if not found[0]:
        raise BedrockError(f"{connection_key}: account id not configured ({account_env} is unset)")
    return found


def bedrock_for_account(
    account_id: str, role_name: str, external_id: str, client_factory: ClientFactory
) -> _BedrockClient:
    creds = assume_credentials(account_id, role_name, external_id, client_factory)
    return client_factory("bedrock-runtime", creds=creds, region=config.BEDROCK_REGION)
