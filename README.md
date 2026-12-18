# krs-ceidg-mcp

Serwer MCP do odczytu danych o firmach z rejestrów publicznych:

- **KRS** (`api-krs.ms.gov.pl`) – bez klucza. Wyszukiwanie tylko po numerze KRS; dane osób są zanonimizowane przez API.
- **CEIDG** (`dane.biznes.gov.pl/api/ceidg/v3`) – wymaga tokenu JWT z Hurtowni Danych CEIDG (biznes.gov.pl).

Zapytania są wysyłane nie częściej niż co 2 s do KRS i co 3,6 s do CEIDG (limit CEIDG: 1000 na godzinę).

## Narzędzia

- `krs_get_company` – aktualny odpis KRS: dane podstawowe, adres, kapitał, zarząd, prokurenci, PKD, wpisy działu 6.
- `ceidg_search` – wyszukiwanie w CEIDG po NIP, REGON, nazwie, osobie, adresie, PKD, statusie i dacie rozpoczęcia.
- `ceidg_get_company` – szczegóły wpisu CEIDG (m.in. telefon, e-mail, www) po id, NIP lub REGON.

## Konfiguracja

| Zmienna | Znaczenie |
|---|---|
| `CEIDG_API_TOKEN` | Token JWT do API CEIDG (bez niego działa tylko KRS) |
| `CEIDG_BASE_URL` | Opcjonalnie, np. `https://test-dane.biznes.gov.pl/api/ceidg/v3` |

## Instalacja i uruchomienie

```
uv venv && uv pip install -e .
krs-ceidg-mcp            # transport stdio
```

## Testy

```
uv pip install -e ".[test]"
pytest                   # KRS_LIVE=1 dodaje test na prawdziwym API KRS
```
