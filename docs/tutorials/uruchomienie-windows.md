# Uruchomienie na Windows 11, krok po kroku

Instrukcja dla osoby, która nie używała wcześniej Dockera. Na końcu w przeglądarce otworzy
się mapa zasięgu syren dla Jeleniej Góry i powiatu karkonoskiego. Aplikacja działa tylko
na Twoim komputerze i nie jest widoczna w sieci.

## Co jest czym

- **GitHub Desktop** pobiera pliki projektu na komputer, a później ich aktualizacje.
- **Docker Desktop** uruchamia aplikację w **kontenerze**, czyli w zamkniętym środowisku,
  które ma już w sobie wszystkie potrzebne programy. Nie musisz instalować nic więcej.
- **Obraz** to gotowy wzorzec, z którego Docker tworzy kontener. Buduje się go raz.
- **Terminal** to okno, w którym wpisuje się polecenia. Tutaj wystarczy je wkleić.

## Zanim zaczniesz

- Zainstalowane programy GitHub Desktop i Docker Desktop.
- Ok. 20 GB wolnego miejsca na dysku.
- Stałe połączenie z internetem. Za pierwszym razem pobiera się ponad 2 GB danych.

Pierwsze uruchomienie (kroki 1–5) może zająć nawet kilka godzin, bo zależy od szybkości
łącza i serwerów z danymi. Większość tego czasu to czekanie. Następnym razem wystarczy
[jedno polecenie](#następne-uruchomienia).

## Krok 1. Pobierz projekt

1. Otwórz GitHub Desktop. Jeśli prosi o logowanie, możesz je pominąć, bo projekt jest publiczny.
2. Wybierz **File**, potem **Clone repository…** i zakładkę **URL**.
3. W pierwszym polu wklej adres:

   ```text
   https://github.com/merkato/soia-live-jelenia-gora
   ```

4. W polu **Local path** wpisz `C:\soia\soia-live-jelenia-gora`. Nie wybieraj folderu
   w OneDrive, bo zacząłby wysyłać do chmury kilka gigabajtów danych.
5. Kliknij **Clone** i poczekaj na koniec.

## Krok 2. Włącz Dockera

1. Uruchom **Docker Desktop** z menu Start. Za pierwszym razem zaakceptuj warunki.
   Logowanie można pominąć.
2. Poczekaj, aż w lewym dolnym rogu okna pojawi się **Engine running**.

Okno możesz zminimalizować, ale Docker musi działać przez cały czas korzystania z aplikacji.

## Krok 3. Otwórz terminal w folderze projektu

1. W GitHub Desktop wybierz **Repository**, potem **Show in Explorer**. Otworzy się folder
   projektu. Jest w nim m.in. plik `uruchom.ps1`.
2. Kliknij prawym przyciskiem myszy puste miejsce w folderze i wybierz **Otwórz w terminalu**.
3. Pojawi się okno, w którym ostatni wiersz wygląda tak:

   ```text
   PS C:\soia\soia-live-jelenia-gora>
   ```

Polecenia z następnych kroków kopiuj po jednym. Wklejasz je skrótem **Ctrl+V**, a uruchamiasz
klawiszem **Enter**. Polecenie jest skończone, gdy znów pojawi się wiersz zaczynający się
od `PS C:\`. Dopiero wtedy wklej następne.

Sprawdź, czy Docker odpowiada:

```powershell
docker version
```

Jeśli na liście widać część **Client** i część **Server**, wszystko działa.

## Krok 4. Przygotuj dane (tylko raz)

Najpierw zbuduj obraz aplikacji:

```powershell
docker compose -f deploy/local.yml build
```

Potem pobierz granice, syreny, ludność i teren. To najdłuższe polecenie. Przez wiele minut
może nic nie wypisywać, nie zamykaj wtedy okna:

```powershell
docker compose -f deploy/local.yml run --rm app prepare --teryt 0206 0261 --name "KM PSP Jelenia Góra" --terrain copernicus
```

Las i budynki z bazy GUGiK:

```powershell
docker compose -f deploy/local.yml run --rm app cover
```

Dane do propozycji nowych miejsc na syreny:

```powershell
docker compose -f deploy/local.yml run --rm app models
```

Każde z trzech ostatnich poleceń kończy się krótkim podsumowaniem w nawiasach `{ }`.
Jeśli któreś zakończy się błędem, np. po zerwaniu połączenia, uruchom je jeszcze raz.
Pliki pobrane w całości nie będą pobierane ponownie.

## Krok 5. Uruchom aplikację

```powershell
powershell -ExecutionPolicy Bypass -File .\uruchom.ps1
```

Skrypt pobierze dokładny model terenu GUGiK, uruchomi aplikację i otworzy ją w przeglądarce.
Gdy serwer GUGiK jest przeciążony, zobaczysz żółty komunikat, że teren nie został podmieniony.
Aplikacja i tak zadziała, z mniej dokładnym terenem. Uruchom skrypt ponownie innego dnia,
a spróbuje jeszcze raz.

Adres aplikacji, także do zapisania w zakładkach: <http://localhost:8001>

Pod tytułem strony jest podane źródło terenu. Do decyzji o lokalizacji syren powinno tam być
**NMT GUGiK**.

## Następne uruchomienia

Po ponownym włączeniu komputera uruchom Docker Desktop (krok 2), otwórz terminal (krok 3) i wklej:

```powershell
powershell -ExecutionPolicy Bypass -File .\uruchom.ps1
```

## Zatrzymanie

Zamknięcie przeglądarki ani terminala nie zatrzymuje aplikacji. Aby ją zatrzymać, wklej:

```powershell
docker compose -f deploy/local.yml down
```

Zapisane scenariusze zostają. Nie dopisuj do tego polecenia `-v`, bo to by je usunęło.

## Aktualizacja

1. W GitHub Desktop kliknij **Fetch origin**, a jeśli pojawi się **Pull origin**, kliknij także to.
2. Uruchom `uruchom.ps1` tak jak zwykle.

GitHub Desktop pokaże na liście zmian przygotowane dane z folderu `data/live`. To normalne.
Nie musisz nic z nimi robić, w szczególności nie klikaj **Discard changes**, bo to je usunie.

## Gdy coś nie działa

| Co widać | Co zrobić |
|---|---|
| `Docker nie działa` albo `error during connect` | Uruchom Docker Desktop i poczekaj na **Engine running**. |
| `docker` nie jest rozpoznawane jako polecenie | Zamknij terminal i otwórz nowy. Jeśli to nie pomoże, uruchom ponownie komputer. |
| Docker Desktop prosi o aktualizację WSL | Wklej w terminalu `wsl --update`, a potem uruchom ponownie Docker Desktop. |
| Docker Desktop zgłasza brak wirtualizacji | Trzeba ją włączyć w ustawieniach BIOS/UEFI komputera. Poproś informatyka. |
| `no such file or directory` przy `deploy/local.yml` | Terminal jest otwarty w innym folderze. Wróć do kroku 3. |
| `Brak danych w data/live/0206-0261` | Krok 4 nie został ukończony. Powtórz jego polecenia. |
| Port 8001 jest zajęty | Dopisz na końcu polecenia uruchamiającego ` -Port 8010`. Adres to wtedy `http://localhost:8010`. |
| Brak miejsca na dysku | W Docker Desktop: **Settings**, **Resources**, **Disk image location** można przenieść dane na inny dysk. |

W innych przypadkach skopiuj cały tekst z terminala i wyślij go osobie, która opiekuje się projektem.

## Co dalej

- [Możliwości aplikacji i pozostałe polecenia](../how-to/model-interaktywny-powiatu.md)
- [Jak liczony jest zasięg i czego model nie uwzględnia](../explanation/model-terenowy-powiatu.md).
  Model nie jest skalibrowany pomiarami, więc wyniki wskazują miejsca do sprawdzenia w terenie.
