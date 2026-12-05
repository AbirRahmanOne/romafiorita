from httpx import AsyncClient

ADMIN = "/v1/admin/settings"


async def test_defaults(owner: tuple[AsyncClient, dict[str, str]]) -> None:
    client, _ = owner
    body = (await client.get(ADMIN)).json()
    assert body["business"]["company_name"] is None  # null until supplied
    shifts = body["delivery"]["shifts"]
    assert (shifts["MORNING"]["start"], shifts["MORNING"]["end"]) == ("09:00", "13:00")
    assert (shifts["EVENING"]["start"], shifts["EVENING"]["end"]) == ("16:00", "20:00")
    assert body["delivery"]["midnight"] == {"fee_cents": 900, "capacity": 5}
    assert body["cutoffs"] == {"rome_hour": 14}


async def test_patch_persists(owner: tuple[AsyncClient, dict[str, str]]) -> None:
    client, h = owner
    delivery = (await client.get(ADMIN)).json()["delivery"]
    delivery["midnight"] = {"fee_cents": 1500, "capacity": 3}
    delivery["shifts"]["EVENING"] = {
        "start": "15:00",
        "end": "19:00",
        "fee_cents": 0,
        "capacity": 12,
    }
    resp = await client.patch(
        ADMIN,
        headers=h,
        json={"delivery": delivery, "business": {"company_name": "Roma Fiorita Srl"}},
    )
    assert resp.status_code == 200, resp.text
    body = (await client.get(ADMIN)).json()  # persisted
    assert body["delivery"]["midnight"]["fee_cents"] == 1500
    assert body["delivery"]["shifts"]["EVENING"]["start"] == "15:00"
    assert body["business"]["company_name"] == "Roma Fiorita Srl"


async def test_shift_must_start_before_it_ends(
    owner: tuple[AsyncClient, dict[str, str]],
) -> None:
    client, h = owner
    delivery = (await client.get(ADMIN)).json()["delivery"]
    delivery["shifts"]["MORNING"]["end"] = "08:00"
    resp = await client.patch(ADMIN, headers=h, json={"delivery": delivery})
    assert resp.status_code == 422


async def test_bad_blocked_date_rejected(
    owner: tuple[AsyncClient, dict[str, str]],
) -> None:
    client, h = owner
    resp = await client.patch(ADMIN, headers=h, json={"blocked_dates": ["15/06/2027"]})
    assert resp.status_code == 422


async def test_patch_requires_owner_or_manager(
    florist: tuple[AsyncClient, dict[str, str]],
) -> None:
    client, h = florist
    resp = await client.patch(ADMIN, headers=h, json={"blocked_dates": []})
    assert resp.status_code == 403


async def test_patch_requires_csrf(
    owner: tuple[AsyncClient, dict[str, str]],
) -> None:
    client, _ = owner
    resp = await client.patch(ADMIN, json={"blocked_dates": []})
    assert resp.status_code == 403


async def test_public_config(owner: tuple[AsyncClient, dict[str, str]]) -> None:
    client, h = owner
    await client.patch(
        ADMIN, headers=h, json={"business": {"company_name": "RF Srl", "phone": "+39"}}
    )
    business = (await client.get("/v1/config/business")).json()
    assert business["company_name"] == "RF Srl"
    assert business["email"] == "ciao@romafiorita.com"
    public = (await client.get("/v1/config/settings")).json()
    assert "delivery" in public
    assert "notification_recipients" not in public  # not exposed publicly
