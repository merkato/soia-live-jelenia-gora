# Model terenowy powiatu

> Wszystkie wyniki na tej stronie dotyczą obszaru KM PSP Jelenia Góra: miasta Jelenia Góra
> (0261) i powiatu karkonoskiego (0206).

Model krajowy V10 liczy pole swobodne i odejmuje karę zależną tylko od komórki,
w której stoi odbiorca. Model powiatowy śledzi całą drogę dźwięku nad terenem.

## Wzór

Struktura odpowiada ISO 9613-2 dla jednego pasma zastępczego 500 Hz:

```text
L = SPL30 - 20 log10(d / 30) - A_atm - max(A_gr, D_z) - min(A_fol + A_hous, 15 dB)
```

| Składnik | Znaczenie | Wartość |
|---|---|---|
| `SPL30` | profil mocy, jak w V10 | 103 / 109 / 112 / 115 dB(A) |
| `d` | odległość w przestrzeni, z różnicą wysokości | min. 30 m |
| `A_atm` | pochłanianie w powietrzu | 1,9 dB/km (10°C, 70%) |
| `A_gr` | wpływ gruntu, zależny od średniej wysokości toru | 0–4,8 dB |
| `D_z` | dyfrakcja na grzbietach (górna otoczka profilu) | do 20 dB, przy kilku krawędziach do 25 dB |
| `A_fol` | las przy syrenie i przy odbiorcy | 0,05 dB/m, do 10 dB |
| `A_hous` | zabudowa w ostatnich 500 m | do 10 dB |

Syrena jest na wysokości montażu, odbiorca 1,5 m nad ziemią. Profil próbkowany
jest co 10 m, wynik ma siatkę 25 m. O zasięgu w komórce decyduje najgłośniejsza
syrena po uwzględnieniu tłumienia; poziomów się nie sumuje. Uwzględniane są
syreny do 10 km poza granicą obszaru.

## Różnice wobec V10

- rzeźba terenu, wysokość montażu i powietrze wpływają na wynik;
- las tłumi tylko jako zwarty kompleks: w obszarze lasy i zagajniki z BDOT10k, w buforze
  WorldCover z co najmniej 75% drzew w oknie 90 m;
- nie ma stałej kary 10 dB za budynek w komórce, zastępuje ją gęstość zabudowy;
- syrena dominująca jest wybierana po tłumieniu, a nie przed nim.

Wyników obu modeli nie należy mieszać w jednym zestawieniu.

## Wynik dla Jeleniej Góry i powiatu karkonoskiego

Stan z 2026-12-31: 135 syren (70 w obszarze i 65 do 10 km od niego), 139 048 mieszkańców. Ewidencję
poprawiono według inwentaryzacji i odpowiedzi KM PSP Jelenia Góra (`data/corrections/live`).
Teren: NMT GUGiK, las i zabudowa: BDOT10k. Udział ludności w zasięgu co najmniej 65 dB(A):

| Model | Udział |
|---|---:|
| pełny model terenowy | 85,9% |
| V10 z karami BDOT10k | 67,7% |
| głos z syren cyfrowych, model terenowy | 80,5% |

| Gmina | Pełny model | Głos |
|---|---:|---:|
| Jelenia Góra | 97,5% | 96,1% |
| Piechowice | 94,9% | 93,9% |
| Karpacz | 86,1% | 86,1% |
| Szklarska Poręba | 86,0% | 86,0% |
| Mysłakowice | 76,9% | 76,3% |
| Jeżów Sudecki | 75,2% | 55,9% |
| Kowary | 66,3% | 47,9% |
| Podgórzyn | 62,3% | 53,5% |
| Stara Kamienica | 54,8% | 13,9% |
| Janowice Wielkie | 33,6% | 33,6% |

Na ewidencji z wydania krajowego, bez poprawek, pełny model dawał 87,8%, a V10 z karami BDOT10k 80,1%.
Moc silnika syren analogowych jest teraz przeliczona na profil głośności tak jak w V9, dlatego wynik spadł
mimo większej liczby syren. Warstwa „V10 krajowy” to opublikowany raster (77,8%) i nadal opisuje
ewidencję sprzed poprawek, więc nie należy jej porównywać wprost z pozostałymi wynikami.

