#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Jeden Morgen bis zu 20 zugeschnittene Bewerbungen - Versand erst nach Freigabe.

    py tagesbewerbung.py vorbereiten          # suchen, auswaehlen, Mappen bauen
    py tagesbewerbung.py liste                # heutige Liste zeigen
    py tagesbewerbung.py senden alle          # Mail-Bewerbungen verschicken
    py tagesbewerbung.py senden 1 4 7         # nur diese Nummern
    py tagesbewerbung.py senden alle --ohne=3,9
    py tagesbewerbung.py erledigt 2 5         # Portal-Bewerbungen eintragen
    py tagesbewerbung.py offen 6 "CAPTCHA"    # Portal-Bewerbung bleibt beim Menschen

Quellen:
  - Jobsuche der Bundesagentur (jobsuche.py), gefiltert auf
    * vor Ort: hoechstens MAX_KM Luftlinie von Littenweiler (~30-40 Minuten)
    * Remote in Deutschland: Homeoffice laut Anzeige ueberwiegend/komplett
  - extern.json im Tagesordner: Anzeigen, die Claude morgens in Chrome auf
    LinkedIn, Indeed, XING und freelancermap gefunden hat (mit Volltext).

Ausgewaehlt wird nach Passung (stellen_abgleich), beste zuerst. Die Mappe
entsteht mit bewerbung_pipeline.erstelle_mappe - der Lebenslauf behauptet
also weiterhin nichts, was nicht belegt ist.

