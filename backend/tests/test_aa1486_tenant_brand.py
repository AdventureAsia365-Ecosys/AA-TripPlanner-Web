"""AA-1486: the agency's introduction and logo in the tenant answer (backend/browse/tenant_site.py)."""
import json
import uuid

import pytest

from backend.browse import tenant_site

TENANT_A = "4b1d7e57-0000-4000-8000-0000000000a1"
LOGO_PATH = f"agency-logos/{TENANT_A}-logo.webp?v=0123456789ab"
NO_BRAND = {"intro": None, "logo": None}


def _old_row(**over):
    return {"tenant_id": uuid.UUID(TENANT_A), "slug": "quillmere-voyages", "name": "Quillmere Voyages", "kind": "agency",
            "in_service": True, "served": True, "tp_launcher": True, "tp_branding": False, "theme": "{}", "locale": "en",
            **over}


def _row(**over):
    return _old_row(**{"intro_text": "Small walks.", "logo_path": LOGO_PATH, "logo_width": 480, "logo_height": 120, **over})


def _brand(row):
    site = tenant_site.shape(row)
    return {k: site[k] for k in NO_BRAND}


class _PgError(Exception):
    def __init__(self, sqlstate):
        super().__init__("value that must not be logged")
        self.sqlstate = sqlstate


class ScriptedPool:
    """Answers each read with the next scripted row or error."""

    def __init__(self, *answers):
        self.answers, self.calls = list(answers), []

    async def fetchrow(self, sql, *args):
        self.calls.append((sql, args))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


READS = [
    pytest.param(tenant_site.lookup, "quillmere-voyages", tenant_site.TENANT_SQL, tenant_site.TENANT_SQL_NO_BRAND, id="slug"),
    pytest.param(tenant_site.lookup_host, "trip.quillmere.example.invalid", tenant_site.HOST_SQL,
                 tenant_site.HOST_SQL_NO_BRAND, id="host"),
]


def test_a_logo_and_an_introduction_are_answered():
    assert _brand(_row()) == {"intro": "Small walks.", "logo": {"path": LOGO_PATH, "width": 480, "height": 120}}
    assert _brand(_row(intro_text="<b>x</b>"))["intro"] == "<b>x</b>"     # plain text: the page escapes it


def test_none_of_them_is_null():
    assert _brand(_old_row()) == NO_BRAND
    assert _brand(_row(intro_text=None, logo_path=None, logo_width=None, logo_height=None)) == NO_BRAND
    assert _brand(_row(intro_text="  "))["intro"] is None


@pytest.mark.parametrize("over", [
    {"logo_path": f"/{LOGO_PATH}"}, {"logo_path": f"../{LOGO_PATH}"}, {"logo_path": f"https://x.example/{LOGO_PATH}"},
    {"logo_path": LOGO_PATH + "\n"}, {"logo_path": LOGO_PATH.split("?")[0]}, {"logo_path": LOGO_PATH.replace("webp", "svg")},
    {"logo_path": "agency-logos/../x-logo.webp?v=0123456789ab"}, {"logo_path": 7},
    {"logo_width": None}, {"logo_height": 0}, {"logo_width": "480"}, {"logo_height": True},
])
def test_a_logo_of_any_other_form_is_dropped(over):
    assert _brand(_row(**over)) == {"intro": "Small walks.", "logo": None}


@pytest.mark.parametrize("read, key, sql, old_sql", READS)
async def test_the_columns_are_read_once_when_they_are_there(read, key, sql, old_sql):
    pool = ScriptedPool(_row())
    assert (await read(key, pool=pool))["logo"]["path"] == LOGO_PATH
    assert pool.calls == [(sql, (key,))]


@pytest.mark.parametrize("read, key, sql, old_sql", READS)
async def test_before_the_columns_the_site_is_served_without_them(capsys, read, key, sql, old_sql):
    pool = ScriptedPool(_PgError("42703"), _old_row())
    site = await read(key, pool=pool)
    assert site["slug"] == "quillmere-voyages" and {k: site[k] for k in NO_BRAND} == NO_BRAND
    assert pool.calls == [(sql, (key,)), (old_sql, (key,))]
    assert json.loads(capsys.readouterr().out) == {"evt": "tenant_brand_columns_absent", "error": "_PgError"}


@pytest.mark.parametrize("read, key, sql, old_sql", READS)
async def test_another_error_is_not_read_again(read, key, sql, old_sql):
    pool = ScriptedPool(_PgError("57P01"))
    with pytest.raises(tenant_site.TenantLookupUnavailable):
        await read(key, pool=pool)
    assert len(pool.calls) == 1


async def test_an_error_of_the_second_read_is_unavailable():
    with pytest.raises(tenant_site.TenantLookupUnavailable):
        await tenant_site.lookup("quillmere-voyages", pool=ScriptedPool(_PgError("42703"), TimeoutError()))
