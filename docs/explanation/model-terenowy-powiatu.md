# Model terenowy powiatu

> Model powstał na powiecie cieszyńskim (2403). Fragmenty oznaczone „2403” opisują tamten
> obszar i służą tu tylko do porównania.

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
syreny do 10 km poza granicą powiatu.

## Różnice wobec V10

- rzeźba terenu, wysokość montażu i powietrze wpływają na wynik;
- las tłumi tylko jako zwarty kompleks: w powiecie lasy i zagajniki z BDOT10k, w buforze
  WorldCover z co najmniej 75% drzew w oknie 90 m;
- nie ma stałej kary 10 dB za budynek w komórce, zastępuje ją gęstość zabudowy;
- syrena dominująca jest wybierana po tłumieniu, a nie przed nim.

Wyników obu modeli nie należy mieszać w jednym zestawieniu.

## Wynik dla Jeleniej Góry i powiatu karkonoskiego

Stan z 2026-12-29: 130 syren (65 w obszarze i 65 do 10 km od niego), 139 048 mieszkańców.
Udział ludności w zasięgu co najmniej 65 dB(A), także po zmianie jednego założenia:

| Wariant | Udział |
|---|---:|
| pełny model | 87,8% |
| bez pochłaniania w powietrzu | 94,0% |
| bez lasu i zabudowy | 91,6% |
| teren płaski | 88,1% |
| teren Copernicus zamiast NMT | 87,5% |
| model V10 na tych samych danych o ludności | 77,8% |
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

## Wrażliwość wyniku (powiat 2403, NMT GUGiK i BDOT10k)

Udział ludności w zasięgu co najmniej 65 dB(A), po zmianie jednego założenia
(stan z 2026-12-29, 221 syren):

| Wariant | Udział |
|---|---:|
| pełny model | 83,3% |
| bez pochłaniania w powietrzu | 94,5% |
| bez lasu i zabudowy | 89,9% |
| teren płaski | 83,6% |
| model V10 na tych samych danych o ludności | 66,0% |

Wariant bez powietrza ma `air_db_per_km = 0`, a bez lasu i zabudowy oraz płaski mają
wyzerowane odpowiednie rastry.

Wpływ źródeł danych na pełny model:

| Teren | Las | Zabudowa | Udział |
|---|---|---|---:|
| Copernicus | WorldCover | OSM | 76,9% |
| NMT GUGiK | WorldCover | OSM | 77,0% |
| NMT GUGiK | WorldCover | BDOT10k | 77,3% |
| NMT GUGiK | BDOT10k | BDOT10k | 83,3% |

Źródło lasu zmienia wynik najmocniej. WorldCover umieszczał w zwartym lesie 13% mieszkańców
powiatu, a BDOT10k 0,3%; prawie cała różnica to miejsca, gdzie BDOT10k nie ma drzew,
najpewniej ogrody. Zieleń przy domach też trochę tłumi, więc 83,3% może być zawyżone
i wymaga sprawdzenia pomiarami.

Na poziomie powiatu wpływ rzeźby się znosi: dolina tłumi, a tor biegnący wysoko
nad ziemią traci mniej na gruncie. Lokalnie różnica jest wyraźna, np. w Wiśle
68% z terenem i 75% bez niego. Wartość bezwzględna zależy najmocniej od
pochłaniania w powietrzu oraz tłumienia lasu i zabudowy, dlatego model wymaga
kalibracji pomiarami przy kilku syrenach. Do porównywania wariantów nadaje się lepiej
niż do deklarowania pokrycia.

## V10 na danych BDOT10k

Wzór V10 jest bez zmian; pole swobodne odtwarza opublikowany raster w każdej komórce powiatu.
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
ostatni obiekt z pliku OSM. W powiecie 2403 udział ludności co najmniej 65 dB(A)
spada przez to z 66,0% do 61,5%, a w obszarze Jeleniej Góry rośnie z 77,8% do 80,1%.

## Propozycje nowych miejsc

**Metoda V13** jest przeniesiona z krajowych skryptów: luki poniżej 65 dB w strefach
powodziowych ISOK, punktacja V12, najbliższy budynek publiczny OSM do 2 km i moc z tabeli.
W powiecie 2403 na opublikowanym rastrze V10 odtwarza wszystkich 12 kandydatów z wydania 2026.05
i 82 z 85 luk; pozostałe trzy przecina granica powiatu. V13 nie liczy zasięgu nowej syreny.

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
