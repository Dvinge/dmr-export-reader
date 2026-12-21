import io
import json
import os
import re
import sqlite3
import sys
import tempfile
import tracemalloc
import unittest
from unittest import mock
import zipfile

import dmr_export_reader as importer
from dmr_export_reader.__main__ import main

FIXTURE = os.path.join(os.path.dirname(__file__), "fixture.xml")
PLATE_CASES = os.path.join(os.path.dirname(__file__), "plate_cases.json")


def run(zip_path, out, export_date=None):
    date = export_date or importer.export_date_from_name(zip_path)
    return importer.write_sqlite(importer.read(zip_path, date), out, date)


class NormalisePlate(unittest.TestCase):
    def test_cases(self):
        with open(PLATE_CASES, encoding="utf-8") as f:
            cases = json.load(f)
        self.assertGreater(len(cases), 10)
        for raw, want in cases:
            with self.subTest(raw=raw):
                self.assertEqual(importer.normalise_plate(raw), want)


class CleanText(unittest.TestCase):
    def test_placeholders_become_none(self):
        for v in ("-", "--", "---", ".", "...", "**", "/", "_", "?", "-*", " - ", "", None):
            self.assertIsNone(importer.clean_text(v), repr(v))

    def test_real_values_verbatim(self):
        for v in ("MERCEDES-BENZ", "ID.4", "UP!", "1.5VVT-iE", "C 5", "ŠKODA", "Ukendt", "-1", "Ø"):
            self.assertEqual(importer.clean_text(v), v)


class CleanFuel(unittest.TestCase):
    """Records migrated before 2012 give ~788k trailers and caravans a bogus fuel."""

    def test_non_motorised_kinds_have_no_fuel(self):
        for kind in ("Påhængsvogn", "Campingvogn", "Sættevogn", "Påhængsredskab", "Traktorpåhængsvogn", "Blokvogn"):
            for fuel in ("Benzin", "Diesel"):
                self.assertIsNone(importer.clean_fuel(fuel, kind), (kind, fuel))

    def test_motorised_kinds_keep_fuel(self):
        for kind in ("Personbil", "Varebil", "Motorcykel", "Lastbil", "Traktor", "Motordrevet blokvogn", None):
            self.assertEqual(importer.clean_fuel("Diesel", kind), "Diesel", kind)

    def test_placeholder_fuel_is_null(self):
        for v in ("-", "---", ".", "", None):
            self.assertIsNone(importer.clean_fuel(v, "Personbil"), repr(v))

    def test_plug_in_hybrid_label(self):
        """A combustion fuel with an electric consumption is a plug-in hybrid."""
        self.assertEqual(importer.clean_fuel("Benzin", "Personbil", True), "Benzin / El (plug-in)")
        self.assertEqual(importer.clean_fuel("Diesel", "Personbil", True), "Diesel / El (plug-in)")
        self.assertEqual(importer.clean_fuel("Benzin", "Personbil", False), "Benzin")
        for fuel in ("El", "Brint", "F-Gas", "N-Gas"):
            self.assertEqual(importer.clean_fuel(fuel, "Personbil", True), fuel)
        self.assertIsNone(importer.clean_fuel("Benzin", "Påhængsvogn", True))
        self.assertIsNone(importer.clean_fuel("-", "Personbil", True))


class HasPositiveNumber(unittest.TestCase):
    def test_cases(self):
        for v in ("156", "156.5", "156,5", " 0,1 "):
            self.assertTrue(importer.has_positive_number(v), repr(v))
        for v in ("0", "0.0", "-1", "-5", "NaN", "inf", "-", "", "abc", "1e400", None):
            self.assertFalse(importer.has_positive_number(v), repr(v))


class ExportDate(unittest.TestCase):
    def test_from_filename(self):
        self.assertEqual(importer.export_date_from_name("/x/ESStatistikListeModtag-20261129-181215.zip"), "2026-11-29")
        self.assertEqual(importer.export_date_from_name("ESStatistikListeModtag-20261122.zip"), "2026-11-22")
        self.assertIsNone(importer.export_date_from_name("export.zip"))


