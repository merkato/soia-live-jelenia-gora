# Interaktywny model powiatu (SOIA live)

Aplikacja WWW dla powiatu lub kilku sąsiednich powiatów, domyślnie karkonoskiego i Jeleniej Góry
(`0206` i `0261`, obszar działania KM PSP Jelenia Góra). Pozwala
wyłączać i zmieniać istniejące syreny, dodawać nowe oraz włączać propozycje
z analizy V13. Po każdej zmianie mapa i liczba mieszkańców przeliczają się od razu.

Gotowe dane są w repozytorium, w `data/live/0206-0261` (ok. 27 MB): teren NMT GUGiK, las
i budynki BDOT10k oraz dane do propozycji miejsc. Poniższe polecenia `terrain`, `cover`
i `models` są potrzebne tylko po [zbudowaniu zestawu od zera](#przygotowanie-danych-od-zera).

## Uruchomienie na własnym komputerze

Pierwszy raz z Dockerem? Skorzystaj z
[instrukcji krok po kroku dla Windows 11](../tutorials/uruchomienie-windows.md).

Wymagany jest Docker z Compose i ok. 8 GB wolnego dysku (obraz, warstwy
budowania i pobrany model terenu). Docker Desktop domyślnie trzyma obrazy na dysku C;
miejsce zmienia się w Settings, Resources, Disk image location.

W Windows jeden skrypt buduje obraz, próbuje podmienić teren na NMT GUGiK
i otwiera aplikację w przeglądarce:

```powershell
powershell -ExecutionPolicy Bypass -File .\uruchom.ps1
```

To samo krok po kroku, w katalogu repozytorium:

```bash
docker compose -f deploy/local.yml build
```

```bash
docker compose -f deploy/local.yml up
```

Interfejs działa pod adresem `http://localhost:8001` i nie jest widoczny z sieci.

Popup syreny na mapie i lista „Włączone syreny” podają jej rodzaj i właściciela. Ewidencja
zna tylko podział na syreny analogowe i cyfrowe: analogowe są opisane jako mechaniczne,
a cyfrowe jako elektroniczne. Pole wyszukiwania nad listą przyjmuje też rodzaj i właściciela.

## Podmiana terenu na NMT GUGiK

Początkowy zestaw używa Copernicus DEM GLO-30, który opisuje powierzchnię razem
z częścią koron drzew i budynków. Do decyzji lokalizacyjnych należy użyć NMT.
Źródło jest zawsze widoczne pod tytułem aplikacji.

Najpierw próba na wycinku 2 km. Niczego nie zmienia w danych:

```bash
docker compose -f deploy/local.yml run --rm app check
```

Prawidłowy wynik ma `"nmt": "ok"`, pokrycie bliskie 100% i różnicę wysokości
rzędu kilku metrów. Wtedy pełna podmiana (ok. 150 MB pobierania):

```bash
docker compose -f deploy/local.yml run --rm app terrain
```

Przy niepełnym pokryciu powiatu lub błędzie usługi dane pozostają bez zmian.
Przerwane pobieranie wznawia się od brakujących kafli. Wynik zatwierdź w Git:

```bash
git add data/live/0206-0261 && git commit -m "Teren: NMT GUGiK"
```

## Podmiana lasu i zabudowy na BDOT10k

Po każdym `soia live prepare` podmień las i budynki na BDOT10k (ok. 100 MB pobierania, serwer bywa wolny):

```bash
docker compose -f deploy/local.yml run --rm app cover
```

Podmiana obejmuje tylko powiat, bo paczka GUGiK kończy się na jego granicy. W buforze
zostają WorldCover i OpenStreetMap. Paczka zostaje w `data/cache/live/bdot10k`; aby pobrać
nowszą, usuń ją i uruchom polecenie ponownie. Aplikacja wczytuje dane przy starcie.

## Panel boczny

Kliknij nagłówek grupy, np. „Nowa syrena”, aby ją zwinąć lub rozwinąć. „Zwiń wszystkie” zostawia
same nagłówki i główny wynik. Przeglądarka pamięta układ na danym komputerze.

## Poprawki ewidencji

Zmiany potwierdzone przez KM PSP są w `data/corrections/live/km-psp-jelenia-gora-2026-10.csv`, w formacie
eksportu CSV z dodatkową kolumną `reason`. Plików wydania krajowego nie zmieniaj. `soia live prepare` nakłada
poprawki sam, a gotowy zestaw odświeża polecenie (za pierwszym razem pobiera wydanie krajowe):

```bash
docker compose -f deploy/local.yml run --rm app sirens
```

## Propozycje nowych miejsc i V10 z BDOT10k

Po każdym `soia live prepare` dodaj potrzebne dane poleceniem
(z wydania krajowego pobiera tylko raster stref powodziowych i listę budynków, do 25 MB):

```bash
docker compose -f deploy/local.yml run --rm app models
```

W sekcji „Propozycje miejsc” są cztery sposoby wyboru:

- **Analiza krajowa V13, opublikowana**: kandydaci z wydania 2026.05, bez zmian;
- **Metoda V13 na danych BDOT10k**: ta sama metoda dla bieżącego scenariusza. Szuka tylko
  w strefach powodziowych, a liczba osób to ludność luki, nie policzony zasięg;
- **Dla wszystkich mieszkańców**: miejsca, które w modelu terenowym obejmą najwięcej osób
  spoza zasięgu, dla wybranej mocy i liczby syren. Pierwsze liczenie dla danej mocy trwa
  do minuty, następne ułamek sekundy;
- **Rozmieść określoną liczbę syren**: wskaż gminę, powiat albo cały obszar i podaj, ile syren
  jakiej mocy jest do zamontowania. Zamiast liczby można wpisać budżet; program przeliczy go na
  syreny 600 W po 40 000 zł. Wynik podaje zasięg wskazanego terenu przed zmianą i po niej.

W dwóch ostatnich trybach można dołączyć hotele, pensjonaty, internaty i inne obiekty zamieszkania
zbiorowego (ZL V). Zwykle są prywatne, więc montaż wymaga zgody właściciela.

Dodaną lub proponowaną syrenę można na chwilę **wyłączyć** i włączyć ponownie: w okienku na mapie albo
na liście „Zmiany”. Zostaje w zapisanej analizie, ale nie wpływa na wyniki, raport ani koszty. Eksport CSV
pomija takie syreny.

Trzy przeliczane tryby uwzględniają zmiany w scenariuszu. Warstwa „V10 z BDOT10k” pokazuje
model krajowy z karami według BDOT10k i też reaguje na zmiany.

## Hałas tła i komunikaty głosowe

Pod głównym wynikiem są trzy dodatkowe: ilu mieszkańców słyszy sygnał ponad hałasem tła, ilu ma
w zasięgu głos z syren cyfrowych i ilu słyszy ten głos ponad tłem. Te same kryteria można wybrać
w polu „Ludność w zasięgu”, wtedy dotyczy ich też tabela gmin. Na mapie służą do tego warstwy
„Ponad tłem” i „Głos”.

Poziomy tła zmienia się w „Zakładany hałas tła” (całe dB, od 40 do 80). Własne poziomy zapisują
się razem z analizą i trafiają do raportu. Eksport CSV ich nie obejmuje.

Zestaw `0206-0261` ma już potrzebne dane. Po ponownym `soia live prepare` dodaj je poleceniem:

```bash
docker compose -f deploy/local.yml run --rm app noise
```

## Pomiary w terenie

Sekcja „Pomiary” porównuje zmierzoną głośność syren z modelem. Punkt wskazuje się na mapie albo
przyciskiem **Użyj mojego położenia** (w telefonie działa tylko pod adresem z HTTPS).

Przy pomiarze:

- mikrofon ustaw 1,5 m nad ziemią i odczytaj poziom równoważny LAeq w dB(A) w czasie emisji, np. przez 30 s;
- hałas tła zmierz w tym samym miejscu tuż przed uruchomieniem syreny. Program odejmie go od
  wyniku, a gdy różnica jest mniejsza niż 3 dB, pominie pomiar w porównaniu;
- wskaż syrenę, która działała, albo „wszystkie naraz” przy próbie ogólnej;
- dla jednej syreny wybierz miejsca w odległości 25, 50, 75 i 100% jej zasięgu, w różnych kierunkach.
  Zapisz też wiatr, temperaturę i wilgotność (zalecenia CNBOP-PIB z 2026 r.).

**Pomiar − model** ze znakiem minus oznacza, że model zawyża. Liczba na znaczniku to różnica w dB:
czerwona, gdy model zawyża o ponad 3 dB, niebieska, gdy zaniża. Porównanie zawsze używa syren
z ewidencji, więc zmiany w scenariuszu go nie zmieniają. Pomiary nie korygują modelu samoczynnie.

Pomiary leżą w tej samej bazie co analizy i przetrwają aktualizację aplikacji. **Import CSV** czyta plik o takich kolumnach jak eksport; wymagane są
`siren` (`*` to wszystkie syreny), `measured_at` (`2027-01-15T12:00`), `lat`, `lon` i `level_db`.
Pomiary już zapisane są przy imporcie pomijane.

## Zapisywanie analiz

Sekcja „Zapisane analizy” przechowuje dodane, wyłączone i zmienione syreny pod własną nazwą.

- **Zapisz** nadpisuje otwartą analizę, a przy nowej pyta o nazwę. **Zapisz jako nową** tworzy
  osobny wariant, a **Nowa analiza** wraca do stanu z ewidencji.
- Kliknięcie nazwy na liście otwiera analizę. **Kopiuj link** daje jej stały adres.
- Zapis jest w wolumenie Dockera `state`. Przeżywa restart i przebudowę kontenera oraz
  aktualizację kodu. Usuwa go `docker compose down -v`, usunięcie wolumenu lub reset Docker Desktop,
  dlatego ważne analizy zachowaj też jako plik przyciskiem **Eksport CSV**.
- Niezapisana praca zostaje w przeglądarce, także po jej zamknięciu, ale tylko na tym komputerze
  i pod tym samym adresem.
- Zapis nie obejmuje wyników, tylko zmiany. Po aktualizacji danych lub modelu zasięg liczy się
  od nowa i może się różnić. Zmiany dotyczące syren, których nie ma już w ewidencji, są pomijane
  z komunikatem.
- Nie zapisują się: wybrana warstwa, próg, położenie mapy ani propozycje niewłączone do scenariusza.

## Raport PDF

Przycisk **Pobierz raport PDF** tworzy raport z bieżącego scenariusza, także niezapisanego:

- pokrycie według modelu terenowego, V10 krajowego i V10 z BDOT10k, dla obszaru i gmin;
- warianty rozbudowy: scenariusz z propozycjami V13 (opublikowanymi i policzonymi na BDOT10k)
  oraz z doborem dla wszystkich mieszkańców;
- słyszalność ponad hałasem tła i zasięg głosu z syren cyfrowych, z mapami i przyjętymi poziomami;
- pomiary w terenie, jeśli są: średnią różnicę, wykres, tabelę i mapę punktów;
- mapę pokrycia, mapę zmian, mapy V10 i mapę skutków każdej listy propozycji;
- liczbę syren i sposób montażu w gminach (na budynku lub poza nim, oszacowane z BDOT10k);
- szacunkowe koszty scenariusza i wariantów, także według gmin;
- krzywe Pareto: koszt narastająco i liczba mieszkańców. Dla nowych syren trzy listy (dobór i obie V13),
  z efektem według modelu terenowego i według V10; osobno osprzęt GSM;
- listę zmian, syren w obszarze, ograniczenia i źródła.

Koszty używają stawek z „Analizy kierunkowej SOiA” KG PSP: 40 000 zł za nową syrenę i 5 000 zł
za integrację syreny bez GSM (stałe `NEW_SIREN_PLN` i `GSM_PLN` w `report.py`). Wymiana na
większą moc jest liczona jak nowa syrena, co jest założeniem tego projektu.

Próg pochodzi z góry panelu, a liczba, moc, maszty i obiekty ZL z sekcji „Propozycje miejsc” (na początku
5 miejsc po 900 W). Pierwszy raport trwa do minuty, bo liczy dobór miejsc. Mapy mają jako tło
cieniowany teren z danych aplikacji, więc raport nie wymaga internetu.

## Wdrożenie na serwerze (np. OVH)

Wymagania: Docker z Compose, 2 GB RAM, 10 GB wolnego dysku, rekord DNS `A`
subdomeny wskazujący serwer oraz otwarte porty 80 i 443. Certyfikat HTTPS
uzyskuje i odnawia Caddy. Dane powiatu są wbudowane w obraz.

```bash
cd deploy && cp .env.example .env
```

```bash
docker run --rm -it caddy:2.10-alpine caddy hash-password
```

Wpisz domenę, użytkownika i hash (w apostrofach) do `deploy/.env`, a potem:

```bash
docker compose up -d --build
```

Cała aplikacja jest za hasłem. Zapisane analizy są w wolumenie `state` i są wspólne:
kto ma hasło, widzi je wszystkie, może je nadpisać i usunąć. Działa jeden proces aplikacji,
bo wyniki scenariuszy są trzymane w jego pamięci.

## Przygotowanie danych od zera

`soia live prepare --teryt KOD` buduje zestaw od zera. Pobiera ok. 2 GB
i potrzebuje ok. 5 GB w `data/cache/live`. Wymaga instalacji
`uv sync --extra live`.

Sąsiednie powiaty można połączyć w jeden zestaw, np. miasto i otaczający je powiat:

```bash
soia live prepare --teryt 0261 0206 --name "KM PSP Jelenia Góra"
```

Zestaw trafia do `data/live/0206-0261`, domyślnego katalogu pozostałych poleceń.
Uruchom je w tej kolejności:

```bash
soia live terrain
```

```bash
soia live cover
```

```bash
soia live models
```

```bash
soia live noise
```

```bash
soia live serve
```

Dla innego obszaru dodaj do każdego z nich `--data data/live/KOD`.

Syreny, luki i propozycje są wtedy liczone wspólnie, bez podziału na granicy powiatów.
Tabela gmin pokazuje dodatkowo sumę każdego powiatu ziemskiego. Pokrycie terenu i zgodność
zabudowy z BDOT10k są sprawdzane osobno dla każdego powiatu. Powiaty oddalone od siebie
o więcej niż 20 km wymagają osobnych zestawów.

## Wymiana z raportem JST

Eksport CSV ma format z `docs/reference/inventory-updates.schema.json`, więc plik
można podać do `soia analyze --inventory-updates`. Import przyjmuje ten sam format.

Metodę obliczeń opisuje [model terenowy powiatu](../explanation/model-terenowy-powiatu.md).
