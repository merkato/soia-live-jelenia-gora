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

Stan z 2026-12-29: 130 syren (65 w obszarze i 65 do 10 km od niego), 139 048 mieszkańców.
Teren: NMT GUGiK, las i zabudowa: BDOT10k. Udział ludności w zasięgu co najmniej 65 dB(A):

| Model | Udział |
|---|---:|
| pełny model terenowy | 87,8% |
| model krajowy V10 na tych samych danych o ludności | 77,8% |
| V10 z karami BDOT10k | 80,1% |

| Gmina | Pełny model | V10 |
|---|---:|---:|
| Jelenia Góra | 99,2% | 94,2% |
| Piechowice | 97,8% | 91,8% |
| Kowary | 89,8% | 78,0% |
| Karpacz | 86,1% | 53,8% |
| Jeżów Sudecki | 82,0% | 59,3% |
| Mysłakowice | 78,8% | 52,1% |
| Stara Kamienica | 77,4% | 58,8% |
| Szklarska Poręba | 75,2% | 65,4% |
| Janowice Wielkie | 52,3% | 48,3% |
| Podgórzyn | 21,4% | 12,6% |

W Podgórzynie i Janowicach Wielkich ewidencja ma tylko po jednej syrenie. Zanim wynik
posłuży do decyzji, trzeba potwierdzić, że ewidencja jest tam kompletna.

Zestaw odtwarza opublikowaną analizę krajową: zasięg swobodny V10 w każdej komórce,
54 z 55 luk V12 i wszystkich 10 kandydatów V13. Brakująca luka ma w publikacji ludność 0.

## Wrażliwość wyniku

Udział ludności w zasięgu co najmniej 65 dB(A) po zmianie jednego założenia:

| Wariant | Udział | Zmiana |
|---|---:|---:|
| pełny model | 87,8% | |
| bez pochłaniania w powietrzu | 94,0% | +6,2 p.p. |
| bez lasu i zabudowy | 91,6% | +3,8 p.p. |
| bez zabudowy | 90,2% | +2,4 p.p. |
| bez lasu | 89,7% | +1,9 p.p. |
| teren płaski | 88,1% | +0,3 p.p. |

Wariant bez powietrza ma `air_db_per_km = 0`, a pozostałe mają wyzerowane odpowiednie rastry.

Średnia dla obszaru ukrywa duże różnice między gminami:

| Gmina | Pełny model | Bez powietrza | Bez lasu i zabudowy | Teren płaski |
|---|---:|---:|---:|---:|
| Jelenia Góra | 99,2% | 99,8% | 99,7% | 99,1% |
| Piechowice | 97,8% | 98,9% | 98,7% | 99,2% |
| Kowary | 89,8% | 98,8% | 94,6% | 89,5% |
| Karpacz | 86,1% | 93,9% | 98,7% | 84,0% |
| Jeżów Sudecki | 82,0% | 93,3% | 86,6% | 85,6% |
| Mysłakowice | 78,8% | 94,9% | 90,2% | 78,3% |
| Stara Kamienica | 77,4% | 96,1% | 85,4% | 78,3% |
| Szklarska Poręba | 75,2% | 88,3% | 96,1% | 79,9% |
| Janowice Wielkie | 52,3% | 76,3% | 56,1% | 52,6% |
| Podgórzyn | 21,4% | 41,8% | 28,2% | 21,1% |

- **Jelenia Góra i Piechowice** mają wynik bliski pełnego przy każdym założeniu.
- **Szklarska Poręba i Karpacz** zależą najmocniej od lasu i zabudowy. Sam las obniża
  wynik Szklarskiej Poręby o 14,9 p.p., a Karpacza o 11,4 p.p.
- **Janowice Wielkie, Podgórzyn, Stara Kamienica i Mysłakowice** zależą najmocniej od
  pochłaniania w powietrzu, czyli od zasięgu na dużych odległościach.
- **Podgórzyn** pozostaje poniżej 42% w każdym wariancie, więc jego niski wynik nie wynika
  z jednego założenia modelu, tylko z małej liczby syren w ewidencji.

Wpływ rzeźby w skali obszaru się znosi: grzbiety tłumią, a tor biegnący wysoko nad ziemią
traci mniej na gruncie. Lokalnie działa w obie strony: rzeźba obniża wynik Szklarskiej
Poręby o 4,7 p.p. i Jeżowa Sudeckiego o 3,6 p.p., a podnosi wynik Karpacza o 2,1 p.p.

Wpływ źródeł danych na pełny model:

| Teren | Las | Zabudowa | Udział |
|---|---|---|---:|
| Copernicus | WorldCover | OSM | 82,6% |
| NMT GUGiK | WorldCover | OSM | 83,0% |
| NMT GUGiK | WorldCover | BDOT10k | 83,5% |
| Copernicus | BDOT10k | BDOT10k | 87,5% |
| NMT GUGiK | BDOT10k | BDOT10k | 87,8% |

Spośród źródeł najwięcej zmienia las (+4,3 p.p.). WorldCover umieszczał w zwartym lesie 10,7%
mieszkańców, a BDOT10k 0,2%. Prawie cała różnica to miejsca, gdzie BDOT10k nie ma ani lasu,
ani zadrzewień, najpewniej ogrody. Zieleń przy domach też trochę tłumi, więc 87,8% może być
zawyżone. Najmocniej dotyczy to Karpacza (74,1% z lasem WorldCover) i Szklarskiej Poręby (64,8%).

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
ostatni obiekt z pliku OSM. Udział ludności co najmniej 65 dB(A) rośnie z 77,8% do 80,1%.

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

## Ograniczenia

- brak wiatru, inwersji, odbić i charakterystyki kierunkowej syren;
- jedno pasmo zamiast widma konkretnej syreny;
- wysokość wszystkich proponowanych syren przyjęto jako 12 m, bo źródła jej nie podają;
- ISO 9613-2 podaje dokładność do 1 km; dalej wynik jest ekstrapolacją;
- model planistyczny nie zastępuje pomiaru w terenie.