class AllowList(unittest.TestCase):
    def test_no_owner_element_is_read(self):
        # The fixture only holds the owner elements we know of; this also catches one it lacks.
        owner = re.compile(r"Ejer|Bruger|Leasing|Forsikring|Adresse|Person|Virksomhed|CPR|CVR|Navn$", re.I)
        public_names = {"KoeretoejArtNavn", "KoeretoejMaerkeTypeNavn", "KoeretoejModelTypeNavn",
                        "KoeretoejVariantTypeNavn", "FarveTypeNavn", "DrivkraftTypeNavn"}
        for path in importer.ALLOW:
            parent, _, leaf = path.rpartition("/")
            with self.subTest(path=path):
                self.assertIsNone(owner.search(parent if leaf in public_names else path), path)


class ImportFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.zip = os.path.join(cls.tmp.name, "ESStatistikListeModtag-20261129-181215.zip")
        with zipfile.ZipFile(cls.zip, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(FIXTURE, "ESStatistikListeModtag.xml")
        cls.out = os.path.join(cls.tmp.name, "index", "vehicles.db")
        os.makedirs(os.path.dirname(cls.out))
        cls.count = run(cls.zip, cls.out)
        cls.db = sqlite3.connect(cls.out)
        cls.db.row_factory = sqlite3.Row

    @classmethod
    def tearDownClass(cls):
        cls.db.close()
        cls.tmp.cleanup()

    def row(self, plate):
        r = self.db.execute("SELECT * FROM vehicles WHERE plate = ?", (plate,)).fetchone()
        return dict(r) if r else None

    def test_full_row(self):
        self.assertEqual(self.row("AB12345"), {
            "plate": "AB12345", "make": "VW", "model": "GOLF", "variant": "1.5 TSI", "kind": "Personbil",
            "colour": "Blå", "fuel": "Benzin", "first_registered": "2019-03-14", "status": "Registreret",
            "last_inspection": "2025-03-02",
        })

    def test_danish_letters_and_primary_fuel(self):
        r = self.row("ÆØÅ0001")
        self.assertEqual((r["make"], r["colour"], r["fuel"]), ("ŠKODA", "Grøn", "Benzin"))

    def test_plate_normalised_empty_as_null(self):
        r = self.row("AB98765")
        self.assertEqual(r["kind"], "Påhængsvogn")
        self.assertIsNone(r["colour"])
        self.assertIsNone(r["last_inspection"])
        self.assertIsNone(r["model"])
        self.assertIsNone(r["fuel"])  # legacy "Benzin" on a trailer
        self.assertEqual((self.row("AB12345")["fuel"], self.row("ÆØÅ0001")["fuel"]), ("Benzin", "Benzin"))

    def test_placeholders_stored_as_null(self):
        r = self.row("GH33333")
        self.assertEqual((r["make"], r["model"], r["variant"], r["colour"]), (None, None, None, "Ukendt"))
        r = self.row("GH44444")
        self.assertEqual((r["make"], r["model"], r["variant"]), ("MERCEDES-BENZ", "ID.4", "1.5VVT-iE"))

    def test_duplicates_newest_registered_wins(self):
        self.assertEqual((self.row("CD11111")["model"], self.row("CD11111")["first_registered"]), ("YARIS", "2019-02-15"))
        self.assertEqual(self.row("EF22222")["make"], "FORD")

    def test_only_valid_current_plates(self):
        plates = [r[0] for r in self.db.execute("SELECT plate FROM vehicles ORDER BY plate")]
        self.assertEqual(plates, ["AB12345", "AB98765", "CD11111", "EF22222", "GH33333", "GH44444", "IJ55555", "IJ66666", "ÆØÅ0001"])

    def test_meta(self):
        self.assertEqual(tuple(self.db.execute("SELECT export_date, vehicles FROM meta").fetchone()), ("2026-11-29", 9))
        self.assertEqual(self.count, 9)

    def test_dates_are_iso(self):
        for r in self.db.execute("SELECT first_registered, last_inspection FROM vehicles"):
            for d in r:
                if d is not None:
                    self.assertRegex(d, r"^\d{4}-\d{2}-\d{2}$")

    def test_no_marker_bytes_in_output(self):
        # Owner, user, CPR/CVR, address, leasing, insurance, VIN and losing duplicates: none may reach the file.
        with open(self.out, "rb") as f:
            raw = f.read()
        self.assertNotIn(b"MARKER", raw)
        self.assertNotIn("MARKER".encode("utf-16-le"), raw)
        self.assertEqual([n for n in os.listdir(os.path.dirname(self.out))], ["vehicles.db"])

    def test_export_date_override(self):
        out = os.path.join(self.tmp.name, "override.sqlite")
        run(self.zip, out, export_date="2026-12-01")
        with sqlite3.connect(out) as db:
            self.assertEqual(db.execute("SELECT export_date FROM meta").fetchone()[0], "2026-12-01")


def record(plate, make="VW", fuels=("Benzin",), kind=None):
    fuel = "".join(f"<KoeretoejDrivmiddelSamling><DrivmiddelStruktur><DrivkraftTypeStruktur><DrivkraftTypeNavn>{f}"
                   "</DrivkraftTypeNavn></DrivkraftTypeStruktur></DrivmiddelStruktur></KoeretoejDrivmiddelSamling>"
                   for f in fuels)
    kind = f"<KoeretoejArtNavn>{kind}</KoeretoejArtNavn>" if kind else ""
    return (f"<Statistik>{kind}<RegistreringNummerNummer>{plate}</RegistreringNummerNummer>"
            f"<KoeretoejOplysningGrundStruktur><KoeretoejBetegnelseStruktur><KoeretoejMaerkeTypeNavn>{make}"
            "</KoeretoejMaerkeTypeNavn></KoeretoejBetegnelseStruktur><KoeretoejMotorStruktur>"
            f"<KoeretoejDrivmiddelSamlingStruktur>{fuel}</KoeretoejDrivmiddelSamlingStruktur></KoeretoejMotorStruktur>"
            "</KoeretoejOplysningGrundStruktur></Statistik>")


class Bounds(unittest.TestCase):
    """A broken or substituted export must not blow up memory, disk or the index."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.zip = os.path.join(self.tmp.name, "ESStatistikListeModtag-20261129.zip")
        self.out = os.path.join(self.tmp.name, "vehicles.db")

    def tearDown(self):
        self.tmp.cleanup()

    def build(self, records):
        with zipfile.ZipFile(self.zip, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("x.xml", "<?xml version='1.0' encoding='UTF-8'?><S>" + "".join(records) + "</S>")

    def make_of(self, plate):
        with sqlite3.connect(self.out) as db:
            return db.execute("SELECT make FROM vehicles WHERE plate = ?", (plate,)).fetchone()[0]

    def test_plate_expiring_on_export_date_kept(self):
        def expiring(plate, day):
            return record(plate).replace("</RegistreringNummerNummer>", "</RegistreringNummerNummer>"
                                         f"<RegistreringNummerUdloebDato>{day}+01:00</RegistreringNummerUdloebDato>")
        self.build([expiring("ZZ00001", "2026-11-29"), expiring("ZZ00002", "2026-11-28")])
        run(self.zip, self.out)
        with sqlite3.connect(self.out) as db:
            self.assertEqual([r[0] for r in db.execute("SELECT plate FROM vehicles")], ["ZZ00001"])

    def test_equal_rank_first_record_stays(self):
        self.build([record("ZZ00001", make="FIRST"), record("ZZ00001", make="SECOND")])
        run(self.zip, self.out)
        self.assertEqual(self.make_of("ZZ00001"), "FIRST")

    def test_overwritten_duplicate_leaves_no_bytes(self):
        # the loser comes first, so it is written and then overwritten; the DROP COLUMN rewrite and VACUUM leave none of it
        loser = record("ZZ00001", make="LOSERMAKE" * 20)
        winner = record("ZZ00001", make="WINNER").replace(
            "<RegistreringNummerNummer>", "<KoeretoejRegistreringStatus>Registreret</KoeretoejRegistreringStatus>"
            "<RegistreringNummerNummer>")
        self.build([loser] + [record(f"ZZ{n:05}") for n in range(2, 300)] + [winner])
        run(self.zip, self.out)
        self.assertEqual(self.make_of("ZZ00001"), "WINNER")
        with open(self.out, "rb") as f:
            self.assertNotIn(b"LOSERMAKE", f.read())

    def test_trailer_fuel_null_motorised_kept(self):
        kinds = ["Påhængsvogn", "Campingvogn", "Sættevogn", "Påhængsredskab", "Traktorpåhængsvogn", "Blokvogn"]
        self.build([record(f"TR{n:05}", fuels=("Benzin",), kind=k) for n, k in enumerate(kinds)]
                   + [record("MB12345", fuels=("Diesel",), kind="Motordrevet blokvogn")])
        run(self.zip, self.out)
        with sqlite3.connect(self.out) as db:
            fuels = dict(db.execute("SELECT plate, fuel FROM vehicles"))
        self.assertEqual(fuels, {**{f"TR{n:05}": None for n in range(6)}, "MB12345": "Diesel"})

    def fuel_of(self, xml):
        self.build([f"<Statistik><KoeretoejArtNavn>Personbil</KoeretoejArtNavn>"
                    "<RegistreringNummerNummer>PH12345</RegistreringNummerNummer><KoeretoejOplysningGrundStruktur>"
                    f"<KoeretoejMotorStruktur><KoeretoejDrivmiddelSamlingStruktur>{xml}"
                    "</KoeretoejDrivmiddelSamlingStruktur></KoeretoejMotorStruktur></KoeretoejOplysningGrundStruktur>"
                    "</Statistik>"])
        run(self.zip, self.out)
        with sqlite3.connect(self.out) as db:
            return db.execute("SELECT fuel FROM vehicles WHERE plate = 'PH12345'").fetchone()[0]

    @staticmethod
    def fuel_block(name, primary, wh=None):
        el = (f"<KoeretoejElforbrugStruktur><KoeretoejMotorElektriskForbrug>{wh}</KoeretoejMotorElektriskForbrug>"
              "</KoeretoejElforbrugStruktur>" if wh is not None else "")
        return (f"<KoeretoejDrivmiddelSamling><DrivmiddelStruktur><DrivkraftTypeStruktur><DrivkraftTypeNavn>{name}"
                f"</DrivkraftTypeNavn></DrivkraftTypeStruktur><KoeretoejMotorDrivmiddelPrimaer>{primary}"
                f"</KoeretoejMotorDrivmiddelPrimaer>{el}</DrivmiddelStruktur></KoeretoejDrivmiddelSamling>")

    def test_plug_in_hybrid_dual_norm_blocks(self):
        """NEDC-2 + WLTP blocks for one fuel; only one carries the electric consumption."""
        self.assertEqual(self.fuel_of(self.fuel_block("Benzin", "true") + self.fuel_block("Benzin", "false", "156,5")),
                         "Benzin / El (plug-in)")

    def test_zero_electric_consumption_is_not_plug_in(self):
        self.assertEqual(self.fuel_of(self.fuel_block("Benzin", "true", "0")), "Benzin")

    def test_huge_field_dropped_import_finishes(self):
        self.build([record("AB12345", make="X" * 1_000_000)] + [record(f"CD{n:05}") for n in range(200)])
        self.assertEqual(run(self.zip, self.out), 201)
        self.assertIsNone(self.make_of("AB12345"))
        self.assertEqual(self.make_of("CD00000"), "VW")
        self.assertLess(os.path.getsize(self.out), 100_000)

    def test_huge_field_not_held_in_memory(self):
        stream = io.BytesIO(("<S>" + record("AB12345", make="X" * 20_000_000) + "</S>").encode())
        tracemalloc.start()
        try:
            for _ in importer.parse(stream):
                pass
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        self.assertLess(peak, 10_000_000)  # chunks of 1 MB come and go; the 20 MB value is never assembled

    def test_field_at_limit_kept(self):
        self.build([record("AB12345", make="M" * importer.MAX_FIELD)])
        run(self.zip, self.out)
        self.assertEqual(self.make_of("AB12345"), "M" * importer.MAX_FIELD)

    def test_fuels_capped_per_record(self):
        stream = io.BytesIO(("<S>" + record("AB12345", fuels=[f"F{n}" for n in range(1000)]) + "</S>").encode())
        got = [(r["fuels"], r.get("capped")) for r in importer.parse(stream)]
        self.assertEqual(got, [([f"F{n}" for n in range(importer.MAX_FUELS)], True)])

    def test_too_many_capped_records_refused(self):
        self.build([record("AB12345", make="X" * 300)] + [record(f"CD{n:05}") for n in range(50)])
        open(self.out, "w").write("live")
        with self.assertRaisesRegex(ValueError, "over-long"):
            run(self.zip, self.out)
        self.assertEqual(open(self.out).read(), "live")
        self.assertFalse(os.path.exists(self.out + ".tmp"))

    def test_uncompressed_ceiling(self):
        self.build([record(f"CD{n:05}") for n in range(100)])
        open(self.out, "w").write("live")
        with mock.patch.object(importer, "MAX_XML_BYTES", 10_000):
            with self.assertRaisesRegex(ValueError, "larger than"):
                run(self.zip, self.out)
        self.assertEqual(open(self.out).read(), "live")
        self.assertFalse(os.path.exists(self.out + ".tmp"))

    def test_record_ceiling(self):
        self.build([record(f"CD{n:05}") for n in range(11)])
        open(self.out, "w").write("live")
        with mock.patch.object(importer, "MAX_RECORDS", 10):
            with self.assertRaisesRegex(ValueError, "more than 10 records"):
                run(self.zip, self.out)
        self.assertEqual(open(self.out).read(), "live")
        with mock.patch.object(importer, "MAX_RECORDS", 11):
            self.assertEqual(run(self.zip, self.out), 11)


class Cli(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.zip = os.path.join(cls.tmp.name, "ESStatistikListeModtag-20261129-181215.zip")
        with zipfile.ZipFile(cls.zip, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(FIXTURE, "ESStatistikListeModtag.xml")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch("sys.stdout", out), mock.patch("sys.stderr", err):
            main([self.zip, *args])
        return out.getvalue(), err.getvalue()

    def test_json_lines(self):
        out, _ = self.cli()
        rows = [json.loads(line) for line in out.splitlines()]
        # only the losing duplicates' own (public) values may carry a marker; owner, VIN etc. never
        self.assertEqual(set(re.findall(r"MARKER\w*", out)), {"MARKER_STALE_MODEL", "MARKER_UNFINISHED"})
        self.assertEqual({tuple(r) for r in rows}, {(*importer.FIELDS, "status_date")})
        plates = [r["plate"] for r in rows]
        self.assertEqual(sorted(set(plates)), ["AB12345", "AB98765", "CD11111", "EF22222", "GH33333", "GH44444",
                                               "IJ55555", "IJ66666", "ÆØÅ0001"])
        self.assertEqual(plates.count("CD11111"), 2)  # duplicates are kept in the stream; write_sqlite picks one
        self.assertIn('"ÆØÅ0001"', out)

    def test_sqlite(self):
        db = os.path.join(self.tmp.name, "out.db")
        _, err = self.cli("--sqlite", db)
        self.assertIn("9 vehicles", err)
        with sqlite3.connect(db) as c:
            self.assertEqual(c.execute("SELECT export_date, vehicles FROM meta").fetchone(), ("2026-11-29", 9))

    def test_file_object_needs_export_date(self):
        with open(self.zip, "rb") as f:
            with self.assertRaisesRegex(ValueError, "export date unknown"):
                next(importer.read(f))
            self.assertEqual(len(list(importer.read(f, "2026-11-29"))), 11)

    def test_corrupt_zip_exits_with_message(self):
        bad = os.path.join(self.tmp.name, "ESStatistikListeModtag-20261129.zip")
        with open(self.zip, "rb") as src, open(bad, "wb") as dst:
            dst.write(src.read()[:-100])  # truncated download: central directory gone
        out = os.path.join(self.tmp.name, "bad.db")
        with self.assertRaises(SystemExit) as e:
            main([bad, "--sqlite", out])
        self.assertIn("dmr_export_reader:", str(e.exception.code))
        self.assertFalse(os.path.exists(out))
        self.assertFalse(os.path.exists(out + ".tmp"))

    def test_unknown_date_exits_with_message(self):
        bare = os.path.join(self.tmp.name, "export.zip")
        with open(self.zip, "rb") as src, open(bare, "wb") as dst:
            dst.write(src.read())
        with self.assertRaises(SystemExit) as e:
            main([bare])
        self.assertIn("export date unknown", str(e.exception.code))


if __name__ == "__main__":
    unittest.main()
