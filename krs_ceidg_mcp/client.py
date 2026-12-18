"""Clients for the KRS (api-krs.ms.gov.pl) and CEIDG (dane.biznes.gov.pl) public APIs."""
import re
import threading
import time

import httpx
from mcp.server.mcpserver.exceptions import ToolError

KRS_URL = "https://api-krs.ms.gov.pl/api/krs"
CEIDG_URL = "https://dane.biznes.gov.pl/api/ceidg/v3"
KRS_INTERVAL = 2.0     # seconds between KRS requests
CEIDG_INTERVAL = 3.6   # CEIDG allows 1000 requests per 60 minutes
CEIDG_MAX_LIMIT = 50


class ApiError(ToolError):
    """Expected API failure; its message is shown to the model."""


class Throttle:
    """Keep at least `interval` seconds between the starts of consecutive requests."""

    def __init__(self, interval):
        self.interval = interval
        self._last = float("-inf")
        self._lock = threading.Lock()

    def wait(self):
        with self._lock:
            delay = self._last + self.interval - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            self._last = time.monotonic()


def _check(r, name):
    if r.status_code in (204, 404):
        return None
    if r.status_code == 401:
        raise ApiError(f"{name}: brak autoryzacji (sprawdź token).")
    if r.status_code == 403:
        raise ApiError(f"{name}: brak uprawnień do zasobu.")
    if r.status_code == 429:
        raise ApiError(f"{name}: przekroczony limit zapytań, spróbuj później.")
    if r.status_code == 400:
        raise ApiError(f"{name}: niepoprawne zapytanie: {r.text[:500]}")
    r.raise_for_status()
    return r.json()


def normalize_krs(krs):
    digits = re.sub(r"\D", "", str(krs))
    if not digits or len(digits) > 10:
        raise ApiError("Numer KRS musi mieć do 10 cyfr.")
    return digits.zfill(10)


class KrsClient:
    def __init__(self, base_url=KRS_URL, http=None, min_interval=KRS_INTERVAL):
        self.base_url = base_url
        self.http = http or httpx.Client(timeout=60, headers={"Accept": "application/json"})
        self.throttle = Throttle(min_interval)

    def extract(self, krs, register=None, full=False):
        """Current (or full) extract. register: 'P' (przedsiębiorców) or 'S' (stowarzyszeń); None tries both."""
        krs = normalize_krs(krs)
        kind = "OdpisPelny" if full else "OdpisAktualny"
        for reg in [register] if register else ["P", "S"]:
            self.throttle.wait()
            r = self.http.get(f"{self.base_url}/{kind}/{krs}", params={"rejestr": reg, "format": "json"})
            data = _check(r, "KRS")
            if data:
                return data.get("odpis", data)
        return None


class CeidgClient:
    def __init__(self, token, base_url=CEIDG_URL, http=None, min_interval=CEIDG_INTERVAL):
        self.base_url = base_url
        self.token = token
        self.http = http or httpx.Client(timeout=60, headers={"Accept": "application/json"})
        self.throttle = Throttle(min_interval)

    def _get(self, path, params):
        if not self.token:
            raise ApiError("CEIDG wymaga tokenu JWT: ustaw zmienną środowiskową CEIDG_API_TOKEN.")
        self.throttle.wait()
        r = self.http.get(f"{self.base_url}{path}", params=params,
                          headers={"Authorization": f"Bearer {self.token}"})
        return _check(r, "CEIDG")

    def search(self, filters, page=0, limit=25):
        params = [(k, v) for k, vals in filters.items() for v in vals]
        params += [("page", page), ("limit", min(max(limit, 1), CEIDG_MAX_LIMIT))]
        return self._get("/firmy", params) or {"firmy": [], "count": 0}

    def company(self, *, id=None, nip=None, regon=None):
        if id:
            data = self._get(f"/firma/{id}", None)
        else:
            data = self._get("/firma", {k: v for k, v in {"nip": nip, "regon": regon}.items() if v})
        firms = (data or {}).get("firma") or []
        return firms[0] if firms else None


# ---------- compact views ----------

def _person(p):
    names = " ".join(v for v in (p.get("imiona") or {}).values() if v)
    surname = (p.get("nazwisko") or {}).get("nazwiskoICzlon", "")
    return " ".join(x for x in (names, surname) if x) or None


def _pkd(item):
    code = f"{item.get('kodDzial', '')}.{item.get('kodKlasa', '')}.{item.get('kodPodklasa', '')}"
    return f"{code} {item.get('opis', '')}".strip()


def _address(a):
    if not a:
        return None
    street = " ".join(x for x in (a.get("ulica"), a.get("nrDomu")) if x)
    if a.get("nrLokalu"):
        street += f"/{a['nrLokalu']}"
    return ", ".join(x for x in (street, f"{a.get('kodPocztowy', '')} {a.get('miejscowosc', '')}".strip(),
                                 a.get("kraj")) if x)


