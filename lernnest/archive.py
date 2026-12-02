import re
from pathlib import Path
from zipfile import BadZipFile, ZIP_STORED, ZipFile

from .material import EXTENSIONS, MaterialLimit, prepare_file
from .schema import MAX_ARCHIVE_BYTES


def write_archive(conn, test_id, destination):
    with ZipFile(destination, "w", compression=ZIP_STORED) as package:
        for row in conn.execute("SELECT id,name,data FROM files WHERE test_id=? ORDER BY id", (test_id,)):
            name = Path(row["name"].replace("\\", "/")).name
            package.writestr(f"{row['id']}/{name}", row["data"])
    destination.seek(0)


def prepare_archive(content, directory):
    pages = []
    try:
        with ZipFile(content) as archive:
            entries = archive.infolist()
            if not 1 <= len(entries) <= 12 or sum(e.file_size for e in entries) > MAX_ARCHIVE_BYTES:
                raise MaterialLimit("Das Lernpaket darf insgesamt höchstens 64 MiB umfassen.")
            ids = set()
            for entry in entries:
                folder, _, name = entry.filename.partition("/")
                suffix = Path(name).suffix.lower()
                if not re.fullmatch(r"[1-9][0-9]{0,18}", folder) or folder in ids or "/" in name or suffix not in EXTENSIONS:
                    raise ValueError("Das ZIP enthält einen ungültigen Dateieintrag.")
                ids.add(folder)
                if len(pages) >= 40:
                    raise MaterialLimit("Das ZIP darf insgesamt höchstens 40 Seiten und Bilder enthalten.")
                try:
                    pages.extend(prepare_file(folder, suffix, archive.read(entry), directory, 40 - len(pages)))
                except MaterialLimit:
                    raise
                except Exception:
                    pages.append({"id": f"D{folder}:S1", "text": ""})
    except BadZipFile:
        raise ValueError("Das ZIP konnte nicht geöffnet werden.") from None
    if sum(len(page["text"]) for page in pages) > 60_000:
        raise MaterialLimit("Die Unterlagen überschreiten 60.000 Zeichen.")
    if sum((directory / page["image"]).stat().st_size for page in pages if "image" in page) > 25 * 1024 * 1024:
        raise MaterialLimit("Die Bilder sind für einen gemeinsamen KI-Aufruf zu groß. Teile die Unterlagen auf.")
    return pages