Zestaw odtwarza opublikowaną analizę krajową: zasięg swobodny V10 w każdej komórce,
54 z 55 luk V12 i wszystkich 10 kandydatów V13. Brakująca luka ma w publikacji ludność 0.

## Wrażliwość wyniku

Udział ludności w zasięgu co najmniej 65 dB(A) po zmianie jednego założenia:

| Wariant | Udział | Zmiana |
|---|---:|---:|
| pełny model | 85,9% | |
| bez pochłaniania w powietrzu | 93,1% | +7,2 p.p. |
| bez lasu i zabudowy | 92,5% | +6,6 p.p. |
| bez zabudowy | 90,7% | +4,8 p.p. |
| bez lasu | 88,3% | +2,4 p.p. |
| teren płaski | 86,3% | +0,4 p.p. |

Wariant bez powietrza ma `air_db_per_km = 0`, a pozostałe mają wyzerowane odpowiednie rastry.

Średnia dla obszaru ukrywa duże różnice między gminami:

| Gmina | Pełny model | Bez powietrza | Bez lasu i zabudowy | Teren płaski |
|---|---:|---:|---:|---:|
| Jelenia Góra | 97,5% | 99,7% | 99,7% | 97,2% |
| Piechowice | 94,9% | 98,5% | 98,3% | 99,0% |
| Karpacz | 86,1% | 93,9% | 98,7% | 84,0% |
| Szklarska Poręba | 86,0% | 93,1% | 99,0% | 87,7% |
| Mysłakowice | 76,9% | 94,4% | 89,2% | 76,3% |
| Jeżów Sudecki | 75,2% | 86,4% | 81,5% | 77,6% |
| Kowary | 66,3% | 79,7% | 87,9% | 69,8% |
| Podgórzyn | 62,3% | 79,4% | 72,7% | 63,3% |
| Stara Kamienica | 54,8% | 81,5% | 66,6% | 54,4% |
| Janowice Wielkie | 33,6% | 47,1% | 47,6% | 33,1% |

- **Jelenia Góra i Piechowice** mają ponad 94% przy każdym założeniu.
- **Szklarska Poręba i Karpacz** zależą najmocniej od lasu. Sam las obniża wynik Szklarskiej Poręby
  o 12,0 p.p., a Karpacza o 11,4 p.p.
- **Kowary** zależą najmocniej od zabudowy, która obniża wynik o 17,9 p.p.
- **Stara Kamienica, Mysłakowice i Podgórzyn** zależą najmocniej od pochłaniania w powietrzu,
  czyli od zasięgu na dużych odległościach.
- **Janowice Wielkie** pozostają poniżej 48% w każdym wariancie. Mają jedną syrenę, więc niski wynik
  nie wynika z jednego założenia modelu.

Wpływ rzeźby w skali obszaru się znosi: grzbiety tłumią, a tor biegnący wysoko nad ziemią
traci mniej na gruncie. Lokalnie działa w obie strony: rzeźba obniża wynik Piechowic o 4,1 p.p.
i Kowar o 3,5 p.p., a podnosi wynik Karpacza o 2,1 p.p.

Wpływ źródeł danych na pełny model policzono 2026-12-29, przed poprawkami ewidencji:

| Teren | Las | Zabudowa | Udział |
|---|---|---|---:|
| Copernicus | WorldCover | OSM | 82,6% |
| NMT GUGiK | WorldCover | OSM | 83,0% |
| NMT GUGiK | WorldCover | BDOT10k | 83,5% |
| Copernicus | BDOT10k | BDOT10k | 87,5% |
| NMT GUGiK | BDOT10k | BDOT10k | 87,8% |

