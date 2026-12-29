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

1. Brak danych. Zbuduj `data/live/0206-0261`: `soia live prepare --teryt 0261 0206
   --name "KM PSP Jelenia Góra"` (ok. 2 GB pobierania), potem `terrain`, `cover`, `models`.
2. Kontrola po zbudowaniu: 65 syren w obszarze (31 w mieście, 34 w powiecie), 10 opublikowanych
   propozycji V13, ok. 109 km² i 627 km². Paczki BDOT10k obu powiatów nie powtarzają obiektów.
3. Usługa WCS NMT bywa niedostępna, a przy kaflach 10 km po cichu zwraca zera w części
   obszaru, dlatego kafel ma 4 km. Za granicą z Czechami teren uzupełnia Copernicus 30 m.
   `soia-live-2403` ma w `main` inną wersję pobierania, z warstwą EVRF2007. Przyda się,
   gdyby NMT nie pokrył całego obszaru.
4. Tabele w opisie metody dotyczą powiatu cieszyńskiego; po zbudowaniu danych policz własne.
5. Model wymaga kalibracji pomiarami przy kilku syrenach.
6. Wdrożenie na serwer: `deploy/compose.yml` (Caddy, HTTPS, hasło).
