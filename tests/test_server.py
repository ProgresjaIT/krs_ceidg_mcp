import asyncio
import os
import time

import httpx
import pytest
from mcp import Client

from krs_ceidg_mcp.client import CeidgClient, KrsClient, Throttle, normalize_krs
from krs_ceidg_mcp.server import create_server

ODPIS = {"odpis": {
    "naglowekA": {"rejestr": "RejP", "numerKRS": "0000012345", "dataRejestracjiWKRS": "01.02.2003"},
    "dane": {
        "dzial1": {
            "danePodmiotu": {"nazwa": "ACME SP. Z O.O.", "formaPrawna": "SPÓŁKA Z OGRANICZONĄ ODPOWIEDZIALNOŚCIĄ",
                             "identyfikatory": {"nip": "1234563218", "regon": "12345678900000"}},
            "siedzibaIAdres": {"siedziba": {"miejscowosc": "WARSZAWA", "wojewodztwo": "MAZOWIECKIE"},
                               "adres": {"ulica": "UL. PROSTA", "nrDomu": "1", "nrLokalu": "2",
                                         "kodPocztowy": "00-001", "miejscowosc": "WARSZAWA", "kraj": "POLSKA"},
                               "adresStronyInternetowej": "WWW.ACME.PL"},
            "kapital": {"wysokoscKapitaluZakladowego": {"wartosc": "5000,00", "waluta": "PLN"}},
        },
        "dzial2": {"reprezentacja": {"nazwaOrganu": "ZARZĄD", "sposobReprezentacji": "JEDNOOSOBOWO",
                                     "sklad": [{"nazwisko": {"nazwiskoICzlon": "K*****"},
                                                "imiona": {"imie": "J**"}, "funkcjaWOrganie": "PREZES"}]}},
        "dzial3": {"przedmiotDzialalnosci": {"przedmiotPrzewazajacejDzialalnosci": [
            {"opis": "PRODUKCJA", "kodDzial": "25", "kodKlasa": "11", "kodPodklasa": "Z"}]}},
        "dzial6": {"likwidacja": [{"x": 1}], "polaczeniePodzialPrzeksztalcenie": []},
    }}}

FIRMA = {"id": "abc", "nazwa": "Jan Kowalski Usługi", "status": "AKTYWNY",
         "wlasciciel": {"imie": "Jan", "nazwisko": "Kowalski", "nip": "1112223344", "regon": "123456789"},
         "adresDzialalnosci": {"ulica": "ul. Długa", "budynek": "5", "kod": "30-001", "miasto": "Kraków",
                               "wojewodztwo": "MAŁOPOLSKIE"},
         "telefon": "500600700", "email": "jan@example.com", "pkdGlowny": {"kod": "4321Z", "nazwa": "Elektryka"}}


def krs_handler(request):
    if request.url.path.endswith("/0000012345") and request.url.params["rejestr"] == "P":
        return httpx.Response(200, json=ODPIS)
    return httpx.Response(404, json={"title": "Not Found"})


def ceidg_handler(request):
    seen.append(request)
    if request.headers.get("Authorization") != "Bearer tok":
        return httpx.Response(401)
    if request.url.path.endswith("/firmy"):
        return httpx.Response(200, json={"firmy": [FIRMA], "count": 30, "links": {"next": "x"}})
    if request.url.path.endswith("/firma") and request.url.params.get("nip") == "1112223344":
        return httpx.Response(200, json={"firma": [FIRMA]})
    return httpx.Response(204)


seen = []


def run(tool, args, token="tok"):
    async def go():
        k = KrsClient(base_url="https://krs.test", min_interval=0,
                      http=httpx.Client(transport=httpx.MockTransport(krs_handler)))
        c = CeidgClient(token, base_url="https://ceidg.test", min_interval=0,
                        http=httpx.Client(transport=httpx.MockTransport(ceidg_handler)))
        async with Client(create_server(k, c)) as client:
            return await client.call_tool(tool, args)
    return asyncio.run(go())


def test_krs_summary_and_fallback_registers():
    r = run("krs_get_company", {"krs_number": "12345"}).structured_content
    assert r["nazwa"] == "ACME SP. Z O.O." and r["nip"] == "1234563218"
    assert r["adres"] == "UL. PROSTA 1/2, 00-001 WARSZAWA, POLSKA"
    assert r["reprezentacja"]["sklad"] == [{"osoba": "J** K*****", "funkcja": "PREZES"}]
    assert r["pkdPrzewazajace"] == ["25.11.Z PRODUKCJA"] and r["dzial6"] == ["likwidacja"]
    assert "error" in run("krs_get_company", {"krs_number": "999"}).structured_content


def test_ceidg_search_builds_repeated_params():
    seen.clear()
    r = run("ceidg_search", {"pkd": ["43.21.Z", "4322Z"], "miasto": "Kraków", "status": "AKTYWNY", "limit": 10})
    r = r.structured_content
    q = seen[-1].url.params
    assert q.get_list("pkd") == ["4321Z", "4322Z"] and q["miasto"] == "Kraków" and q["limit"] == "10"
    assert r["count"] == 30 and r["has_next"] and r["firmy"][0]["wlasciciel"] == "Jan Kowalski"
    assert "telefon" not in r["firmy"][0]


def test_ceidg_details_and_errors():
    r = run("ceidg_get_company", {"nip": "111-222-33-44"}).structured_content
    assert r["telefon"] == "500600700" and r["pkdGlowny"] == "4321Z Elektryka"
    assert "error" in run("ceidg_get_company", {"nip": "999"}).structured_content
    missing = run("ceidg_get_company", {"nip": "1112223344"}, token="")
    assert missing.is_error and "CEIDG_API_TOKEN" in missing.content[0].text
    assert run("ceidg_get_company", {"nip": "1112223344"}, token="bad").is_error  # 401
    assert run("ceidg_search", {}).is_error  # no criteria


def test_normalize_krs_and_throttle():
    assert normalize_krs("KRS 19193") == "0000019193"
    t, start = Throttle(0.2), time.monotonic()
    for _ in range(3):
        t.wait()
    assert time.monotonic() - start >= 0.35  # Windows clock granularity ~15 ms


@pytest.mark.skipif(not os.environ.get("KRS_LIVE"), reason="set KRS_LIVE=1 to hit the real KRS API")
def test_live_krs():
    async def go():
        async with Client(create_server()) as c:
            r = (await c.call_tool("krs_get_company", {"krs_number": "19193"})).structured_content
            assert r["nip"] == "5250000251" and r["reprezentacja"]["sklad"]
    asyncio.run(go())
