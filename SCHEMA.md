# DMR export structure (ESStatistikListeModtag)

What the reader takes from the weekly export and what it deliberately skips. Learned from
`ESStatistikListeModtag-20261129-181215.zip` (7,137,111,447 bytes, one member `ESStatistikListeModtag.xml`,
UTF-8, namespace `http://skat.dk/dmr/2007/05/31/` with prefix `ns:`).

```
<ns:ESStatistikListeModtag_I>
  <ns:StatistikSamling>
    <ns:Statistik> … one record per vehicle (and per plate period) … </ns:Statistik>
```

Full run of that file: 130,383,728,663 bytes of XML, 14,193,955 `<Statistik>` records, 12,934,345 with a plate,
7,296,513 of those with an expired plate; 5,142,628 distinct current plates in the SQLite file. 188 distinct element
paths in total (surveyed over the whole file, paths and counts only).

A vehicle (`KoeretoejIdent`) appears in several records: one per plate it has had, and sometimes the same current
record twice. Deregistered vehicles stay in the export with an expired plate.

## Kept (the allow-list)

Paths are below `<Statistik>`; `G/` = `KoeretoejOplysningGrundStruktur/`,
`B/` = `G/KoeretoejBetegnelseStruktur/`.

| Column | Element path | Example | Note |
|---|---|---|---|
| `plate` | `RegistreringNummerNummer` | `ZZ99999` | upper case, spaces and `-` removed |
| (filter) | `RegistreringNummerUdloebDato` | `2004-06-03+02:00` | plate expired before the export date → record dropped |
| `kind` | `KoeretoejArtNavn` | `Personbil` | |
| `status` | `KoeretoejRegistreringStatus` | `Registreret`, `Afmeldt`, `UnderUdarbejdelse` | |
| (rank) | `KoeretoejRegistreringStatusDato` | `2010-06-10T00:00:00.000+02:00` | duplicate tie-break (`status_date` in the stream, not in SQLite) |
| `first_registered` | `G/KoeretoejOplysningFoersteRegistreringDato` | `2004-06-01+02:00` | `YYYY-MM-DD` |
| `make` | `B/KoeretoejMaerkeTypeNavn` | `CITROËN` | capitals as in the register |
| `model` | `B/Model/KoeretoejModelTypeNavn` | `C 5` | |
| `variant` | `B/Variant/KoeretoejVariantTypeNavn` | `2,0I 16V WEEKEND` | |
| `colour` | `G/KoeretoejFarveStruktur/FarveTypeStruktur/FarveTypeNavn` | `Blå`, `Ukendt` | |
| `fuel` | `G/KoeretoejMotorStruktur/KoeretoejDrivmiddelSamlingStruktur/KoeretoejDrivmiddelSamling/DrivmiddelStruktur/DrivkraftTypeStruktur/DrivkraftTypeNavn` | `Benzin` | the one whose sibling `KoeretoejMotorDrivmiddelPrimaer` is `true`, else the first |
| (plug-in) | `G/KoeretoejMotorStruktur/KoeretoejDrivmiddelSamlingStruktur/KoeretoejDrivmiddelSamling/DrivmiddelStruktur/KoeretoejElforbrugStruktur/KoeretoejMotorElektriskForbrug` | `156` (Wh/km) | a value > 0 in any fuel block marks a plug-in hybrid; the number is not kept |
| `last_inspection` | `SynResultatStruktur/SynResultatSynsDato` | `2010-09-10+02:00` | `YYYY-MM-DD` |
| `top_speed_kmh` | `G/KoeretoejOplysningMaksimumHastighed` | `216` | kept from 1 to 500 |
| `power_kw` | `G/KoeretoejMotorStruktur/KoeretoejMotorStoersteEffekt` | `96.00` | 0.1 to 2,000 |
| `engine_cc` | `G/KoeretoejMotorStruktur/KoeretoejMotorSlagVolumen` | `1498` | cm³, 20 to 50,000 |
| `cylinders` | `G/KoeretoejMotorStruktur/KoeretoejMotorCylinderAntal` | `4` | 1 to 16 |
| `kerb_weight_kg` | `G/KoeretoejOplysningKoereklarVaegtMinimum` | `1340` | "køreklar vægt", 20 to 100,000 |
| `own_weight_kg` | `G/KoeretoejOplysningEgenVaegt` | `1265` | "egenvægt", 20 to 100,000; another measure than the kerb weight |
| `km_per_litre` | `G/KoeretoejMotorStruktur/KoeretoejDrivmiddelSamlingStruktur/KoeretoejDrivmiddelSamling/DrivmiddelStruktur/KoeretoejBraendstofStruktur/KoeretoejMotorKmPerLiter` | `18.90` | 1 to 250; of the entry `fuel` comes from, else of another entry with the same fuel |
| `doors` | `G/KoeretoejOplysningAntalDoere` | `5` | 1 to 10 |
| `braked_towing_kg` | `G/KoeretoejOplysningTilkoblingsvaegtMedBremser` | `1500` | 1 to 100,000 |

