"""Read the Danish Motor Register's weekly statistics export (ESStatistikListeModtag) as public vehicle records.

The XML is streamed straight out of the zip with expat, in constant memory; nothing is unpacked to disk. Only the
elements on ALLOW are read. Everything else, including any owner, user, leasing or address element, is passed over
by the parser and never kept. The export's structure and what is skipped: SCHEMA.md.
"""
import math
import os
import re
import sqlite3
import xml.parsers.expat
import zipfile

__all__ = ["ALLOW", "FIELDS", "STATS", "read", "parse", "write_sqlite", "normalise_plate", "clean_text", "clean_fuel",
           "clean_number", "has_positive_number", "export_date_from_name"]

G = "KoeretoejOplysningGrundStruktur/"
B = G + "KoeretoejBetegnelseStruktur/"
M = G + "KoeretoejMotorStruktur/"
FUEL = M + "KoeretoejDrivmiddelSamlingStruktur/KoeretoejDrivmiddelSamling/DrivmiddelStruktur/"
# Element path below <Statistik> (namespace prefixes dropped) -> field. The allow-list: nothing else is read.
ALLOW = {
    "RegistreringNummerNummer": "plate",
    "RegistreringNummerUdloebDato": "plate_expires",
    "KoeretoejArtNavn": "kind",
    "KoeretoejRegistreringStatus": "status",
    "KoeretoejRegistreringStatusDato": "status_date",
    G + "KoeretoejOplysningFoersteRegistreringDato": "first_registered",
    B + "KoeretoejMaerkeTypeNavn": "make",
    B + "Model/KoeretoejModelTypeNavn": "model",
    B + "Variant/KoeretoejVariantTypeNavn": "variant",
    G + "KoeretoejFarveStruktur/FarveTypeStruktur/FarveTypeNavn": "colour",
    FUEL + "DrivkraftTypeStruktur/DrivkraftTypeNavn": "fuel_name",
    FUEL + "KoeretoejMotorDrivmiddelPrimaer": "fuel_primary",
    # Only read as "> 0" to spot a plug-in hybrid; the number itself is never kept.
    FUEL + "KoeretoejElforbrugStruktur/KoeretoejMotorElektriskForbrug": "electric_consumption",
    "SynResultatStruktur/SynResultatSynsDato": "last_inspection",
    G + "KoeretoejOplysningMaksimumHastighed": "top_speed_kmh",
    M + "KoeretoejMotorStoersteEffekt": "power_kw",
    M + "KoeretoejMotorSlagVolumen": "engine_cc",
    M + "KoeretoejMotorCylinderAntal": "cylinders",
    G + "KoeretoejOplysningKoereklarVaegtMinimum": "kerb_weight_kg",
    G + "KoeretoejOplysningEgenVaegt": "own_weight_kg",
    FUEL + "KoeretoejBraendstofStruktur/KoeretoejMotorKmPerLiter": "km_per_litre",
    G + "KoeretoejOplysningAntalDoere": "doors",
    G + "KoeretoejOplysningTilkoblingsvaegtMedBremser": "braked_towing_kg",
}
FIELDS = ("plate", "make", "model", "variant", "kind", "colour", "fuel", "first_registered", "status",
          "last_inspection")
# Technical numbers -> the lowest and highest value that is kept. They cover every kind, from a moped to a crane; the
# register writes 0 for "unknown", and has typing errors such as a car with 54 doors.
STATS = {"top_speed_kmh": (1, 500), "power_kw": (0.1, 2000), "engine_cc": (20, 50_000), "cylinders": (1, 16),
         "kerb_weight_kg": (20, 100_000), "own_weight_kg": (20, 100_000), "km_per_litre": (1, 250), "doors": (1, 10),
         "braked_towing_kg": (1, 100_000)}
