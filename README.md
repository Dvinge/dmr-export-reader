<img src="assets/banner.png" alt="The Danish vehicle register, as clean data">

# dmr-export-reader

Every week Motorstyrelsen publishes the Danish Motor Register (DMR, *Motorregistret*) as one zip file of about 7 GB.
Inside are some 130 GB of XML. This package streams it straight out of the zip and gives you plain records.

```sh
pip install git+https://github.com/Dvinge/dmr-export-reader
python3 -m dmr_export_reader ESStatistikListeModtag-20261220-194330.zip | head -3          # JSON lines
python3 -m dmr_export_reader ESStatistikListeModtag-20261220-194330.zip --sqlite dmr.db   # one row per plate
```

- Python 3.12, standard library only.
- Constant memory. The zip is never unpacked to disk.
- Technical facts only. The parser reads an allow-list of elements, so owner, user, leasing, address, CPR/CVR and
  insurance data is never read (see [SCHEMA.md](SCHEMA.md)).
- Broken or cut-off downloads are refused: over-long fields, too many records and runaway XML.

## What you get

| Field | Example |
|---|---|
| `plate` | ZZ99999 |
| `make`, `model`, `variant` | VOLKSWAGEN, GOLF, 1.5 TSI 150 DSG7 |
| `kind` | Personbil |
| `colour`, `fuel` | Blå, Benzin |
| `first_registered` | 2019-03-14 |
| `status` | Registreret |
| `last_inspection` | 2025-03-02 |
| `top_speed_kmh`, `power_kw`, `engine_cc`, `cylinders` | 216, 96, 1498, 4 |
| `kerb_weight_kg`, `own_weight_kg` | 1340, `null` |
| `km_per_litre`, `doors`, `braked_towing_kg` | 18.9, 5, 1500 |

The example is invented. JSON lines also carry `status_date`, the raw date behind the choice between duplicates.

Register values stay as the register writes them, in Danish (`Personbil`, `Registreret`, `Blå`). The
register's placeholders for "unknown" (`-`, `---`, `.`) become `null`. Trailers lose a bogus fuel that records from
before 2012 carry, and plug-in hybrids are labelled `Benzin / El (plug-in)`. Plates are normalised to upper case
without spaces or dashes, 1–7 of `A–Z Æ Ø Å 0–9`. The technical numbers are `null` when the register has none,
writes 0 or holds an impossible value; many older vehicles lack most of them. Details in [SCHEMA.md](SCHEMA.md).

## From records to plates

<img src="assets/records.png" alt="Export of 29 November 2026: 14,193,955 records, 12,934,345 with a plate, 5,637,832 with a valid plate, 5,142,628 rows.">

## Use it from Python

```python
from itertools import islice
from dmr_export_reader import read, write_sqlite

zip_path = "ESStatistikListeModtag-20261220-194330.zip"
for v in islice(read(zip_path), 3):
    print(v["plate"], v["make"], v["model"], v["fuel"], v["status"])

plates = write_sqlite(read(zip_path), "dmr.db", "2026-12-20")
print(f"{plates:,} current plates")
```

`read()` yields every record whose plate is valid and has not expired by the export date. A plate can appear more
than once (a vehicle listed twice, a plate that moved). `write_sqlite()` keeps one row per plate: a registered
vehicle beats any other status, then the newest status date wins. The SQLite file has two tables,
`vehicles` (the fields above, `plate` as primary key) and `meta` (`export_date`, `vehicles`). On an error the CLI
exits non-zero; JSON lines written so far are then incomplete, and `--sqlite` leaves the output file untouched. A full export takes
about 30 minutes on one core.

## Just need one plate?

Use the free [Hummerplade API](https://hummerplade.dk/api) instead. No key, no account.
Put your plate in place of `ZZ99999`, which is made up and answers `404`.

```sh
curl https://api.hummerplade.dk/v1/vehicles/ZZ99999
```

## Getting the export

The export is on Motorstyrelsen's public FTP server, `ftp://5.44.137.84/ESStatistikListeModtag/`, as
`ESStatistikListeModtag-YYYYMMDD-HHMMSS.zip`, normally updated once a week. The server is shared and slow, so please
download each weekly file once and keep it.

## Data source and terms

The data comes from Motorstyrelsen, described on their page
[Andre adgange](https://motorst.dk/erhverv/motorregistret-for-virksomheder/faa-adgang-til-motorregistret/andre-adgange)
as *"et statistikudtræk af alle offentlige (tekniske) oplysninger i Motorregistret"*. That page says:

- *"Det koster ikke noget at anvende udtrækket."* (Using the export is free.)
- *"Motorstyrelsen yder ikke support på brug af statistikudtrækket."* (No support.)
- *"Motorstyrelsen kan ikke garantere, at opdateringerne finder sted, så udtrækket bør ikke bruges i
  forretningskritiske processer."* (Updates are not guaranteed; do not use it in business-critical processes.)

The page sets no licence, terms of use or attribution requirement. Under the Danish PSI Act (lov om videreanvendelse af den
offentlige sektors informationer) reuse of published public sector information is the default, subject to
data-protection law (see Privacy below). Credit
**Motorregistret (Motorstyrelsen)** and the export date anyway, say the data comes without guarantee, and do not use
Motorstyrelsen's logos or suggest an official connection. This is not legal advice.

**Privacy.** The export holds technical facts, not owners, and this package reads no owner data. But a licence
plate can identify a person, and under Danish practice it counts as personal data. If you publish lookups by plate,
you are a data controller under the GDPR: you need your own legal basis and privacy notice, and you should honour
objections from owners. Offer one plate at a time rather than bulk lists.

## Used by

[Hummerplade](https://hummerplade.dk), a free iPhone app for looking up Danish licence plates.

## Tests

```sh
python3 -m unittest
```

The tests use a small hand-made fixture with invented vehicles, never the real export.

## Licence

MIT, see [LICENSE](LICENSE). The licence covers the code, not the data.