Spośród źródeł najwięcej zmienia las (+4,3 p.p.). WorldCover umieszczał w zwartym lesie 10,7%
mieszkańców, a BDOT10k 0,2%. Prawie cała różnica to miejsca, gdzie BDOT10k nie ma ani lasu,
ani zadrzewień, najpewniej ogrody. Zieleń przy domach też trochę tłumi, więc wynik może być
zawyżony. Najmocniej dotyczy to Karpacza i Szklarskiej Poręby.

Wartość bezwzględna zależy głównie od pochłaniania w powietrzu oraz tłumienia lasu
i zabudowy, dlatego model wymaga kalibracji pomiarami przy kilku syrenach. Najwięcej
wniosą pomiary w Szklarskiej Porębie i Karpaczu (zieleń przy domach) oraz w Mysłakowicach
i Starej Kamienicy (duże odległości). Do porównywania wariantów model nadaje się lepiej
niż do deklarowania pokrycia.

## V10 na danych BDOT10k

Wzór V10 jest bez zmian; pole swobodne ma ten sam zasięg co opublikowany
raster w każdej komórce obszaru.
Kary dB z V10 przypisano do rodzajów BDOT10k (`COVER_LOSS_DB` w `national.py`):

| BDOT10k | Kara |
|---|---:|
| las, zagajnik | 10 dB |
| zabudowa przemysłowa, teren techniczny, wyrobisko | 8 dB |
| zabudowa handlowo-usługowa | 7 dB |
| zabudowa jednorodzinna i wielorodzinna | 6 dB |
| zadrzewienie, krzewy | 5 dB |
| sad, plantacja, szkółka roślin | 4 dB |
| pozostała zabudowa | 3 dB |
| trawy, ogródki działkowe | 1,5 dB |
| uprawy, drogi i kolej, place | 1 dB |
| piaski i żwiry | 0,5 dB |
| wody | 0 dB |

Do tego 10 dB, gdy komórki 100 m dotyka jakikolwiek budynek. To przypisanie jest decyzją
tego projektu. O karze decyduje rodzaj zajmujący największą część komórki; oryginał brał
ostatni obiekt z pliku OSM. Na ewidencji z wydania krajowego
udział ludności co najmniej 65 dB(A) rośnie przez to z 77,8% do 80,1%.

## Propozycje nowych miejsc

**Metoda V13** jest przeniesiona z krajowych skryptów: luki poniżej 65 dB w strefach
powodziowych ISOK, punktacja V12, najbliższy budynek publiczny OSM do 2 km i moc z tabeli.
Na opublikowanym rastrze V10 odtwarza wszystkich 10 kandydatów z wydania 2026.05 i 54 z 55 luk.
V13 nie liczy zasięgu nowej syreny.

**Dobór dla wszystkich mieszkańców** liczy modelem terenowym zasięg każdego miejsca i wybiera
kolejno te, które dodają najwięcej osób (co najmniej 65 dB(A)). Miejsca to budynki publiczne
z BDOT10k (remizy, urzędy, szkoły, domy kultury i podobne, jedno na 100 m) oraz maszty tam,
gdzie co najmniej 30 osób poza zasięgiem mieszka dalej niż 1 km od takiego budynku.
Dobór nie zna własności, zasilania, stanu dachu ani uciążliwości hałasu dla sąsiadów.

Na życzenie dochodzą **obiekty zamieszkania zbiorowego** (kategoria ZL V i podobne): hotele, sanatoria,
schroniska, domy wypoczynkowe, pensjonaty, internaty i domy dziecka z BDOT10k. Brane są budynki od 200 m²,
jeden na 200 m i tylko tam, gdzie w promieniu 200 m nie ma budynku publicznego. Dane o ludności obejmują
stałych mieszkańców. Turystów model nie liczy, więc korzyść dla nich nie jest widoczna w wynikach.

**Rozmieszczenie określonej liczby syren** szuka miejsc w gminie, powiecie albo całym obszarze i liczy
tylko mieszkańców tego terenu. Zaczyna od doboru zachłannego, a potem przestawia syreny, dopóki przybywa
osób w zasięgu. W testach na małych zadaniach wynik był najwyżej o 3% gorszy od najlepszego możliwego.

## Hałas tła i komunikaty głosowe