ENGINE_STATS = frozenset({"power_kw", "engine_cc", "cylinders", "km_per_litre"})
PLATE_CHARS = set("ABCDEFGHIJKLMNOPQRSTUVWXYZÆØÅ0123456789")
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
# Bounds against a broken or substituted export (plain FTP, no signature). The 2026-12-06 export: longest kept
# value 81 chars (a variant), 14.2 M records, 130.5 GB of XML from a 7.1 GB zip.
MAX_FIELD = 200  # chars; a longer value is dropped (None) and its record counted as capped
MAX_FUELS = 8  # fuel entries kept per record
MAX_CAPPED = 0.01  # share of capped records above which reading fails
MAX_RECORDS = 50_000_000
MAX_XML_BYTES = 400 * 10**9
CHUNK = 1 << 20


def normalise_plate(raw):
    """Upper case, no whitespace or '-', 1-7 of A-ZÆØÅ0-9; None if it is not a plate."""
    s = "".join(c for c in raw.upper() if not c.isspace() and c != "-")
    return s if 1 <= len(s) <= 7 and set(s) <= PLATE_CHARS else None


def clean_text(value):
    """The register writes "-", "---", "." etc. for an unknown make/model/variant; those become None."""
    return value if value and any(c.isalnum() for c in value) else None


# Towed vehicles without an engine. Records migrated before 2012 give ~788k of them a bogus "Benzin"/"Diesel".
NON_MOTORISED_KINDS = frozenset({"Påhængsvogn", "Campingvogn", "Sættevogn", "Påhængsredskab", "Traktorpåhængsvogn",
                                 "Blokvogn"})
COMBUSTION_FUELS = frozenset({"Benzin", "Diesel"})


def has_positive_number(value):
    """True if value is a finite number > 0 ("156", "156.5", "156,5"); False for anything else, never raises."""
    try:
        n = float(value.strip().replace(",", "."))
    except (AttributeError, ValueError):
        return False
    return math.isfinite(n) and n > 0


def clean_number(value, low, high):
    """"96,04" -> 96, "13.72" -> 13.7: at most one decimal. None for no number or one outside low..high."""
    try:
        n = round(float(value.strip().replace(",", ".")), 1)
    except (AttributeError, ValueError):
        return None
    if not low <= n <= high:  # also NaN
        return None
    return int(n) if n == int(n) else n


def clean_stats(record, kind, fuel):
    """STATS from the raw values. Nothing about an engine for a vehicle without one. An electric car has no engine size
    or cylinders (the register has 1 cylinder for some), and no km/l: the register converts its consumption to an odd
    number (65.3 for a Tesla Model Y)."""
    stats = {name: clean_number(record.get(name), *limits) for name, limits in STATS.items()}
    if kind in NON_MOTORISED_KINDS:
        stats.update(dict.fromkeys(ENGINE_STATS))
    if fuel == "El":
        stats.update(dict.fromkeys(ENGINE_STATS - {"power_kw"}))
    return stats


def clean_fuel(value, kind, electric_consumption=False):
    """No fuel for a vehicle without an engine; otherwise clean_text, and a combustion fuel with an electric
    consumption is a plug-in hybrid (the register lists those with one Benzin/Diesel fuel)."""
    if kind in NON_MOTORISED_KINDS:
        return None
    fuel = clean_text(value)
    return f"{fuel} / El (plug-in)" if fuel in COMBUSTION_FUELS and electric_consumption else fuel


def iso_date(s):
    return s[:10] if s and DATE.match(s) else None


def export_date_from_name(path):
    """"…/ESStatistikListeModtag-20261129-181215.zip" -> "2026-11-29", else None."""
    m = re.search(r"ESStatistikListeModtag-(\d{4})(\d{2})(\d{2})", os.path.basename(path))
    return f"{m[1]}-{m[2]}-{m[3]}" if m else None


class _Bounded:
    """A read-only stream that raises once more than `limit` bytes have been read (a zip bomb, a substituted export)."""

    def __init__(self, stream, limit):
        self.stream, self.left = stream, limit

    def read(self, n=-1):
        data = self.stream.read(n)
        self.left -= len(data)
        if self.left < 0:
            raise ValueError(f"export XML is larger than {MAX_XML_BYTES:,} bytes, refused")
        return data