Gesendet wird NUR mit 'senden' bzw. 'erledigt', also nach ausdruecklicher
Freigabe. Mit Mail-Adresse geht die Bewerbung per SMTP raus; ohne Adresse
ist sie eine Portal-Bewerbung, die Claude in Chrome abschickt und danach
mit 'erledigt' einträgt.
"""

import csv
import io
import json
import os
import re
import smtplib
import sys
import time
from datetime import date, datetime, timedelta
from email.message import EmailMessage

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE_DIR)

import bewerbung_pipeline as pipeline   # noqa: E402
import jobsuche                         # noqa: E402

MAPPEN_DIR = os.path.join(BASE_DIR, 'bewerbungen')
GESENDET_DATEI = os.path.join(BASE_DIR, '.tages_gesendet.json')
TRACKER_CSV = os.path.join(BASE_DIR, 'Bewerbungen.csv')
TRACKER_XLSX = os.path.join(BASE_DIR, 'Bewerbungen.xlsx')
IMAP_DATEI = os.path.join(BASE_DIR, '.imap_settings.json')
SMTP_DATEI = os.path.join(BASE_DIR, '.smtp_settings.json')
ZEUGNIS_DIR = os.path.join(BASE_DIR, 'Zeugnis')

ANZAHL = 20
# 30-40 Minuten von Littenweiler: mit Auto oder Bahn sind das in der Region
# grob 30 km Luftlinie (Emmendingen, Waldkirch, Bad Krozingen, Kirchzarten).
MAX_KM = 30
# Anzeigen der letzten 7 Tage - die BA kennt nur 1/7/14/28.
TAGE = 7
# Neue Anzeigentexte pro Lauf; der Rest kommt aus dem Zwischenspeicher.
MAX_NEU_LADEN = 250
# Pause zwischen zwei Mails, damit das Postfach nicht als Spam gilt.
MAIL_PAUSE = 25

REMOTE_TEXT = re.compile(
    r'(100\s*%\s*(remote|home\s*-?office|mobil)|full[- ]?remote|fully remote'
    r'|vollst(ä|ae)ndig (remote|mobil|im home)|komplett (remote|mobil|im home)'
    r'|remote[- ]first|ortsunabh(ä|ae)ngig|deutschlandweit remote'
    r'|remote \(?deutschland|work from anywhere|remote-only|nur remote)', re.I)

# Was die BA unter IT-Begriffen sonst noch liefert und nicht passt.
UNPASSEND = re.compile(r'(minijob|aushilfe|elektri|mechatron|vertrieb|sales'
                       r'|verkäuf|kundenberater)', re.I)
# Senior im Titel filtert schon jobsuche.ist_ausgeschlossen; das hier faengt
# Anzeigen, die erst im Text Senior-Erfahrung verlangen (ab 5 Jahre).
SENIOR_TEXT = re.compile(
    r'(senior[- ]?(niveau|level)|als senior\b'
    r'|langj(ä|ae)hrige\w* (berufs)?erfahrung'
    r'|(?<!\d-)(?<!\d–)(?<!- )(?<!– )(?<!bis )(?<![,.])\b([5-9]|1\d)\s*\+?\s*'
    r'(?:(-|–|bis)\s*\d+\s*)?(jahren?|years)\W+(\w+\W+){0,3}?'
    r'(berufserfahrung|erfahrung|experience))', re.I)
# Deutsch auf C2- oder Muttersprachniveau. "C1/C2" oder "C1-C2" laesst C1 zu,
# ein C2 hinter "Englisch" meint nicht Deutsch.
DEUTSCH_C2 = re.compile(
    r'(deutsch|german)(?:(?!englisch|english)[^.;\n]){0,80}?'
    r'(?<!c1/)(?<!c1-)(?<!c1–)(?<!c1 - )(?<!c1 – )(?<!c1 bis )\bc2\b'
    r'|\bc2\b[- ]?(niveau)?\W{0,3}(deutsch|german)'
    r'|muttersprachlich\w* deutsch|deutsch\w* (auf |als )?muttersprach', re.I)
# Will die Anzeige Zeugnisse, kommen sie in die Gesamt-PDF. Ein
# Fuehrungszeugnis ist etwas anderes; "certificates" meint oft TLS.
FRAGT_ZEUGNIS = re.compile(r'(?<!führungs)(?<!fuehrungs)zeugnis'
                           r'|work references|reference letters'
                           r'|letters of reference', re.I)
IT_TITEL = re.compile(r'(\bit\b|it-|software|entwickl|developer|engineer'
                      r'|admin|support|devops|web|fullstack|frontend|backend'
                      r'|informatik|system)', re.I)
MIN_PASSUNG = 40

GEHALT = '45.000-50.000 EUR brutto/Jahr'
HINWEIS_GEHALT = ('Gehaltsvorstellung des Bewerbers: %s. Nur wenn die '
                  'Anzeige nach einer Gehaltsvorstellung fragt, setze das '
                  'Feld "gehalt" darauf (in der Sprache des Briefs); sonst '
                  'bleibt "gehalt" leer.' % GEHALT)

STUNDENSATZ = '60 EUR/Stunde (480 EUR/Tag)'
HINWEIS_SATZ = ('Stundensatz des Bewerbers als Contractor: %s. Nur wenn die '
                'Anzeige nach Rate oder Gehaltsvorstellung fragt, setze das '
                'Feld "gehalt" darauf (in der Sprache des Briefs); sonst '
                'bleibt "gehalt" leer.' % STUNDENSATZ)

HINWEIS_EN = ('Die Anzeige ist auf Englisch. Schreibe alle Texte (betreff, '
              'anrede, absaetze, highlights, email_betreff, email_text) auf '
              'Englisch und setze "sprache" auf "en".')
HINWEIS_REMOTE_DE = ('Remote-Stelle: erwaehne knapp, dass der Bewerber '
                     'vollstaendig remote aus Freiburg arbeitet und fuer '
                     'Termine vor Ort anreisen kann.')
HINWEIS_REMOTE_AUSLAND = (
    'Remote-Stelle bei einem Unternehmen ausserhalb Deutschlands: der '
    'Bewerber arbeitet remote aus Freiburg (Zeitzone CET) und steht als '
    'Contractor/Freelancer (B2B) oder in Anstellung zur Verfuegung. Behaupte '
    'KEINE bereits bestehende eigene Firma.')


# ─── HILFEN ──────────────────────────────────────────────────────────────────
def _laden(pfad, standard):
    try:
        with io.open(pfad, encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return standard


def _speichern(pfad, daten):
    with io.open(pfad, 'w', encoding='utf-8') as f:
        json.dump(daten, f, ensure_ascii=False, indent=1)


def tag_ordner(datum=None):
    return os.path.join(MAPPEN_DIR, datum or date.today().isoformat())


def fordert_senior(text):
    """Verlangt der Anzeigentext Senior-Erfahrung? 'unsere langjaehrige
    Erfahrung' oder 'seit 15 Jahren' meint die Firma, nicht den Bewerber;
    'Junior bis Senior Level' steht allen offen."""
    for m in SENIOR_TEXT.finditer(text or ''):
        davor = text[max(0, m.start() - 20):m.start()].lower()
        if not any(w in davor for w in ('unser', 'seit', 'wir ', 'junior',
                                        'mitarbeit', 'team')):
            return True
    return False


def _norm(text):
    return ' '.join(re.sub(r'[^a-z0-9äöüß ]+', ' ', (text or '').lower()).split())


# ─── TRACKER (Bewerbungen.csv / .xlsx, wie im Bewerbungs-Manager) ───────────
KOPF = ['Firma / Unternehmen', 'Position / Stelle', 'Status / Ergebnis', 'Datum']


def tracker_lesen():
    """Neuere Datei gewinnt - dieselbe Regel wie im Bewerbungs-Manager."""
    xlsx = os.path.isfile(TRACKER_XLSX)
    csv_da = os.path.isfile(TRACKER_CSV)
    zeilen = []
    if xlsx and (not csv_da or os.path.getmtime(TRACKER_XLSX)
                 >= os.path.getmtime(TRACKER_CSV)):
        try:
            from openpyxl import load_workbook
            for r in load_workbook(TRACKER_XLSX).active.iter_rows(
                    values_only=True):
                z = [str(v).strip() if v is not None else '' for v in r]
                if any(z):
                    zeilen.append(z)
        except Exception:
            zeilen = []
    if not zeilen and csv_da:
        with io.open(TRACKER_CSV, encoding='utf-8-sig', newline='') as f:
            zeilen = list(csv.reader(f))
    return zeilen or [list(KOPF)]


def tracker_eintragen(firma, stelle, status='Beworben'):
    zeilen = tracker_lesen()
    datum = date.today().strftime('%d.%m.%Y')
    for z in zeilen[1:]:
        if len(z) >= 2 and _norm(z[0]) == _norm(firma) \
                and _norm(z[1]) == _norm(stelle):
            z[2:4] = [status, datum]
            break
    else:
        zeilen.append([firma, stelle, status, datum])
    with io.open(TRACKER_CSV, 'w', encoding='utf-8-sig', newline='') as f:
        csv.writer(f).writerows(zeilen)
    try:
        from openpyxl import Workbook
        wb = Workbook()
        ws = wb.active
        ws.title = 'Bewerbungen'
        for z in zeilen:
            ws.append(z)
        wb.save(TRACKER_XLSX)
    except PermissionError:
        print('  ! Bewerbungen.xlsx ist geoeffnet - nur die CSV ist aktuell.')
    except ImportError:
        pass


# Dieselbe Firma erst wieder, wenn die letzte Bewerbung ~6 Monate her ist.
SPERRE_TAGE = 182
RECHTSFORM = re.compile(r'\b(gmbh|mbh|ag|kg|se|ug|co|ev|e v|inc|ltd|llc'
                        r'|haftungsbeschränkt)\b')


def _firma(name):
    """'ifm electronic GmbH' und 'ifm electronic' sind dieselbe Firma."""
    return ' '.join(RECHTSFORM.sub(' ', _norm(name)).split())


def schon_beworben():
    """Gesendete URLs und Firmen mit Bewerbung in den letzten SPERRE_TAGE
    Tagen. Aeltere Bewerbungen sperren die Firma nicht mehr, Initiativ-
    bewerbungen nie: eine echte Anzeige ist etwas anderes."""
    urls = set(_laden(GESENDET_DATEI, []))
    grenze = date.today() - timedelta(days=SPERRE_TAGE)
    firmen = set()
    for z in tracker_lesen()[1:]:
        if not z or not z[0]:
            continue
        if len(z) > 1 and 'initiativ' in z[1].lower():
            continue
        try:
            datum = datetime.strptime((z + [''] * 4)[3][:10], '%d.%m.%Y').date()
        except ValueError:
            datum = date.today()        # ohne lesbares Datum: gesperrt
        if datum >= grenze:
            firmen.add(_firma(z[0]))
    return urls, firmen


# ─── KANDIDATEN ──────────────────────────────────────────────────────────────
def ba_kandidaten(log=print):
    """Treffer der BA: in der Naehe oder ueberwiegend remote."""
    log('Jobsuche der BA, letzte %d Tage ...' % TAGE)
    roh = jobsuche.sammle(TAGE)
    zeilen = jobsuche.aufbereiten(roh, set(), TAGE)
    nah_oder_ho = [z for z in zeilen
                   if (z['km'] is not None and z['km'] <= MAX_KM)
                   or z.get('homeoffice')]
    log('%d von %d Anzeigen in %d km oder mit Homeoffice.'
        % (len(nah_oder_ho), len(zeilen), MAX_KM))
    jobsuche.bewerte(nah_oder_ho, nur_unbeworbene=False,
                     hoechstens=MAX_NEU_LADEN, log=log)

    cache = _laden(jobsuche.CACHE_DATEI, {})
    ergebnis = []
    for z in nah_oder_ho:
        text = cache.get(z['url']) or ''
        if z['km'] is not None and z['km'] <= MAX_KM:
            z['art'] = 'vor Ort'
        elif ((z.get('homeoffice_prozent') or 0) >= 80
              or REMOTE_TEXT.search(z['titel'] + ' ' + text)):
            z['art'] = 'Remote DE'
        else:
            continue        # nur "Homeoffice nach Vereinbarung", zu weit weg
        z['quelle'] = 'Arbeitsagentur'
        ergebnis.append(z)
    return ergebnis


def externe_kandidaten(ordner, log=print):
    """extern.json aus dem Tagesordner (von Claude in Chrome gesammelt).

    Jeder Eintrag: titel, firma, url, text, quelle, art
    ('vor Ort' | 'Remote DE' | 'Remote Ausland'), optional ort und km.
    Der Text landet im Anzeigen-Zwischenspeicher, damit die Pipeline ihn
    nicht noch einmal (ohne Anmeldung) holen muss.
    """
    import stellen_abgleich as sa
    eintraege = _laden(os.path.join(ordner, 'extern.json'), [])
    if not eintraege:
        log('Keine extern.json - nur Anzeigen der Arbeitsagentur.')
        return []
    cache = _laden(jobsuche.CACHE_DATEI, {})
    ergebnis = []
    for e in eintraege:
        text = (e.get('text') or '').strip()
        if not (e.get('url') and e.get('titel') and len(text) > 200):
            continue
        if jobsuche.ist_ausgeschlossen(e['titel']):
            continue
        cache[e['url']] = text
        treffer, luecken, _ = sa.abgleich(text)
        nah = [n for n, _x in sa.verwandte(luecken, naehe='nah')]
        gefordert = len(treffer) + len(luecken)
        ergebnis.append({
            'titel': e['titel'], 'firma': e.get('firma') or '',
            'ort': e.get('ort') or '', 'km': e.get('km'),
            'url': e['url'], 'quelle': e.get('quelle') or 'extern',
            'art': e.get('art') or 'Remote DE',
            'gefordert': gefordert,
            'passung': (round(100.0 * (len(treffer) + 0.5 * len(nah))
                              / gefordert) if gefordert >= 4 else None),
        })
    with io.open(jobsuche.CACHE_DATEI, 'w', encoding='utf-8') as f:
        json.dump(cache, f, ensure_ascii=False)
    log('%d externe Anzeigen aus extern.json.' % len(ergebnis))
    return ergebnis


def auswahl(kandidaten):
    """Ohne Bereits-Beworbenes, beste Passung zuerst, je Firma nur die
    passendste Stelle."""
    urls, firmen = schon_beworben()
    rest = []
    for z in kandidaten:
        if UNPASSEND.search(z['titel']) or not IT_TITEL.search(z['titel']):
            continue
        if z.get('passung') is not None and z['passung'] < MIN_PASSUNG:
            continue
        if z['url'] in urls or _firma(z['firma']) in firmen:
            continue
        rest.append(z)
    rest.sort(key=lambda z: (-(z['passung'] if z.get('passung') is not None
                               else 35),        # unbewertet: Mittelfeld
                             -(z.get('gefordert') or 0)))
    gesehen = set()
    einmal = []
    for z in rest:
        firma = _firma(z['firma'])
        if firma not in gesehen:
            gesehen.add(firma)
            einmal.append(z)
    return einmal


# ─── VORBEREITEN ─────────────────────────────────────────────────────────────
def _hinweise(z, text):
    import generate_lebenslauf as gl
    teile = []
    if gl.erkenne_sprache(text) == gl.SPRACHE_EN:
        teile.append(HINWEIS_EN)
    if z['art'] == 'Remote DE':
        teile.append(HINWEIS_REMOTE_DE)
    elif z['art'] == 'Remote Ausland':
        teile.append(HINWEIS_REMOTE_AUSLAND)
    # freelancermap sind Freelance-Projekte, auch in Deutschland: Stundensatz.
    if z['art'] == 'Remote Ausland' or \
            (z.get('quelle') or '').lower() == 'freelancermap':
        teile.append(HINWEIS_SATZ)
    else:
        teile.append(HINWEIS_GEHALT)
    return '\n'.join(teile)


def zeugnisse():
    """Zeugnisse aus Zeugnis/, Arbeitszeugnisse zuerst - ohne Berufsschule."""
    try:
        namen = [n for n in os.listdir(ZEUGNIS_DIR)
                 if n.lower().endswith('.pdf')
                 and not re.search(r'berufs?schul', n, re.I)]
    except OSError:
        return []
    namen.sort(key=lambda n: ('arbeitszeugnis' not in n.lower()
                              and 'zwischenzeugnis' not in n.lower(), n))
    return [os.path.join(ZEUGNIS_DIR, n) for n in namen]


def _zusammenfuegen(dateien, ziel, anhang=()):
    """Deckblatt, Anschreiben, Lebenslauf (+ Anhang) -> eine PDF."""
    from pypdf import PdfWriter
    reihenfolge = ('Deckblatt', 'Anschreiben', 'Lebenslauf')
    schreiber = PdfWriter()
    for teil in reihenfolge:
        for pfad in dateien:
            if teil in os.path.basename(pfad):
                schreiber.append(pfad)
    for pfad in anhang:
        schreiber.append(pfad)
    schreiber.write(ziel)
    return ziel


def vorbereiten(anzahl=ANZAHL):
    ordner = tag_ordner()
    os.makedirs(ordner, exist_ok=True)
    tag_datei = os.path.join(ordner, 'tag.json')
    tag = _laden(tag_datei, [])
    if tag:
        print('Heute schon vorbereitet (%d Eintraege). Neu: tag.json loeschen.'
              % len(tag))
        return zeige_liste()

    kandidaten = auswahl(externe_kandidaten(ordner) + ba_kandidaten())
    print('%d unbeworbene Kandidaten, Ziel %d Mappen.\n'
          % (len(kandidaten), anzahl))

    cache = _laden(jobsuche.CACHE_DATEI, {})
    for z in kandidaten:
        if len(tag) >= anzahl:
            break
        text = cache.get(z['url']) or ''
        grund = ('Senior' if fordert_senior(text)
                 else 'Deutsch C2' if DEUTSCH_C2.search(text) else None)
        if grund:
            print('  %s verlangt, uebersprungen: %s | %s'
                  % (grund, z['firma'], z['titel']))
            continue
        nr = len(tag) + 1
        ergebnis = {}
        print('─' * 70)
        try:
            status = pipeline.erstelle_mappe(
                z, basis=ordner, hinweise=_hinweise(z, text),
                ergebnis=ergebnis)
        except Exception as fehler:
            print('  Mappe fehlgeschlagen: %s' % fehler)
            continue
        if status != 0 or len(ergebnis.get('dateien') or []) < 2:
            continue

        alt = ergebnis['ordner']
        neu = os.path.join(ordner, '%02d - %s' % (nr, os.path.basename(alt)))
        if os.path.isdir(neu):
            neu = alt
        else:
            os.rename(alt, neu)
        dateien = [os.path.join(neu, os.path.basename(p))
                   for p in ergebnis['dateien']]
        anhang = zeugnisse() if FRAGT_ZEUGNIS.search(text) else []
        gesamt = _zusammenfuegen(
            dateien, os.path.join(neu, 'Hamza_Oeztuerk_Bewerbung.pdf'), anhang)
        cfg = ergebnis['cfg']
        import generate_lebenslauf as gl
        tag.append({
            'nr': nr, 'titel': z['titel'], 'firma': z['firma'],
            'stelle': cfg.get('stelle') or z['titel'],
            'ort': z.get('ort') or '', 'km': z.get('km'), 'art': z['art'],
            'quelle': z['quelle'], 'url': z['url'],
            'passung': z.get('passung'),
            'sprache': gl.sprache_aus_cfg(cfg),
            'empfaenger': ergebnis.get('empfaenger'),
            'weg': 'Mail' if ergebnis.get('empfaenger') else 'Portal',
            'betreff': cfg.get('email_betreff') or cfg.get('betreff') or '',
            'mailtext': cfg.get('email_text') or '',
            'ordner': neu, 'pdf': gesamt,
            'warnungen': cfg.get('warnungen') or [],
            'status': 'offen',
        })
        _speichern(tag_datei, tag)

    schreibe_liste(tag, ordner)
    return zeige_liste()


def schreibe_liste(tag, ordner):
    zeilen = ['# Bewerbungen %s' % os.path.basename(ordner), '',
              '| Nr | Passung | Art | Weg | Sprache | Firma | Stelle | Ort | Quelle |',
              '|---|---|---|---|---|---|---|---|---|']
    for e in tag:
        zeilen.append('| %d | %s | %s | %s | %s | %s | [%s](%s) | %s | %s |' % (
            e['nr'], ('%d%%' % e['passung']) if e.get('passung') is not None
            else '–', e['art'], e['weg'], e['sprache'].upper(), e['firma'],
            e['titel'].replace('|', '/'), e['url'],
            ('%s (%s km)' % (e['ort'], e['km'])) if e.get('km') is not None
            else e['ort'], e['quelle']))
    warn = [e for e in tag if e['warnungen']]
    if warn:
        zeilen += ['', '## Hinweise der KI', '']
        for e in warn:
            zeilen.append('- **%d %s**: %s' % (e['nr'], e['firma'],
                                               '; '.join(e['warnungen'])))
    zeilen += ['', 'Freigabe: "alle senden" oder "alle ausser 3, 7 senden".']
    io.open(os.path.join(ordner, 'liste.md'), 'w', encoding='utf-8').write(
        '\n'.join(zeilen) + '\n')


def zeige_liste(datum=None):
    ordner = tag_ordner(datum)
    tag = _laden(os.path.join(ordner, 'tag.json'), [])
    if not tag:
        print('Fuer %s gibt es noch keine Liste.' % os.path.basename(ordner))
        return 1
    print('\n%d Bewerbungen in %s\n' % (len(tag), ordner))
    for e in tag:
        print('  %2d %4s  %-14s %-6s %-2s  %-28s %s' % (
            e['nr'], ('%d%%' % e['passung']) if e.get('passung') is not None
            else '-', e['art'], e['weg'], e['sprache'].upper(),
            e['firma'][:28], e['titel'][:50]))
        print('     %-9s %s' % (e['status'], e['url']))
    return 0


# ─── SENDEN ──────────────────────────────────────────────────────────────────
def _nummern(args, tag):
    ohne = set()
    for a in args:
        if a.startswith('--ohne='):
            ohne = {int(x) for x in a.split('=', 1)[1].split(',') if x.strip()}
    nr = [a for a in args if not a.startswith('--')]
    if nr == ['alle'] or not nr:
        gewaehlt = {e['nr'] for e in tag}
    else:
        gewaehlt = {int(x) for x in nr}
    return sorted(gewaehlt - ohne)


def _als_gesendet(e):
    e['status'] = 'gesendet'
    urls = _laden(GESENDET_DATEI, [])
    urls.append(e['url'])
    _speichern(GESENDET_DATEI, urls)
    tracker_eintragen(e['firma'], e['stelle'])


def senden(args):
    ordner = tag_ordner()
    tag_datei = os.path.join(ordner, 'tag.json')
    tag = _laden(tag_datei, [])
    imap = _laden(IMAP_DATEI, {})
    smtp_cfg = _laden(SMTP_DATEI, {})
    absender, passwort = imap.get('email'), imap.get('password')
    server = smtp_cfg.get('server') or imap.get('server')
    port = int(smtp_cfg.get('port') or 587)

    portal = []
    gesendet = 0
    for nr in _nummern(args, tag):
        e = next((x for x in tag if x['nr'] == nr), None)
        if not e or e['status'] == 'gesendet':
            continue
        if e['weg'] != 'Mail':
            portal.append(e)
            continue
        if not (absender and passwort):
            print('Kein Mailkonto in .imap_settings.json - einmal im '
                  'Bewerbungs-Manager anmelden.')
            return 2
        msg = EmailMessage()
        msg['From'] = absender
        msg['To'] = e['empfaenger']
        msg['Subject'] = e['betreff'] or 'Bewerbung als %s' % e['stelle']
        msg.set_content(e['mailtext'] or 'Anbei meine Bewerbung.')
        with open(e['pdf'], 'rb') as f:
            msg.add_attachment(f.read(), maintype='application',
                               subtype='pdf',
                               filename=os.path.basename(e['pdf']))
        try:
            if port == 465:
                verbindung = smtplib.SMTP_SSL(server, port, timeout=30)
            else:
                verbindung = smtplib.SMTP(server, port, timeout=30)
                verbindung.starttls()
            with verbindung:
                verbindung.login(absender, passwort)
                verbindung.send_message(msg)
        except Exception as fehler:
            print('  %2d %s: FEHLER %s' % (nr, e['firma'], fehler))
            e['status'] = 'fehler'
            _speichern(tag_datei, tag)
            continue
        _als_gesendet(e)
        _speichern(tag_datei, tag)
        gesendet += 1
        print('  %2d %s -> %s  gesendet' % (nr, e['firma'], e['empfaenger']))
        time.sleep(MAIL_PAUSE)

    print('\n%d Mail-Bewerbung(en) gesendet.' % gesendet)
    if portal:
        print('\nPORTAL (in Chrome abschicken, danach "erledigt <Nr>"):')
        for e in portal:
            print('  %2d %s | %s\n     %s\n     PDF: %s' % (
                e['nr'], e['firma'], e['titel'], e['url'], e['ordner']))
    return 0


def markieren(args, status):
    ordner = tag_ordner()
    tag_datei = os.path.join(ordner, 'tag.json')
    tag = _laden(tag_datei, [])
    nummern = [int(a) for a in args if a.isdigit()]
    grund = ' '.join(a for a in args if not a.isdigit())
    for e in tag:
        if e['nr'] not in nummern:
            continue
        if status == 'gesendet':
            _als_gesendet(e)
        else:
            e['status'] = 'offen: %s' % (grund or 'manuell')
        print('  %2d %s -> %s' % (e['nr'], e['firma'], e['status']))
    _speichern(tag_datei, tag)
    return 0


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    befehl, args = sys.argv[1], sys.argv[2:]
    if befehl == 'vorbereiten':
        return vorbereiten()
    if befehl == 'liste':
        return zeige_liste(args[0] if args else None)
    if befehl == 'senden':
        return senden(args)
    if befehl == 'erledigt':
        return markieren(args, 'gesendet')
    if befehl == 'offen':
        return markieren(args, 'offen')
    print(__doc__)
    return 2


if __name__ == '__main__':
    sys.exit(main())
