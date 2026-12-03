import io
from pathlib import Path
from zipfile import ZipFile

import pymupdf as fitz
from docx import Document
from docx.parts.image import ImagePart
from docx.table import Table
from docx.text.paragraph import Paragraph
from PIL import Image, ImageOps
from pillow_heif import register_heif_opener

from .schema import Package

register_heif_opener()
Image.MAX_IMAGE_PIXELS = 30_000_000
EXTENSIONS = {".pdf", ".jpg", ".jpeg", ".png", ".heic", ".docx", ".txt"}


def save_image(image, destination):
    image = ImageOps.exif_transpose(image).convert("RGB")
    image.thumbnail((1800, 1800))
    image.save(destination, "JPEG", quality=83)


def prepare_file(document_id, suffix, data, directory, limit):
    """Adapt images and document formats for the CLI without performing OCR."""
    def source(number, text="", image=None):
        reference = f"D{document_id}:S{number}"
        entry = {"id": reference, "text": text.strip()}
        if image is not None:
            path = directory / (reference.replace(":", "-") + ".jpg")
            save_image(image, path)
            entry["image"] = path.name
        return entry

    if suffix == ".pdf":
        with fitz.open(stream=data, filetype="pdf") as doc:
            if doc.needs_pass or not len(doc):
                raise ValueError("PDF ist leer oder gesperrt.")
            if len(doc) > limit:
                raise MaterialLimit("Das ZIP darf insgesamt höchstens 40 Seiten und Bilder enthalten.")
            pages = []
            for number, sheet in enumerate(doc, 1):
                scale = min(3, 1800 / max(sheet.rect.width, sheet.rect.height))
                pix = sheet.get_pixmap(matrix=fitz.Matrix(scale, scale), colorspace=fitz.csRGB)
                image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
                pages.append(source(number, sheet.get_text(), image))
            return pages
    if suffix == ".txt":
        return [source(1, data.decode("utf-8-sig"))]
    if suffix == ".docx":
        with ZipFile(io.BytesIO(data)) as archive:
            if sum(member.file_size for member in archive.infolist()) > 60_000_000:
                raise ValueError("DOCX ist entpackt zu groß.")
        doc = Document(io.BytesIO(data))
        lines = []
        for block in doc.iter_inner_content():
            if isinstance(block, Paragraph):
                lines.append(block.text)
            elif isinstance(block, Table):
                lines.extend(" | ".join(cell.text for cell in row.cells) for row in block.rows)
        images = [part for part in doc.part.related_parts.values() if isinstance(part, ImagePart)]
        if len(images) + 1 > limit:
            raise MaterialLimit("Das ZIP darf insgesamt höchstens 40 Seiten und Bilder enthalten.")
        pages = [source(1, "\n".join(lines))]
        for number, part in enumerate(images, 2):
            try:
                with Image.open(io.BytesIO(part.blob)) as image:
                    pages.append(source(number, image=image))
            except (OSError, ValueError, Image.DecompressionBombError):
                pages.append({"id": f"D{document_id}:S{number}", "text": ""})
        return pages
    with Image.open(io.BytesIO(data)) as image:
        return [source(1, image=image)]


class MaterialLimit(ValueError):
    pass


def demo_package(sources=None):
    refs = sources or ["D1:S1"]
    topics = [
        dict(title="Lösungen", explanation="In einer Lösung verteilen sich die gelösten Teilchen gleichmäßig. In Salzwasser kannst du das Salz mit bloßem Auge nicht mehr erkennen.", examples=["Rühre Salz in ein Glas Wasser. Nach dem Auflösen sieht das Wasser klar aus."], terms=[dict(term="Lösung", meaning="Ein Gemisch, das überall gleich aussieht.")], sources=refs),
        dict(title="Stoffgemische trennen", explanation="Sand löst sich in Wasser nicht. Ein Filter hält die Sandkörner zurück. Gelöstes Salz geht durch einen Papierfilter hindurch. Beim Verdunsten bleibt das Salz zurück.", examples=["Gieße Sandwasser durch einen Kaffeefilter. Die Sandkörner bleiben im Filter."], terms=[dict(term="Filtrieren", meaning="Feste Teilchen mit einem Filter aus einer Flüssigkeit abtrennen.")], sources=refs),
    ]
    content = {
        "leicht": [
            (0, "Welches Gemisch ist eine Lösung?", ["Salzwasser", "Sand in Wasser", "Kiesel in Wasser"], 0, "Das Salz löst sich auf und verteilt sich gleichmäßig im Wasser.\nDarum ist das Salzwasser überall gleich zusammengesetzt und heißt Lösung."),
            (1, "Was bleibt beim Filtrieren von Sandwasser im Filter?", ["Wasser", "Sand", "Luft"], 1, "Die Sandkörner sind zu groß für die kleinen Öffnungen im Papierfilter.\nDas Wasser fließt durch den Filter und der Sand bleibt zurück."),
        ],
        "mittel": [
            (1, "Du hast Sand und Wasser gemischt. Wie gewinnst du den Sand zurück?", ["Umrühren", "Salz hinzufügen", "Filtrieren"], 2, "Ein Papierfilter hält die Sandkörner zurück und lässt das Wasser durch.\nSo kannst du den Sand aus dem Filter nehmen."),
            (0, "Zwei Gläser enthalten Salz- und Sandwasser. Wo kannst du Körner sehen?", ["Im Sandwasser", "Im Salzwasser", "In beiden Gläsern"], 0, "Sand löst sich nicht auf und bleibt als sichtbare Körner im Wasser.\nDas Salz löst sich auf und ist daher nicht mehr als Körner zu sehen."),
        ],
        "schwer": [
            (1, "Du filterst klares Salzwasser. Warum schmeckt das Wasser danach immer noch salzig?", ["Der Filter fügt Salz hinzu", "Gelöste Teilchen gelangen durch den Filter", "Das Wasser verdunstet sofort"], 1, "Die gelösten Salzteilchen sind klein genug, um mit dem Wasser durch den Filter zu fließen.\nDarum ist im gefilterten Wasser weiterhin Salz gelöst."),
            (0, "Zucker löst sich in Wasser. Wie kannst du ihn aus der Lösung zurückgewinnen?", ["Mit einem Sieb", "Mit einem Papierfilter", "Das Wasser langsam verdunsten lassen"], 2, "Beim Verdunsten geht das Wasser als Wasserdampf in die Luft über.\nDer Zucker bleibt im Gefäß zurück und kann Kristalle bilden."),
        ],
    }
    return Package.model_validate(dict(topics=topics, pools={
        level: [dict(topic=topics[i]["title"], prompt=prompt, options=options, correct=right, feedback=feedback, sources=refs)
                for i, prompt, options, right, feedback in rows]
        for level, rows in content.items()
    }))