def parse(stream):
    """Yield one dict of allow-listed raw values per <Statistik> record in the XML byte stream. Values longer than
    MAX_FIELD and fuels past MAX_FUELS are dropped and the record gets "capped": True."""
    stack = []  # element paths inside the current record; empty outside one
    rec = {}
    field = None
    text = []
    size = 0  # chars collected for the current field; collection stops past MAX_FIELD so memory stays bounded
    done = []

    def start(name, _attrs):
        nonlocal rec, field, size
        local = name.rpartition(":")[2]
        if not stack:
            if local == "Statistik":
                stack.append("")
                rec = {}
            return
        path = f"{stack[-1]}/{local}" if stack[-1] else local
        stack.append(path)
        field = ALLOW.get(path)
        text.clear()
        size = 0

    def chars(data):
        nonlocal size
        if field and size <= MAX_FIELD:
            text.append(data)
            size += len(data)

    def end(_name):
        nonlocal field
        if not stack:
            return
        if field:
            value = "".join(text).strip() or None
            if value and len(value) > MAX_FIELD:
                value = None
                rec["capped"] = True
            if field == "fuel_name":
                fuels = rec.setdefault("fuels", [])
                if len(fuels) < MAX_FUELS:
                    fuels.append(value)
                else:
                    rec["capped"] = True
            elif field == "fuel_primary":
                if value == "true" and rec.get("fuels"):
                    rec["fuel"] = rec["fuels"][-1]
                    rec["primary"] = len(rec["fuels"]) - 1
            elif field == "km_per_litre":
                # one per fuel entry; the entry's name comes before it, as for fuel_primary
                if value and rec.get("fuels"):
                    rec.setdefault("consumption", {}).setdefault(len(rec["fuels"]) - 1, value)
            elif field == "electric_consumption":
                # record-level: dual-norm blocks (NEDC-2 + WLTP) may carry it in only one of them
                if has_positive_number(value):
                    rec["electric_consumption"] = True
            else:
                rec[field] = value
            field = None
        stack.pop()
        if not stack:
            done.append(rec)

    p = xml.parsers.expat.ParserCreate()
    p.buffer_text = True
    p.buffer_size = CHUNK
    p.StartElementHandler, p.CharacterDataHandler, p.EndElementHandler = start, chars, end
    bounded = _Bounded(stream, MAX_XML_BYTES)
    while True:
        chunk = bounded.read(CHUNK)
        p.Parse(chunk, not chunk)
        yield from done
        done.clear()
        if not chunk:
            return


