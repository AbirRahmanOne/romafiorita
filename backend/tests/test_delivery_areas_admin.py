"""Settings → Delivery areas: admin CRUD (OWNER/MANAGER + CSRF)."""

from httpx import AsyncClient

ADMIN = "/v1/admin/delivery-areas"
PUBLIC = "/v1/delivery/areas"


async def test_list_includes_inactive(
    owner: tuple[AsyncClient, dict[str, str]],
) -> None:
    client, _ = owner
    items = (await client.get(ADMIN)).json()["items"]
    assert {a["slug"] for a in items} == {"eur", "parioli", "chiuso"}
    assert {"id", "active", "sort_order"} <= set(items[0])


async def test_create_update_delete(owner: tuple[AsyncClient, dict[str, str]]) -> None:
    client, h = owner
    created = await client.post(
        ADMIN,
        headers=h,
        json={"slug": "monti", "name_it": "Monti", "name_en": "Monti", "sort_order": 5},
    )
    assert created.status_code == 201, created.text
    area = created.json()
    assert area["postcodes"] == [] and area["active"] is True
    assert [a["slug"] for a in (await client.get(PUBLIC)).json()["items"]][0] == "monti"

    upd = await client.patch(
        f"{ADMIN}/{area['id']}",
        headers=h,
        json={"postcodes": ["00184"], "active": False},
    )
    assert upd.status_code == 200
    assert upd.json()["postcodes"] == ["00184"]
    assert "monti" not in {
        a["slug"] for a in (await client.get(PUBLIC)).json()["items"]
    }

    assert (await client.delete(f"{ADMIN}/{area['id']}", headers=h)).status_code == 204
    assert (await client.delete(f"{ADMIN}/{area['id']}", headers=h)).status_code == 404


async def test_duplicate_slug_and_bad_caps(
    owner: tuple[AsyncClient, dict[str, str]],
) -> None:
    client, h = owner
    dup = await client.post(
        ADMIN, headers=h, json={"slug": "eur", "name_it": "X", "name_en": "X"}
    )
    assert dup.status_code == 409
    assert dup.json()["error"]["code"] == "slug_taken"
    bad = await client.post(
        ADMIN,
        headers=h,
        json={"slug": "x", "name_it": "X", "name_en": "X", "postcodes": ["1234"]},
    )
    assert bad.status_code == 422


async def test_requires_csrf_and_role(
    owner: tuple[AsyncClient, dict[str, str]],
    florist: tuple[AsyncClient, dict[str, str]],
) -> None:
    client, _ = owner
    body = {"slug": "y", "name_it": "Y", "name_en": "Y"}
    assert (await client.post(ADMIN, json=body)).status_code == 403  # no CSRF header
    fclient, fh = florist
    assert (await fclient.get(ADMIN)).status_code == 403