Dates in the export carry a time-zone suffix (`+02:00`) or a time; the reader keeps the first ten characters.

`make`, `model` and `variant` with no letter or digit (`-`, `---`, `.`, `**`: the register's "unknown", ~800,000 rows,
mostly trailers) become `null`. Everything else is kept verbatim, including `colour` `Ukendt`.

`fuel` is `null` for the six towed kinds without an engine (`Påhængsvogn`, `Campingvogn`, `Sættevogn`,
`Påhængsredskab`, `Traktorpåhængsvogn`, `Blokvogn`): ~788,000 records migrated from CRM before June 2012 carry a bogus
`Benzin`/`Diesel` there. Motorised kinds, including `Motordrevet blokvogn`, keep their fuel.

A motorised `Benzin` or `Diesel` vehicle with a positive `KoeretoejMotorElektriskForbrug` is a plug-in hybrid (DMR lists
those with one combustion fuel, ~100,000 cars) and becomes `Benzin / El (plug-in)` or `Diesel / El (plug-in)`.
Pure `El` and other fuels are never relabelled, and the six towed kinds above still get `null`.

The nine technical numbers have at most one decimal. Empty, 0 and values outside the limits above are `null`: the
register writes 0 for "unknown" and has typing errors, such as 54 doors or 49 cylinders. The limits cover every kind
of vehicle, so a wrong number that would be right for a lorry stays. `km_per_litre` is `null` for `El`, where the
register converts the consumption to an odd number (65.3 for a Tesla Model Y). `engine_cc` and `cylinders` are also
`null` for `El`: about 2,000 electric vehicles have them in the register, mostly 1 cylinder. Plug-in hybrids keep
theirs. The six towed kinds have no power, engine size, cylinders or consumption.

## Deliberately skipped

The parser only copies text for the paths above; every other element is passed over without being kept.
Elements we skip because they are, or can lead to, personal data:

| Element | Why |
|---|---|
| `LeasingGyldigFra`, `LeasingGyldigTil` | leasing periods |
| `RegistreringNummerRettighedGyldigFra`, `…GyldigTil` | the right to a personal plate: who holds a wish plate, when |
| `G/KoeretoejOplysningStelNummer`, `G/KoeretoejOplysningTilkobletSidevognStelnr` | VIN: a key into other registers that do hold owners |
| `KoeretoejIdent`, `TilladelseSamling/…/FastTilkobling/KoeretoejIdent` | internal vehicle ids, not needed |
| `KoeretoejAnvendelseStruktur/KoeretoejAnvendelseNavn` | use (`Privat personkørsel`, `Udlejning`, …): says something about the keeper |
| `G/KoeretoejMotorStruktur/KoeretoejMotorKilometerstand`, `SynResultatStruktur/KoeretoejMotorKilometerstand` | odometer: the keeper's driving |
| `G/KoeretoejOplysningKommentar`, `TilladelseSamling/…/TilladelseKommentar` | free text from case workers |
| `KoeretoejAnvendelseSamlingStruktur/…` | a second form of the use list, same reason |
| `TilladelseSamling/…/FastTilkobling/KoeretoejOplysningStelNummer`, `…/VariabelKombination/…/RegistreringNummerNummer` | VIN and plate of *another* vehicle in a towing permit; the path-based allow-list never takes it for the record's own plate |
| any owner, user, address, CPR/CVR or insurance element | **none exist anywhere in the 2026-11-29 export** (full survey); would be skipped all the same |

Public technical facts not read yet (total weights, axles, emissions, equipment, body type,
`KoeretoejBlokeringAarsag…`, `TilladelseSamling`, the rest of `SynResultatStruktur`) are skipped too; adding one is an
explicit change to `ALLOW` in `dmr_export_reader/__init__.py` and to this table.