def read(source, export_date=None):
    """Yield one record per <Statistik> element whose plate is valid and still on the vehicle at export_date.

    source: path or binary file object of the export zip. export_date: "YYYY-MM-DD", taken from the file name if
    omitted. A record is a dict of FIELDS (text), STATS (numbers) and "status_date" (raw, used to pick between
    duplicates). A plate can appear more than once (a vehicle listed twice, or the plate moved); write_sqlite keeps
    the best one. Raises ValueError at the end if more than MAX_CAPPED of the records hit a bound, so a writer can
    refuse the result."""
    if export_date is None and isinstance(source, (str, os.PathLike)):
        export_date = export_date_from_name(os.fspath(source))
    if not export_date or not DATE.fullmatch(export_date):
        raise ValueError("export date unknown: name the zip ESStatistikListeModtag-YYYYMMDD*.zip or pass it")
    seen = capped = 0
    with zipfile.ZipFile(source) as z:
        member = max((i for i in z.infolist() if i.filename.lower().endswith(".xml")), key=lambda i: i.file_size,
                     default=None)
        if member is None:
            raise ValueError("no XML file in the zip")
        with z.open(member) as stream:
            for r in parse(stream):
                seen += 1
                if seen > MAX_RECORDS:
                    raise ValueError(f"export has more than {MAX_RECORDS:,} records, refused")
                capped += bool(r.get("capped"))
                plate = normalise_plate(r.get("plate") or "")
                if not plate:
                    continue
                expires = iso_date(r.get("plate_expires"))
                if expires and expires < export_date:
                    continue  # the plate has left this vehicle
                fuels = r.get("fuels", ())
                fuel = r.get("fuel") or next((f for f in fuels if f), None)
                # the first usable consumption of this fuel, the primary entry's before the others' (NEDC-2 + WLTP)
                by_entry = sorted(r.get("consumption", {}).items(), key=lambda entry: entry[0] != r.get("primary"))
                r["km_per_litre"] = next((n for i, n in by_entry if fuels[i] == fuel
                                          and clean_number(n, *STATS["km_per_litre"]) is not None), None)
                fuel = clean_fuel(fuel, r.get("kind"), bool(r.get("electric_consumption")))
                yield {"plate": plate, "make": clean_text(r.get("make")), "model": clean_text(r.get("model")),
                       "variant": clean_text(r.get("variant")), "kind": r.get("kind"), "colour": r.get("colour"),
                       "fuel": fuel,
                       "first_registered": iso_date(r.get("first_registered")), "status": r.get("status"),
                       "last_inspection": iso_date(r.get("last_inspection")),
                       **clean_stats(r, r.get("kind"), fuel), "status_date": r.get("status_date")}
    if capped > seen * MAX_CAPPED:
        raise ValueError(f"{capped:,} of {seen:,} records had an over-long field or too many fuels, refused")


def write_sqlite(records, out_path, export_date):
    """Write records (from read(), filtered as you like) to a SQLite file with one row per plate, built beside
    out_path and moved over it only when complete. For a plate seen twice, a registered vehicle beats any other
    status, then the newest status date wins. Tables: vehicles(FIELDS and STATS, plate primary
    key) and meta(export_date, vehicles). Returns the number of vehicles."""
    tmp = os.fspath(out_path) + ".tmp"
    for f in (tmp, tmp + "-journal"):
        if os.path.exists(f):
            os.remove(f)
    db = sqlite3.connect(tmp)
    try:
        db.execute("PRAGMA journal_mode = OFF")
        db.execute("PRAGMA synchronous = OFF")
        columns = (*FIELDS, *STATS)
        # NUMERIC keeps 12 an integer and 13.7 a decimal
        types = [f"{c} TEXT" for c in FIELDS[1:]] + [f"{c} NUMERIC" for c in STATS]
        db.execute(f"CREATE TABLE vehicles (plate TEXT PRIMARY KEY, {', '.join(types)}, rank TEXT NOT NULL)")
        upsert = (f"INSERT INTO vehicles VALUES ({', '.join('?' * (len(columns) + 1))}) ON CONFLICT(plate) DO UPDATE"
                  f" SET {', '.join(f'{c} = excluded.{c}' for c in columns[1:])}, rank = excluded.rank"
                  " WHERE excluded.rank > vehicles.rank")
        batch = []
        for r in records:
            rank = ("1" if r.get("status") == "Registreret" else "0") + (r.get("status_date") or "")
            batch.append(tuple(r.get(c) for c in columns) + (rank,))
            if len(batch) >= 10_000:
                db.executemany(upsert, batch)
                batch.clear()
        db.executemany(upsert, batch)
        db.execute("ALTER TABLE vehicles DROP COLUMN rank")
        count = db.execute("SELECT count(*) FROM vehicles").fetchone()[0]
        db.execute("CREATE TABLE meta (export_date TEXT NOT NULL, vehicles INTEGER NOT NULL)")
        db.execute("INSERT INTO meta VALUES (?, ?)", (export_date, count))
        db.commit()
        db.execute("VACUUM")  # rewrites every page: no bytes of overwritten duplicates survive
        db.close()
        os.replace(tmp, out_path)
        return count
    except BaseException:
        db.close()
        if os.path.exists(tmp):
            os.remove(tmp)
        raise
