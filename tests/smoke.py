"""Run against a disposable, running Lernnest demo: python tests/smoke.py [base URL]."""

import html
import io
import json
import re
import sys
import time
from uuid import uuid4
from zipfile import ZipFile

import httpx
import pymupdf
from PIL import Image, ImageDraw, ImageFont

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"


def check(response, status=200):
    assert response.status_code == status, (response.request.url, response.status_code, response.text[:500])
    return response


def csrf(client):
    return re.search(r'name="csrf" value="([^"]+)"', check(client.get("/")).text)[1]


def post(client, route, status=303, **values):
    return check(client.post(route, data={"csrf": csrf(client), **values}), status)


def files():
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_text((55, 60), "Salz verteilt sich im Wasser. Salzwasser ist eine Loesung.")
        pdf.new_page()
        pdf_bytes = pdf.tobytes()
    photo = Image.new("RGB", (1100, 330), "white")
    ImageDraw.Draw(photo).text((40, 100), "Sand remains in the filter.", fill="black", font=ImageFont.load_default(size=58))
    output = io.BytesIO()
    photo.save(output, format="JPEG")
    return [("files", ("Blatt.pdf", pdf_bytes, "application/pdf")),
            ("files", ("Foto.jpg", output.getvalue(), "image/jpeg")),
            ("files", ("Kaputt.png", b"invalid image", "image/png"))]


def run(mara, lina, noah):
    post(lina, "/demo/lina")
    post(noah, "/demo/noah")
    name = f"Stoffe und Stoffgemische {uuid4().hex[:8]}"
    edit = post(mara, "/tests/new", title=name, subject="Chemie", child="lina@example.test", grade="7").headers["location"]
    root = edit.removesuffix("/edit")
    learn = "/lernen/" + root.split("/")[-1]
    result = root + "/results"

    check(mara.post(root + "/files", data={"csrf": csrf(mara)}, files=files()), 303)
    archive = check(mara.get(root + "/unterlagen.zip"))
    with ZipFile(io.BytesIO(archive.content)) as bundle:
        assert {name.split("/")[-1] for name in bundle.namelist()} == {"Blatt.pdf", "Foto.jpg", "Kaputt.png"}
    check(lina.get(root + "/unterlagen.zip"), 404)
    check(lina.get("/ki-anmeldung"), 404)
    post(mara, root + "/generate", question_count=2)
    stop = time.monotonic() + 40
    while time.monotonic() < stop:
        page = check(mara.get(edit)).text
        if 'id="entwurf"' in page:
            break
        assert "Verarbeitung fehlgeschlagen" not in page
        time.sleep(0.5)
    else:
        raise AssertionError("Entwurf wurde nicht fertig")
    file_route = re.search(r'href="([^"]+/files/\d+)"', page)[1]
    assert page.count(" · Gelesen") == 3, page
    assert "Nicht lesbar oder leer." in page
    assert check(mara.get(file_route)).content.startswith(b"%PDF")
    check(lina.get(learn), 404)
    check(lina.get(edit), 404)
    check(lina.get(file_route), 404)
    check(lina.get(root + "/jobs/1"), 404)
    check(lina.get(result), 404)
    print("Original-ZIP, PDF- und Bildvorbereitung, Dateifehler und Zugriff auf Entwurf, Datei, Job und Ergebnisse geprüft.")

    post(mara, root + "/publish")
    assert name in check(lina.get(learn)).text
    check(noah.get(learn), 404)
    check(noah.post(learn + "/quiz", data={"csrf": csrf(noah), "level": "leicht"}), 404)
    links = []
    correct = {"Welches Gemisch ist eine Lösung?": "Salzwasser",
               "Was bleibt beim Filtrieren von Sandwasser im Filter?": "Sand"}
    for index in range(2):
        link = post(lina, learn + "/quiz", level="leicht").headers["location"]
        links.append(link)
        quiz = check(lina.get(link)).text
        assert "Richtige Antwort" not in quiz and "Die Sandkörner sind zu groß" not in quiz
        check(mara.get(link), 404)
        check(noah.get(link), 404)
        groups = re.findall(r'<h2 id="q\d+">(.*?)</h2>\s*<div role="radiogroup".*?>(.*?)</div>', quiz, re.S)
        assert len(groups) == 2
        answers = {}
        for question_index, (prompt, markup) in enumerate(groups):
            options = re.findall(r'value="(\d+)" required><span>(.*?)</span>', markup)
            right = next(value for value, label in options if html.unescape(label) == correct[html.unescape(prompt)])
            answers[f"q{question_index}"] = right if index == 0 else next(value for value, _ in options if value != right)
        post(lina, link, **answers)
        post(lina, link, **answers)
        assert ("2 <span>/ 2" if index == 0 else "0 <span>/ 2") in check(lina.get(link)).text
        check(noah.get(link), 404)
    overview = check(mara.get(result)).text
    assert "2 Versuche" in overview and "2 / 2" in overview and "0 / 2" in overview
    assert all(link in overview for link in links)
    print("Veröffentlichung, zwei Wiederholungen, serverseitige Wertung, doppelte Abgabe und fremde Versuche geprüft.")

    old = check(mara.get(links[0])).text
    package = json.loads(html.unescape(re.search(r'name="draft" value="([^"]+)"', check(mara.get(edit)).text)[1]))
    package["topics"][0]["explanation"] += " Neue Erklärung für die zweite Fassung."
    for question in package["pools"]["leicht"]:
        question["feedback"] = "Neue Rückmeldung für die zweite Fassung."
    post(mara, root + "/draft", draft=json.dumps(package))
    assert "Neue Erklärung" not in check(lina.get(learn)).text
    post(mara, root + "/publish")
    assert "Neue Erklärung" in check(lina.get(learn)).text
    assert check(mara.get(links[0])).text == old
    print("Getrennte Entwurfsfassung und unveränderte frühere Auswertung geprüft.")
    post(mara, root + "/generate", question_count=16, status=422)
    post(mara, root + "/generate", question_count=7)
    stop = time.monotonic() + 40
    while time.monotonic() < stop:
        page = check(mara.get(edit)).text
        if "Leicht · 7 Fragen" in page:
            break
        time.sleep(0.5)
    else:
        raise AssertionError("Entwurf mit sieben Fragen wurde nicht fertig")
    post(mara, root + "/publish")
    extra = post(lina, learn + "/quiz", level="leicht").headers["location"]
    assert len(re.findall(r'<h2 id="q\d+">', check(lina.get(extra)).text)) == 7
    post(lina, extra, **{f"q{index}": "0" for index in range(7)})
    assert check(mara.get(links[0])).text == old
    print("Individuelle Fragenanzahl bis in das veröffentlichte Quiz geprüft.")
    print(f"PERSIST_CHECK {edit} {file_route} {result} {' '.join(links)}")


if __name__ == "__main__":
    with httpx.Client(base_url=BASE, trust_env=False) as mara, \
         httpx.Client(base_url=BASE, trust_env=False) as lina, \
         httpx.Client(base_url=BASE, trust_env=False) as noah:
        run(mara, lina, noah)
