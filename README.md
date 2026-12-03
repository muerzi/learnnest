# Lernnest

Lernnest ist eine selbst gehostete FastAPI-Webapp für einen Haushalt. Eltern
laden Schulunterlagen hoch, prüfen generierte Lernpakete und veröffentlichen
sie für ein Kind. Kinder lernen und wiederholen Quizze in drei Stufen.

## Lokal mit Demo-Daten starten

Voraussetzungen sind Docker mit Compose oder für den direkten Start Python
3.12. Die Demo enthält Mara (Elternkonto),
Lina und Noah (Kinderkonten) sowie „Stoffe und Stoffgemische“ für Lina. Der
Kontowechsel erscheint in der Seitenleiste. Nutze dafür fiktive Unterlagen.

```sh
docker build --target web -t lernnest-web .
docker volume create lernnest-demo
docker run --name lernnest-demo --rm -p 127.0.0.1:8000:8000 \
  -e DEMO_MODE=1 -e AI_PROVIDER=demo \
  -v lernnest-demo:/data lernnest-web
```

Danach im Browser `http://127.0.0.1:8000` öffnen. Alternativ:

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
DEMO_MODE=1 AI_PROVIDER=demo DATA_DIR=./data .venv/bin/uvicorn lernnest.app:app
```

Der Demo-Anbieter bereitet das ZIP und die Seiten vor und erzeugt ein
Beispielpaket in der gewählten Quizlänge. Die Auswertung durch KI demonstrierst
du mit einem angemeldeten Abo im Produktivmodus.
Die Demo hat einen frei zugänglichen Kontowechsel und ist für Loopback bzw. eine
private Entwicklungsumgebung gedacht. Compose setzt `DEMO_MODE=0` fest. Verwende
für Demo und Produktion getrennte Datenbanken.

## Auf dem Heimserver starten

1. Lege in Cloudflare Zero Trust einen Tunnel und eine **Self-hosted Access
   Application** für den gewünschten Hostnamen an. Erstelle eine Allow-Policy
   für die E-Mail-Adressen der Eltern und Kinder. Kopiere Team-URL und
   Application Audience (AUD) aus Zero Trust. Den Teamnamen für
   `CLOUDFLARE_TEAM_URL` findest du im Cloudflare-Dashboard unter
   **Protect & connect → Zero Trust → Settings**. Verwende den Public Hostname
   auch als `LERNSEITE_URL`, etwa `https://lernen.example.org`.
   Den **Application Audience (AUD) Tag** für `CLOUDFLARE_APP_CODE` findest du
   unter **Protect & connect → Zero Trust → Access Controls → Applications → [deine Anwendung] → Additional settings → AUD tag**.
2. Route den Public Hostname im Tunnel auf `http://web:8000`. Öffne **Protect & connect → Networking → Tunnels → [dein Tunnel]**
   und kopiere rechts den Wert unter **Tunnel token** in `CLOUDFLARE_TUNNEL_TOKEN`.
   Die Compose-Dienste veröffentlichen
   keine Host-Ports. Der Tunnel nutzt ausgehende Verbindungen.
3. Öffne im Terminal den Lernnest-Ordner und lege die Konfigurationsdatei an.

   ```sh
   cp -n .env.example .env
   chmod 600 .env
   nano .env
   ```

   Die Datei erklärt direkt über jeder Einstellung, was du eintragen musst.
   In Nano speicherst du mit **Strg+O**, **Enter** und verlässt den Editor
   mit **Strg+X**. Eine vorhandene `.env` bleibt beim Kopieren erhalten.
4. Starte die Dienste mit `docker compose up -d --build` und prüfe
   `docker compose ps`.
5. Melde dich über Cloudflare Access mit der Adresse aus `ADMIN_MAIL` an.
   Lernnest legt dieses Konto beim Start automatisch als Elternkonto an.
   Öffne **Konten**, um weitere Eltern- und Kinderkonten anzulegen. Wähle
   für jedes Kind ein vorhandenes Elternkonto. Gib die Konten auch in der
   Cloudflare-Access-Policy frei.
