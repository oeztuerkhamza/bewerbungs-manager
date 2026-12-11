"""Durchlauf durch die Web-App mit Wegwerf-Daten; KI und Mail sind ersetzt.

    py -m unittest discover -s web
"""

import io
import os
import re
import sys
import tempfile
import time
import unittest
from unittest import mock

TMP = tempfile.mkdtemp()
os.environ['BEWERBUNG_DATA'] = TMP
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import app as web  # noqa: E402
from werkzeug.security import generate_password_hash  # noqa: E402

PASSWORT = 'nur-fuer-den-test-123'


def schreibe(name, text):
    with io.open(os.path.join(TMP, name), 'w', encoding='utf-8') as f:
        f.write(text)


class Durchlauf(unittest.TestCase):
    def setUp(self):
        schreibe('.web_passwort', generate_password_hash(PASSWORT))
        schreibe('Bewerbungen.csv',
                 'Firma / Unternehmen,Position / Stelle,Status / Ergebnis,Datum\n'
                 'Alt GmbH,Entwickler,Beworben,01.12.2026\n')
        web.FEHLVERSUCHE.clear()
        self.c = web.app.test_client()

    def post(self, url, **daten):
        with self.c.session_transaction() as s:
            s.setdefault('csrf', 'test-token')
            daten['csrf'] = s['csrf']
        return self.c.post(url, data=daten)

    def anmelden(self):
        self.assertEqual(self.post('/login', passwort=PASSWORT).status_code, 302)

    def warte(self):
        for _ in range(600):
            if not web.AUFGABE['laeuft']:
                break
            time.sleep(0.1)
        self.assertEqual(web.AUFGABE['fehler'], '')

    def test_ohne_anmeldung_gesperrt(self):
        for url in ('/', '/uebersicht', '/neu', '/bewerbungen', '/liste/online'):
            antwort = self.c.get(url)
            self.assertEqual(antwort.status_code, 302, url)
            self.assertIn('/login', antwort.location)

    def test_falsches_passwort_wird_gesperrt(self):
        for _ in range(web.MAX_FEHLVERSUCHE):
            self.assertEqual(self.post('/login', passwort='x').status_code, 200)
        self.assertEqual(
            self.post('/login', passwort=PASSWORT).status_code, 429)

    def test_post_ohne_csrf_abgelehnt(self):
        self.anmelden()
        self.assertEqual(self.c.post('/uebersicht/aendern').status_code, 400)

    def test_praefix_hinter_nginx(self):
        antwort = self.c.get('/', headers={'X-Forwarded-Prefix': '/bewerbung'})
        self.assertEqual(antwort.location, '/bewerbung/login')

    def test_suche_maskiert_fremden_text(self):
        self.anmelden()
        roh = [{'stellenangebotsTitel': '</script><img src=x onerror=alert(1)>',
                'referenznummer': '1', 'firma': 'Boese GmbH'}]
        with mock.patch.object(web.jobsuche, 'sammle', return_value=roh), \
             mock.patch.object(web.jobsuche, 'bewerte'), \
             mock.patch.object(web.jobsuche, 'ist_aktuell', return_value=True):
            self.post('/suchen', art='online', tage='3')
            self.warte()
        seite = self.c.get('/liste/online').get_data(as_text=True)
        self.assertNotIn('<img src=x', seite)
        self.assertIn('&lt;img src=x', seite)
        self.assertIn('vorbereiten', seite)
        self.assertEqual(self.c.get('/').status_code, 200)

    def test_bewerbung_pdf_senden_und_tabelle(self):
        self.anmelden()
        schreibe('.claude_api_key', 'test')
        schreibe('.imap_settings.json',
                 '{"email":"ich@example.test","password":"test",'
                 '"server":"mail.example.test","port":993}')
        cfg = {'firma': 'Neu GmbH', 'stelle': 'IT-Support',
               'bewerbung_email': 'jobs@neu.example.test',
               'email_betreff': 'Bewerbung als IT-Support',
               'email_text': 'Guten Tag', 'betreff': 'Bewerbung',
               'absatz_1': 'Text eins', 'highlights': ['A', 'B'],
               'warnungen': []}
        with mock.patch.object(web.ki, 'call_claude', return_value=dict(cfg)):
            self.post('/neu', text='Wir suchen IT-Support in Freiburg.')
            self.warte()
        ziel = web.AUFGABE['ziel']
        self.assertEqual(self.c.get(ziel).status_code, 200)
        pdf = self.c.get(ziel + '/pdf')
        self.assertTrue(pdf.data.startswith(b'%PDF'))
        pdf.close()
        from PyPDF2 import PdfReader
        kennung = ziel.rsplit('/', 1)[1]
        pfad = web.mappe_laden(kennung)['pdf']
        self.assertTrue(pfad.startswith(TMP))
        self.assertEqual(len(PdfReader(pfad).pages), 3)

        felder = {f: '' for f, _, _ in web.FELDER}
        felder.update({k: v for k, v in cfg.items() if k in felder})
        felder['highlights'] = 'A\r\nB'
        self.assertEqual(self.post(ziel, **felder).status_code, 302)
        self.assertEqual(web.mappe_laden(kennung)['cfg']['highlights'],
                         ['A', 'B'])

        self.assertIn('jobs@neu.example.test',
                      self.c.get(ziel + '/senden').get_data(as_text=True))
        with mock.patch.object(web.smtplib, 'SMTP') as smtp, \
             mock.patch.object(web.imaplib, 'IMAP4_SSL'):
            self.post(ziel + '/senden')
            self.post(ziel + '/senden')     # zweiter Klick sendet nicht
            self.assertEqual(smtp.call_count, 1)
        seite = self.c.get('/uebersicht').get_data(as_text=True)
        self.assertIn('Neu GmbH', seite)
        self.assertIn('Alt GmbH', seite)

    def test_status_aendern_und_loeschen(self):
        self.anmelden()
        self.post('/uebersicht/aendern', nr='1', firma='Alt GmbH',
                  status='Olumsuz (Red)')
        self.assertEqual(web.Kern()._read_applications_rows()[1][2],
                         'Olumsuz (Red)')
        # Falsche Firma zur Zeilennummer: nichts löschen.
        self.post('/uebersicht/aendern', nr='1', firma='Andere',
                  aktion='loeschen')
        self.assertEqual(len(web.Kern()._read_applications_rows()), 2)
        self.post('/uebersicht/aendern', nr='1', firma='Alt GmbH',
                  aktion='loeschen')
        self.assertEqual(len(web.Kern()._read_applications_rows()), 1)


if __name__ == '__main__':
    unittest.main()
