# Bewerbungs-Manager im Web (https://dj-veys.de/bewerbung/)

Stellensuche, Bewerbung per KI vorbereiten, per E-Mail senden, Übersicht.
Initiativbewerbungen und das Nachfragen fehlender Kenntnisse gibt es nur in
der Desktop-App.

## Lokal

```powershell
py -m pip install -r web/requirements.txt
py web/app.py passwort
py web/app.py
```

Tests: `py -m unittest discover -s web`

## Einrichten auf dem Server

1. Code holen (als `deploy` auf dem Server):

   ```bash
   mkdir -p ~/bewerbung/data && chmod 700 ~/bewerbung/data
   git clone https://github.com/oeztuerkhamza/bewerbungs-manager.git ~/bewerbung/app
   ```

2. Persönliche Dateien hochladen (auf dem eigenen PC, im Projektordner).
   Sie enthalten Passwörter und gehören nie ins Repository.

   ```powershell
   scp Bewerbungen.csv foto_small.jpeg sıgnatur.png eigene_kenntnisse.json .claude_api_key .imap_settings.json .smtp_settings.json deploy@159.195.216.142:bewerbung/data/
   ```

3. Bauen, Passwort festlegen, starten (auf dem Server):

   ```bash
   cd ~/bewerbung/app
   export BEWERBUNG_UID=$(id -u) BEWERBUNG_GID=$(id -g)
   docker compose -f web/docker-compose.yml build
   docker compose -f web/docker-compose.yml run --rm bewerbung python web/app.py passwort
   docker compose -f web/docker-compose.yml up -d
   ```

4. nginx: den Block aus `web/nginx-bewerbung.conf` in das Repository
   `veysl-music` (`nginx/nginx.conf`) übernehmen und deployen. Danach einmal
   auf dem Server, weil die Datei einzeln eingehängt ist:

   ```bash
   cd /opt/veysl/app && docker compose up -d --force-recreate nginx
   ```

## Aktualisieren

```bash
cd ~/bewerbung/app && git pull
export BEWERBUNG_UID=$(id -u) BEWERBUNG_GID=$(id -g)
docker compose -f web/docker-compose.yml up -d --build
```

## Hinweise

- Nach dem Umzug ist die `Bewerbungen.csv` auf dem Server die aktuelle. Die
  Desktop-App auf dem PC pflegt weiter ihre eigene Kopie.
- Die App läuft unter derselben Domain wie die DJ-Seite. Eine Sicherheitslücke
  (XSS) dort träfe auch eine angemeldete Sitzung hier.