6. Öffne als Elternkonto **KI-Anmeldung** und klicke **Mit meinem Abo anmelden**.
   Lernnest zeigt den Link zum gewählten Anbieter. Bei Codex gib dort den
   Gerätecode ein. Bei Claude füge den vom Anbieter angezeigten Einmalcode
   in Lernnest ein. Über **Status aktualisieren** prüfst du, ob das Abo
   verbunden ist. Danach kannst du Entwürfe generieren.

`ADMIN_MAIL` muss exakt zur E-Mail-Adresse beim Access-Login passen.
Die Adresse kann einem bestehenden Elternkonto entsprechen. Beim Wechsel der
Adresse behält das bisherige Konto seine Elternrolle und verliert den Zugang
zur Kontenverwaltung. Eine Adresse eines bestehenden Kinderkontos wird beim
Start abgelehnt. In der Demo ist Mara der Admin.

Bestehende `.env`-Dateien mit den früheren Namen funktionieren weiter.
Wenn für dieselbe Einstellung beide Namen einen Wert haben, gilt der neue Name.

Für bestehende Installationen ohne `ADMIN_MAIL` bleibt die Einrichtung
per Kommandozeile verfügbar, etwa
`docker compose exec web python -m lernnest.accounts parent eltern@example.org "Eltern"`.

Die App prüft `Cf-Access-Jwt-Assertion` mit den Schlüsseln der konfigurierten
Cloudflare-Team-URL, akzeptiert RS256 und validiert Aussteller, Audience und
Gültigkeitszeitraum. Die App akzeptiert keinen frei gesetzten E-Mail-Header.

## KI-Generierung mit einem bestehenden Abo

Lernnest startet die offizielle CLI im Provider-Container. Die CLI sendet
Anfragen an ihren Anbieter und nutzt die Kontingente des angemeldeten Abos.
Lernnest braucht dafür keine Entwickler-API-Schlüssel. Bei einem Upgrade kannst
du einen früheren `OPENAI_API_KEY`-Eintrag aus der Projekt-`.env` entfernen.

### ChatGPT-Abo mit Codex

Setze `KI_ANBIETER=codex` in `.env` (Standard). Für die Anmeldung im Elternbereich
öffne **KI-Anmeldung**. Für eine serverweite Anmeldung per Terminal stehen
weiterhin diese Befehle zur Verfügung:

```sh
docker compose exec provider codex -c 'cli_auth_credentials_store="file"' -c 'forced_login_method="chatgpt"' login --device-auth
docker compose exec provider codex -c 'cli_auth_credentials_store="file"' -c 'forced_login_method="chatgpt"' login status
```

Aktiviere bei Bedarf **Gerätecode-Anmeldung** in deinen ChatGPT-Sicherheitseinstellungen.
Öffne die bei der Anmeldung angezeigte Adresse im Browser und gib den Gerätecode
ein. Die Statusprüfung soll „Logged in using ChatGPT“ anzeigen.
Die Generierung verwendet `codex exec`.

### Claude-Abo mit Claude Code

Setze `KI_ANBIETER=claude` in `.env` und starte mit `docker compose up -d --build`.
Melde dich unter **KI-Anmeldung** mit deinem Claude-Abo an. Für eine
serverweite Anmeldung per Terminal stehen weiterhin diese Befehle zur Verfügung:

```sh
docker compose exec provider claude auth login
docker compose exec provider claude auth status
```

Wähle die Anmeldung über Claude mit deinem Abo. Status `authMethod: claude.ai`
bestätigt die Browser-Anmeldung. Alternativ kannst du auf einem Rechner mit
Claude Code über `claude setup-token` einen Abo-OAuth-Token erzeugen, ihn
als `CLAUDE_ABO_TOKEN` in die Server-`.env` eintragen und den
Provider mit `docker compose up -d provider` neu erstellen. Verwahre den
Token wie ein Passwort. Die Statusprüfung zeigt dann `oauth_token` an.
Die Generierung verwendet `claude -p`.

Compose baut nur die ausgewählte CLI. Die Logins liegen in getrennten
Provider-Volumes und bleiben bei üblichen Neustarts und Image-Updates
erhalten. Nach einem Anbieterwechsel genügt `docker compose up -d --build`
und bei Bedarf die Anmeldung beim neuen Anbieter.

