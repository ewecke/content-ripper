# Vorschau: Rebuild Brief für Drittes Ohr

> **Beispielausgabe, erstellt am 15. Dezember 2026.** Diese Vorschau basiert auf den öffentlich sichtbaren Inhalten der [Startseite](https://www.drittesohr.de/) und der Seite [Impressum & Datenschutz](https://www.drittesohr.de/impressum). Sie ist keine vollständige Crawl-Ausgabe. Öffnungszeiten, Kontaktdaten und eingebettete Inhalte vor einer Umsetzung mit dem Betreiber abgleichen.
>
> Die App würde die erzeugten Dokumente als einzelne Dateien bereitstellen, nicht als ZIP-Archiv.

## 0. Hinweise für die Umsetzung

- Dieses Briefing beschreibt nur öffentlich sichtbare Inhalte. Backend, interne Abläufe und nicht öffentliche Bereiche wurden nicht untersucht.
- Die Website und diese Beispielausgabe sind auf Deutsch. Die lockere Ansprache mit „du“ prägt den Auftritt und sollte erhalten bleiben.
- Fehlende Angaben nicht ergänzen oder erraten. Mit `[ZU BESTÄTIGEN]` markierte Punkte vor der Umsetzung klären.
- Das Briefing ist eine Vorschau aus zwei öffentlich auffindbaren Seiten, kein vollständiger Crawl.

## 1. Zusammenfassung

- **Zweck:** Eine Berliner Kneipe vorstellen und Besucher über Atmosphäre, Getränke, Freizeitangebote, Öffnungszeiten, Reservierungen und Kontakt informieren.
- **Zielgruppe:** Menschen aus dem Friedrichshainer Nordkiez und Gäste, die eine Kneipe für Getränke, Spiele oder Veranstaltungen suchen.
- **Website-Typ:** Lokale Gastronomie- und Informationswebsite.
- **Sprache:** Deutsch.
- **Erkannte Plattform:** Squarespace wird in der Datenschutzerklärung als Website- und Hostingdienst genannt. Das genaue technische Setup der Seite ist damit nicht vollständig belegt.
- **Ist-Zustand:** Eine bildgeprägte Startseite führt von der Kneipenvorstellung über Freizeitangebote und Öffnungszeiten zu Reservierungs- und Kontaktinformationen. Eine kombinierte Impressums- und Datenschutzseite ist verlinkt.

## 2. Technische Empfehlung

| Bereich | Vorschlag | Begründung |
|---|---|---|
| Framework / CMS | Bestehendes Squarespace beibehalten oder ein leicht pflegbares CMS wählen `[ZU BESTÄTIGEN]` | Die Website ist eine kompakte lokale Präsenz mit überwiegend redaktionellen Inhalten. Ein Plattformwechsel ist aus den sichtbaren Inhalten allein nicht abzuleiten. |
| Inhalte | Strukturierte Einträge für Öffnungszeiten, Angebote und Kontaktdaten | Diese Angaben lassen sich so konsistent an mehreren Stellen anzeigen. |
| Gestaltung | Mobile-first, bildbetont, klare Kontraste und gut lesbare Öffnungszeiten | Die Seite lebt von der Atmosphäre und praktischen Besuchsinformationen. |
| Hosting | Bestehendes Hosting nur nach Betreiberentscheidung übernehmen | Squarespace wird in der Datenschutzerklärung genannt; Anforderungen an einen Wechsel sind unbekannt. |

## 3. Informationsarchitektur

### 3.1 Erkannte Seiten und Inhalte

```text
/
├── Startseite
│   ├── Kneipenvorstellung
│   ├── Freizeitangebote und Spiele
│   ├── Getränke / Bildergalerie
│   ├── Öffnungszeiten und wichtige Hinweise
│   └── Reservierung und Kontakt
└── /impressum
    └── Impressum und Datenschutzerklärung
```

Die Startseite ist über die angegebene Domain erreichbar. Suchergebnisse führen außerdem den Pfad `/home`; ob dies ein zusätzlicher Pfad, eine Weiterleitung oder die kanonische URL ist, muss technisch geprüft werden.

### 3.2 Navigation

- **Hauptnavigation:** Im ausgelesenen Seiteninhalt nicht eindeutig erkennbar `[ZU BESTÄTIGEN]`.
- **Fußbereich:** Kontakt, Rechtliches und Social Media.
- **Weitere Inhalte:** Instagram-News und Feedback-Bereich sind auf der Startseite benannt. Ob sie als externe Links, eingebettete Inhalte oder dynamische Module umgesetzt sind, ist zu prüfen.

## 4. Inhaltsmodell

| Inhaltstyp | Felder | Hinweise |
|---|---|---|
| Veranstaltungsort | Name, Beschreibung, Adresse, Altersbeschränkung, Zahlungsarten, Kontakt | Adresse im Reservierungsbereich weicht in der Postleitzahl vom Fußbereich und Impressum ab. |
| Öffnungszeiten | Wochentagsgruppe, Öffnungszeit, Schließzeit, Ausnahmen | Zeiten laut Website: Sonntag–Mittwoch 17:00–01:00 Uhr; Donnerstag–Samstag 18:00–02:00 Uhr. Geschlossen an Männertag, am ersten Weihnachtstag und an Neujahr. Aktualität bestätigen. |
| Freizeitangebot | Name, Beschreibung, Bild, Preis oder Hinweise | Sichtbar sind Billard, Dart sowie Brett- und Kartenspiele. Billard kostet laut Seite 5 Euro pro Stunde. |
| Kontakt / Reservierung | Festnetz, Mobilnummer, E-Mail, Adresse, Kontaktweg | Veröffentlicht sind 030 4 27 57 98 und +49 172 9 73 83 35. Reservierungen werden telefonisch oder persönlich angefragt; ein Webformular war auf den geprüften Seiten nicht sichtbar. |
| Rechtliche Seite | Impressum, verantwortliche Person, Adresse, Datenschutztext | Die Impressums- und Datenschutzinformationen stehen unter `/impressum`. Rechtstexte vor einer Migration durch den Betreiber prüfen lassen. |

## 5. Wiederverwendbare Komponenten

| Komponente | Einsatz | Inhalt / Verhalten |
|---|---|---|
| Kopfbereich / Hero | Startseite | Bild, Name und ein kurzer einladender Leitsatz. Der sichtbare Werbesatz lautet „Die wahrscheinlich beste Kneipe in der baumlosen Matternstraße!“ |
| Angebotskarte | Startseite | Bild plus Beschreibung für Billard, Dart und Spiele. |
| Getränke-Galerie | Startseite | Bildreihe zum Getränkeangebot; konkrete Getränkenamen waren im ausgelesenen Inhalt nicht erkennbar. |
| Öffnungszeiten- und Hinweisblock | Startseite | Öffnungszeiten, Feiertagsausnahmen, Raucherkneipe, Zutritt ab 18 Jahren und Barzahlung. |
| Reservierungsblock | Startseite | Kurzinfo für Feiern und Partys sowie Telefonnummern. |
| Kontakt- / Fußbereich | Alle Seiten | Adresse, Kontakt, Rechtliches und Social-Media-Verweise. |

## 6. Formulare und Besucherabläufe

### Reservierung

- **Kontaktpunkt:** Reservierungsabschnitt auf der Startseite.
- **Ablauf:** Telefonisch anrufen oder persönlich vorbeikommen, um eine Feier oder Party zu besprechen.
- **Telefon:** 030 4 27 57 98; mobil +49 172 9 73 83 35.
- **Adresse:** Matternstraße 14, 10249 Berlin laut Fußbereich und Impressum; abweichende Postleitzahl im Reservierungsblock vor der Übernahme klären.
- **Onlineformular:** Auf den geprüften Seiten nicht gefunden.
- **Vor Umsetzung klären:** Ob Reservierungen künftig online möglich sein sollen und welche Angaben dafür erforderlich wären `[ZU BESTÄTIGEN]`.

### Typischer Besuchsablauf

1. Öffnungszeiten und wichtige Hinweise ansehen.
2. Angebot und Lage prüfen.
3. Bei einer geplanten Feier telefonisch oder vor Ort anfragen.

## 7. Spezifikation nach Seite

### Startseite

- **Geprüfte URL:** [https://www.drittesohr.de/](https://www.drittesohr.de/) (der Suchindex zeigt zusätzlich `/home`; kanonische URL prüfen).
- **Empfohlene Ziel-URL:** `/`.
- **Seitentyp:** Lokale Start- und Informationsseite.
- **Ziel:** Atmosphäre und Angebote vermitteln und Besuche beziehungsweise Reservierungsanfragen erleichtern.
- **Abschnitte in sichtbarer Reihenfolge:**
  1. Begrüßung und Kneipenvorstellung im Friedrichshainer Nordkiez.
  2. Instagram-News und Feedback-Bereich.
  3. Freizeitangebote: Billard, Dart und Gesellschaftsspiele.
  4. Getränke-Bildergalerie.
  5. Öffnungszeiten und wichtige Besuchshinweise.
  6. Reservierung, Telefonnummern und Adresse.
  7. Kontakt-, Rechts- und Social-Media-Bereich im Fußbereich.
- **Zu erhaltende Informationen:** Öffnungszeiten, Schließungen an Männertag, am ersten Weihnachtstag und an Neujahr, Zutritt ab 18 Jahren, Raucherhinweis, Barzahlung, Angebote, Telefonnummern und Reservierungshinweise.
- **SEO-Titel / Meta-Beschreibung:** Im ausgelesenen Seiteninhalt nicht verfügbar; im HTML prüfen `[ZU BESTÄTIGEN]`.
- **Auffälligkeiten:** Im Reservierungsabschnitt steht „101249 Berlin“; Fußbereich und Impressum nennen „10249 Berlin“. Fußbereich und Impressum sprechen für 10249; die abweichende Anzeige sollte vor der Migration mit dem Betreiber abgeglichen werden.
- **Quelle:** [Startseite](https://www.drittesohr.de/).

### Impressum & Datenschutz

- **Aktuelle URL:** [https://www.drittesohr.de/impressum](https://www.drittesohr.de/impressum).
- **Empfohlene Ziel-URL:** `/impressum`.
- **Seitentyp:** Rechtliche Informationsseite.
- **Ziel:** Betreiberinformationen und Datenschutzhinweise bereitstellen.
- **Sichtbare Inhalte:** Verantwortliche Person und Anschrift; umfangreiche Datenschutzhinweise mit Angaben zu Hosting, Cookies, Kontaktverwaltung und Webanalyse.
- **Zu erhaltende Informationen:** Rechtliche Angaben nur nach Prüfung durch den Betreiber übernehmen und aktuell halten.
- **SEO-Titel / Meta-Beschreibung:** Im ausgelesenen Seiteninhalt nicht verfügbar; im HTML prüfen `[ZU BESTÄTIGEN]`.
- **Quelle:** [Impressum & Datenschutz](https://www.drittesohr.de/impressum).

## 8. Migration und Weiterleitungen

| Bisheriger Pfad | Zielpfad | Aktion | Hinweis |
|---|---|---|---|
| `/` | `/` | Beibehalten | Hauptseite laut Nutzer-URL. |
| `/home` | `/` oder beibehalten | Vor Entscheidung kanonische URL und vorhandene Weiterleitung prüfen `[ZU BESTÄTIGEN]` | Suchindex führt diesen Pfad ebenfalls. |
| `/impressum` | `/impressum` | Beibehalten | Enthält Impressum und Datenschutzerklärung. |

- **Zu migrieren:** Kneipenvorstellung, Angebote, Öffnungszeiten, Besuchshinweise, Reservierungskontakt, Adresse, rechtliche Inhalte und benötigte Bilder.
- **Vor Migration zu prüfen:** Rechte und Alternativtexte der Bilder; Ziele und Verhalten der Social-Media- und Instagram-Module.

## 9. Umsetzungsvorschlag

| Schritt | Ergebnis | Abhängigkeiten |
|---|---|---|
| 1 | Seitenstruktur und mobile Grundgestaltung | Zielplattform festlegen |
| 2 | Startseite mit Angeboten, Galerie und Besuchsinformationen | Inhalte und Medien bestätigen |
| 3 | Kontakt- und Reservierungsinformationen sowie Rechtliches übertragen | Anschrift, Telefonnummern und Rechtstexte verifizieren |
| 4 | Barrierefreiheit, Metadaten, Links und mobile Darstellung prüfen | Alle Seiten umgesetzt |

## 10. Abnahmekriterien

- [ ] Die Startseite enthält alle bestätigten Angebote und Besuchsinformationen.
- [ ] Öffnungszeiten und Feiertagsschließungen sind vom Betreiber bestätigt.
- [ ] Adresse, Telefonnummern und Reservierungsweg stimmen an allen Stellen überein.
- [ ] Bilder haben passende Alternativtexte; dekorative Bilder werden entsprechend ausgezeichnet.
- [ ] Überschriften folgen einer sinnvollen Hierarchie.
- [ ] Kontakt- und Rechtliches-Verweise funktionieren.
- [ ] Die Seite ist auf Mobilgeräten und großen Bildschirmen gut nutzbar.
- [ ] Datenschutzhinweise und Impressum wurden vor Veröffentlichung fachlich geprüft.

## 11. Empfohlene Verbesserungen

| Priorität | Feststellung | Betroffene Seite | Empfehlung | Aufwand |
|---|---|---|---|---|
| Hoch | Abweichende Postleitzahl im Reservierungsbereich (`101249`) gegenüber Fußbereich und Impressum (`10249`) | Startseite | Mit dem Betreiber bestätigen und anschließend vereinheitlichen. | gering |
| Mittel | Bildbeschreibungen und Alternativtexte sind aus dem Textauszug nur teilweise erkennbar. | Startseite | Alt-Texte und dekorative Bilder im Quell-HTML prüfen. | gering |
| Mittel | Öffnungszeiten und Feiertagshinweise sind wichtige, potenziell veränderliche Angaben. | Startseite | Pflegeverantwortung festlegen und Angaben vor Veröffentlichung bestätigen. | gering |
| Niedrig | Instagram-News und Feedback sind im Textauszug vorhanden, ihre Funktion ist aber nicht ersichtlich. | Startseite | Einbettungen, externe Ziele und Verhalten bei blockierten Drittinhalten dokumentieren. | mittel |

## 12. Offene Fragen

- Ist `https://www.drittesohr.de/` die kanonische Startseiten-URL oder soll `/home` verwendet werden?
- Welche Postleitzahl ist für den Reservierungsbereich korrekt? Das Impressum und der Fußbereich nennen 10249 Berlin.
- Sind die angegebenen Öffnungszeiten, Feiertagsschließungen, Preise und Telefonnummern aktuell?
- Welche Bilder dürfen übernommen werden, und gibt es gewünschte Alternativtexte?
- Wie sollen Instagram-News, Feedback und Social-Media-Verweise auf der neuen Seite eingebunden werden?
- Soll der Reservierungsablauf weiterhin ausschließlich telefonisch beziehungsweise persönlich erfolgen?
- Sollen Impressum und Datenschutzerklärung als gemeinsame Seite bleiben oder getrennt werden?

## Quellen und Umfang dieser Vorschau

- [Startseite von Drittes Ohr](https://www.drittesohr.de/)
- [Impressum & Datenschutz](https://www.drittesohr.de/impressum)

Geprüft wurden die öffentlich abrufbaren Textinhalte dieser beiden Seiten. Nicht geprüft wurden vollständige interne Links, Quelltext-Metadaten, Bildrechte, eingebettete Social-Media-Inhalte, Backend oder nicht öffentliche Bereiche.