Progi 65, 70 i 75 dB(A) nie zależą od miejsca. Wytyczne CNBOP-PIB z 2026 r., za PN-EN ISO 7731,
wymagają, by sygnał był głośniejszy od średniego hałasu tła o co najmniej 15 dB(A). Model
sprawdza to w każdej komórce 25 m, z tłem zależnym od rodzaju terenu w BDOT10k (`noise.py`):

| Teren | Przyjęte tło | Potrzebny sygnał |
|---|---:|---:|
| pola, łąki, lasy i wody | 45 dB(A) | 60 dB(A) |
| zabudowa jednorodzinna i rozproszona | 50 dB(A) | 65 dB(A) |
| zabudowa wielorodzinna i usługi | 55 dB(A) | 70 dB(A) |
| przemysł, składy i tereny techniczne | 60 dB(A) | 75 dB(A) |
| do 50 m od drogi zbiorczej | 60 dB(A) | 75 dB(A) |
| do 100 m od drogi głównej lub szybszej | 65 dB(A) | 80 dB(A) |

**Te poziomy i odległości są założeniem tego projektu, a nie pomiarem ani wymaganiem CNBOP.**
Użytkownik może je zmienić. Punkty odniesienia:

- [Dz.U. 2014 poz. 112](https://eli.gov.pl/api/acts/DU/2014/112/text.html): dopuszczalny hałas w dzień
  to 50 dB (zabudowa jednorodzinna) i 55 dB (wielorodzinna) od źródeł innych niż drogi oraz
  61 i 65 dB od dróg. To limity, a nie zmierzone poziomy;
- [EPA 550/9-74-004](https://www.nonoise.org/library/levels74/levels74.htm), dane z USA z 1974 r.: poza
  miastem 35–50 dB, spokojne przedmieścia około 50 dB, zwykłe około 55 dB (wskaźnik dobowy Ldn).

Drogi mają pierwszeństwo przed zabudową, a główne przed zbiorczymi. Kolej, lotniska, wiatr i pora
dnia nie są uwzględnione; w nocy tło jest zwykle niższe.

**Komunikat głosowy** nadają tylko syreny cyfrowe, więc jego zasięg liczy się z samych syren, które
w ewidencji mają rodzaj „cyfrowa”. Przyjęto dla głosu ten sam poziom przy 30 m co dla sygnału
alarmowego, a mowa bywa cichsza, więc wynik jest raczej górną granicą. Słyszalny głos nie musi
być zrozumiały: o tym decyduje wskaźnik STI (według CNBOP średnio co najmniej 0,50), którego
ten model nie liczy.

Oba kryteria dotyczą osób na zewnątrz budynków.

## Porównanie z pomiarami

Od zmierzonego poziomu odejmowany jest energetycznie hałas tła:
`10·log10(10^(L/10) − 10^(B/10))`. Pomiar mniej niż 3 dB powyżej tła jest pomijany. Wynik porównuje się
z poziomem modelu w tej samej komórce 25 m, dla zmierzonej syreny z ewidencji, a przy próbie ogólnej dla
najgłośniejszej z nich (model nie sumuje syren, więc przy kilku podobnie głośnych może zaniżać do kilku dB).

Pokazywane są średnia różnica i odchylenie standardowe, osobno dla sygnału i głosu, a dla sygnału także
według odległości i rodzaju terenu. Pominięte są punkty, w których model nie podaje poziomu. Są to zwykle
miejsca, gdzie model może zaniżać, więc przy wielu takich punktach średnia jest przesunięta. Parametry
modelu nie są na razie dopasowywane do pomiarów.

## Ograniczenia

- brak wiatru, inwersji, odbić i charakterystyki kierunkowej syren;
- jedno pasmo zamiast widma konkretnej syreny;
- wysokość wszystkich proponowanych syren przyjęto jako 12 m, bo źródła jej nie podają;
- ISO 9613-2 podaje dokładność do 1 km; dalej wynik jest ekstrapolacją;
- model planistyczny nie zastępuje pomiaru w terenie.
