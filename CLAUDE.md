# Kontekst dla sesji Claude

Interaktywny model zasięgu syren dla obszaru KM PSP Jelenia Góra: miasto Jelenia Góra (0261)
i powiat karkonoski (0206), w `src/soia/live`. Repozytorium powstało 2026-12-29 z kopii
`merkato/soia-live-2403` (powiat cieszyński) z pełną historią. Reszta to krajowa analiza
KG PSP (KGPSP/soia-analiza-zasiegu).

- Uruchomienie na Windows: `powershell -ExecutionPolicy Bypass -File .\uruchom.ps1`, port 8001
  (model cieszyński używa 8000, oba mogą działać naraz)
- Instrukcja: `docs/how-to/model-interaktywny-powiatu.md`
- Metoda i jej ograniczenia: `docs/explanation/model-terenowy-powiatu.md`
- Testy: `uv sync --extra dev --extra live`, potem `uv run pytest` i `uv run ruff check src tests tools`

## Stan i następne kroki

1. Dane w `data/live/0206-0261`: NMT pokrywa oba powiaty (99,95% i 100%), las i budynki z BDOT10k,
   ewidencja poprawiona 2026-12-31. Pełny model: 85,9%, głos z syren cyfrowych: 80,5%.
2. Trwałe poprawki ewidencji: `data/corrections/live/*.csv` (format nakładki krajowej), nakładane przez
   `prepare` i `soia live sirens`; plików wydania z Zenodo nie zmieniaj. Plik powstał z inwentaryzacji
   KM PSP z 10.2026 i odpowiedzi KM PSP z 31.12.2026: moc silnika syren analogowych jest przeliczona
   na profil jak w V9. Warstwa „V10 krajowy” to opublikowany raster, sprzed poprawek.
   Do potwierdzenia: czy 600 W w Ścięgnach to moc silnika (w modelu profil 300 W).
3. Po `prepare` uruchom `terrain`, `cover`, `models`, `noise`, a potem dopisz do `meta.json` nazwy rodzajów
   syren: `"siren_kinds": {"analogowa": "mechaniczna", "cyfrowa": "elektroniczna"}`.
   Hałas tła + 15 dB i głos: `noise.py`; poziomy tła to założenia, nie pomiar.
4. Usługa WCS NMT bywa niedostępna, a przy kaflach 10 km po cichu zwraca zera w części
   obszaru, dlatego kafel ma 4 km. Za granicą z Czechami teren uzupełnia Copernicus 30 m.
5. Model wymaga kalibracji pomiarami przy kilku syrenach. Pomiary wpisuje się w aplikacji
   (`measurements.py`); dopasowania parametrów do nich jeszcze nie ma.
6. Ta wersja jest dla jednej osoby: bez kont, logowania, panelu administratora i paczek. Są one tylko
   w `merkato/soia-live-2403`. Przy przenoszeniu zmian stamtąd pomijaj `accounts.py`, `admin.*`, `login.*`,
   `deploy/syreny.*` i `deploy/wiele.yml`. `areas.py` jest tu skrócony do jednego zestawu, ale ścieżki
   `/api/areas/{kod}` zostają, żeby pozostały kod był wspólny. Przeniesiono stan `e1d8a51` (2026-12-31).
7. Wdrożenie na serwer: `deploy/compose.yml` (Caddy, HTTPS, hasło).
