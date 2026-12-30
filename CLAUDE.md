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

1. Dane w `data/live/0206-0261` zbudowano 2026-12-29 (`prepare`, `cover`, `models`, `terrain`):
   NMT pokrywa oba powiaty (99,95% i 100%), las i budynki z BDOT10k. Pełny model: 87,8%.
2. Kontrola zgodności z analizą krajową wypadła dobrze: 65 syren w obszarze, 54 z 55 luk V12
   (brakująca ma ludność 0), 10 z 10 kandydatów V13.
3. Usługa WCS NMT bywa niedostępna, a przy kaflach 10 km po cichu zwraca zera w części
   obszaru, dlatego kafel ma 4 km. Za granicą z Czechami teren uzupełnia Copernicus 30 m.
   `soia-live-2403` ma w `main` inną wersję pobierania, z warstwą EVRF2007. Przyda się,
   gdyby NMT nie pokrył całego obszaru.
4. Podgórzyn (21,4%) i Janowice Wielkie (52,3%) mają w ewidencji po jednej syrenie.
   Do potwierdzenia z KM PSP, czy ewidencja jest kompletna.
5. Model wymaga kalibracji pomiarami przy kilku syrenach.
6. Wdrożenie na serwer: `deploy/compose.yml` (Caddy, HTTPS, hasło).