def summarize_krs(odpis):
    head = odpis.get("naglowekA", {})
    d = odpis.get("dane", {})
    d1, d2, d3 = d.get("dzial1", {}), d.get("dzial2", {}), d.get("dzial3", {})
    entity = d1.get("danePodmiotu", {})
    seat = d1.get("siedzibaIAdres", {})
    capital = (d1.get("kapital") or {}).get("wysokoscKapitaluZakladowego")
    rep = d2.get("reprezentacja") or {}
    activity = d3.get("przedmiotDzialalnosci") or {}

    def organ(o):
        return {"organ": o.get("nazwaOrganu"), "sposobReprezentacji": o.get("sposobReprezentacji"),
                "sklad": [{"osoba": _person(p), "funkcja": p.get("funkcjaWOrganie")}
                          for p in o.get("sklad") or []]} if o else None

    out = {
        "krs": head.get("numerKRS"),
        "rejestr": head.get("rejestr"),
        "nazwa": entity.get("nazwa"),
        "formaPrawna": entity.get("formaPrawna"),
        "nip": (entity.get("identyfikatory") or {}).get("nip"),
        "regon": (entity.get("identyfikatory") or {}).get("regon"),
        "dataRejestracji": head.get("dataRejestracjiWKRS"),
        "dataWykreslenia": head.get("dataWykresleniaZRejestru"),
        "stanZDnia": head.get("stanZDnia"),
        "dataOstatniegoWpisu": head.get("dataOstatniegoWpisu"),
        "siedziba": (seat.get("siedziba") or {}).get("miejscowosc"),
        "wojewodztwo": (seat.get("siedziba") or {}).get("wojewodztwo"),
        "adres": _address(seat.get("adres")),
        "www": seat.get("adresStronyInternetowej"),
        "email": seat.get("adresPocztyElektronicznej"),
        "kapitalZakladowy": f"{capital['wartosc']} {capital.get('waluta', '')}".strip() if capital else None,
        "reprezentacja": organ(rep),
        "prokurenci": [{"osoba": _person(p), "rodzaj": p.get("rodzajProkury")} for p in d2.get("prokurenci") or []] or None,
        "pkdPrzewazajace": [_pkd(x) for x in activity.get("przedmiotPrzewazajacejDzialalnosci") or []] or None,
        "pkdPozostale": [_pkd(x) for x in activity.get("przedmiotPozostalejDzialalnosci") or []] or None,
        # dzial6: likwidacja, upadłość, restrukturyzacja, połączenia itp. — only which entries exist
        "dzial6": sorted(k for k, v in (d.get("dzial6") or {}).items() if v) or None,
    }
    return {k: v for k, v in out.items() if v not in (None, "", [])}


def _ceidg_address(a):
    if not a:
        return None
    street = " ".join(x for x in (a.get("ulica"), a.get("budynek")) if x)
    if a.get("lokal"):
        street += f"/{a['lokal']}"
    return ", ".join(x for x in (street, f"{a.get('kod', '')} {a.get('miasto', '')}".strip()) if x) or None


def summarize_ceidg(f, detailed=False):
    owner = f.get("wlasciciel") or {}
    addr = f.get("adresDzialalnosci") or {}
    out = {
        "id": f.get("id"),
        "nazwa": f.get("nazwa"),
        "status": f.get("status"),
        "wlasciciel": " ".join(x for x in (owner.get("imie"), owner.get("nazwisko")) if x) or None,
        "nip": owner.get("nip"),
        "regon": owner.get("regon"),
        "adres": _ceidg_address(addr),
        "wojewodztwo": addr.get("wojewodztwo"),
        "dataRozpoczecia": f.get("dataRozpoczecia"),
    }
    if detailed:
        main = f.get("pkdGlowny") or {}
        out.update({
            "telefon": f.get("telefon"),
            "email": f.get("email"),
            "www": f.get("www"),
            "adresDoreczenElektronicznych": f.get("adresDoreczenElektronicznych"),
            "adresKorespondencyjny": _ceidg_address(f.get("adresKorespondencyjny")),
            "pkdGlowny": f"{main.get('kod', '')} {main.get('nazwa', '')}".strip() or None,
            "pkd": [f"{p.get('kod', '')} {p.get('nazwa', '')}".strip() for p in f.get("pkd") or []] or None,
            "spolkiCywilne": [s.get("nip") for s in f.get("spolki") or [] if s.get("nip")] or None,
            "dataZawieszenia": f.get("dataZawieszenia"),
            "dataWznowienia": f.get("dataWznowienia"),
            "dataZakonczenia": f.get("dataZakonczenia"),
            "dataWykreslenia": f.get("dataWykreslenia"),
            "upadlosci": f.get("upadlosci") or None,
            "zakazy": f.get("zakazy") or None,
            "link": f.get("link"),
        })
    return {k: v for k, v in out.items() if v not in (None, "", [])}
