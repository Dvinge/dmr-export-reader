"""python3 -m dmr_export_reader <zip> [--sqlite OUT] [--export-date YYYY-MM-DD]

Without --sqlite: one JSON object per record on stdout (a plate can appear more than once).
With --sqlite: one row per plate in OUT, see write_sqlite.
On a non-zero exit the JSON lines already written are incomplete; --sqlite leaves OUT untouched."""
import argparse
import json
import signal
import sys
import xml.parsers.expat
import zipfile
import zlib

from . import export_date_from_name, read, write_sqlite


def main(argv=None):
    if hasattr(signal, "SIGPIPE"):  # not on Windows
        signal.signal(signal.SIGPIPE, signal.SIG_DFL)  # `… | head` ends quietly
    ap = argparse.ArgumentParser(prog="dmr_export_reader", description="Read the DMR statistics export zip.")
    ap.add_argument("zip", help="ESStatistikListeModtag-YYYYMMDD*.zip")
    ap.add_argument("--sqlite", metavar="OUT", help="write a plate -> vehicle SQLite file instead of JSON lines")
    ap.add_argument("--export-date", help="YYYY-MM-DD, if the file name does not carry it")
    a = ap.parse_args(argv)
    date = a.export_date or export_date_from_name(a.zip)
    try:
        records = read(a.zip, date)
        if a.sqlite:
            print(f"{write_sqlite(records, a.sqlite, date):,} vehicles -> {a.sqlite}", file=sys.stderr)
        else:
            for r in records:
                sys.stdout.write(json.dumps(r, ensure_ascii=False) + "\n")
    except (ValueError, OSError, EOFError, zipfile.BadZipFile, zlib.error, xml.parsers.expat.ExpatError) as e:
        sys.exit(f"dmr_export_reader: {e}")


if __name__ == "__main__":
    main()