Anmeldungen aus der Weboberfläche sind dem jeweiligen Elternkonto
zugeordnet und werden im Provider-Volume gespeichert. Falls bereits ein
serverweiter CLI-Zugang eingerichtet ist, steht dieser bis zur persönlichen
Anmeldung weiterhin zur Verfügung.

Lernnest bündelt die Originaldateien je Lernpaket als ZIP. Das ZIP kann im
Elternbereich heruntergeladen werden und wird zur Generierung an den lokalen
Provider-Container geschickt. Er bereitet daraus Dokumenttexte und Bilder
vor. PDF-Seiten, Fotos und Scans werden von Codex oder Claude gelesen,
einschließlich sichtbaren Texts. Tesseract ist dafür nicht nötig.
Der gewählte Dienst erhält die vorbereiteten Texte, Bilder, Seitenkennungen
und die Schulstufe. App-Konten und Quizversuche gehören nicht zum Modellaufruf.

Der Provider hat eine feste CLI-Argumentliste, ein temporäres
Arbeitsverzeichnis, deaktivierte Werkzeuge und ein Zeitlimit von vier Minuten.
Codex läuft zusätzlich im schreibgeschützten Sandbox-Modus. Sein Container erhält weder das Datenvolume noch den
Docker-Socket. Die CLI-Ausgabe wird lokal als JSON validiert. Der Webdienst
prüft zudem, ob Themen alle gelesenen Seiten referenzieren und keine
unbekannten Quellen verwendet werden. Eltern prüfen die tatsächliche fachliche
Abdeckung und die Richtigkeit vor der Veröffentlichung.

## Daten, Grenzen und Betrieb

- Das benannte Volume `lernnest-data` enthält SQLite einschließlich
  Originaldateien, Seitenauswertungen, Entwürfen, Veröffentlichungen und
  Versuchen. Normale Container-Neustarts und `docker compose down` erhalten
  das Volume. Sichere es bei gestopptem Webdienst oder mittels SQLite-Backup.
  `docker compose down -v` löscht das Volume.
- Jedes Kinderkonto ist im MVP genau einem Elternkonto zugeordnet.
- Ein Webprozess verarbeitet SQLite-Jobs nacheinander. Beim Neustart werden
  unterbrochene Jobs erneut eingereiht. Ein erneuter Provider-Aufruf nach
  einem erzwungenen Stopp kann das Abo-Kontingent erneut belasten.
- Pro Paket sind zwölf Dateien à 16 MiB erlaubt. Ein Generierungsauftrag
  umfasst höchstens 64 MiB Originaldateien, 40 Seiten oder Bilder, 60.000
  Zeichen aus eingebettetem Text und 25 MiB vorbereitete Bilder.
- Bei DOCX werden Absätze, Tabellen und eingebettete Bilder im Dokumentkörper
  verarbeitet. Die Oberfläche listet unlesbare Seiten. Die Erkennung hängt
  von Bildqualität, Sprache und Schrift ab.
- Wähle im Elternbereich 1 bis 15 Fragen pro Schwierigkeitsstufe. Neue
  Entwürfe übernehmen die Auswahl als Quizlänge. Ältere Lernpakete behalten
  die bisherige Länge von bis zu fünf Fragen. Frühere Versuche bleiben erhalten.
- Die Oberfläche und Generierung verwenden Deutsch. Versuchsuhrzeiten werden
  in `Europe/Vienna` angezeigt.
- Wenn ein CLI-Aufruf fehlschlägt, prüfe Anmeldung, Abo-Kontingent, ausgehenden
  HTTPS-Zugriff und die CLI-Version. Starte die Generierung in der App erneut.
  CLI-Standardausgaben werden bewusst nicht protokolliert.

## Abnahme auf einer lokalen Instanz

Starte eine Demo mit eigener, entbehrlicher Datenbank. Die Smoke-Prüfung legt
ein zusätzliches Lernpaket und Quizversuche an. Der Access-Test verwendet
einen lokal erzeugten RSA-Schlüssel.

```sh
.venv/bin/python tests/smoke.py http://127.0.0.1:8000
PYTHONPATH=. .venv/bin/python tests/access.py
```

Die beiden CLI-Protokolle einschließlich der Anmeldeübergabe lassen sich mit
simulierten CLI-Prozessen ohne Abo testen:

```sh
PYTHONPATH=. .venv/bin/python tests/provider_flow.py
```
