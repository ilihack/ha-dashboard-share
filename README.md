# <img src="custom_components/dashboard_share/brand/icon.png" width="48" height="48" alt=""> Dashboard Share

<!-- HACS-ignore-start -->
[![Im Marketplace öffnen / Open in Marketplace](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=Nomis91&repository=ha-dashboard-share&category=integration)
<!-- HACS-ignore-end -->

[Deutsch](#deutsch) · [English](#english) · [Tests](https://github.com/Nomis91/ha-dashboard-share/actions)

## Deutsch

**Version 0.5.5** · [Sicherheit und offene Meldungen](SECURITY.md#deutsch) · [Neue Sprachen und Funktionen](CONTRIBUTING.md#deutsch)

Gib Gästen Zugriff auf einzelne Dashboards, ohne ein Home-Assistant-Konto für sie anzulegen. Zum Beispiel kann eine Ferienwohnung am Anreisetag ab 15 Uhr ein eigenes Dashboard mit Raumtemperatur und Lichtsteuerung anbieten.

**Schon eingerichtet?** Öffne als Administrator **Seitenleiste → Dashboard Share → Neue Freigabe**. Auf dem Dashboard selbst erscheint kein zusätzliches Symbol. Fehlt der Eintrag, öffne auf deiner Home-Assistant-Adresse den Pfad `/dashboard-share`. Prüfe deine Adminrechte und die ausgeblendeten Einträge der Seitenleiste.

### Installation

1. Öffne [Dashboard Share im Marketplace](https://my.home-assistant.io/redirect/marketplace_repository/?owner=Nomis91&repository=ha-dashboard-share&category=integration), bestätige bei Bedarf das Hinzufügen des Repositorys und installiere die Integration. Falls die Suche nichts findet, füge `https://github.com/Nomis91/ha-dashboard-share` als benutzerdefiniertes Repository der Kategorie **Integration** hinzu. Alternativ kopiere den Ordner `custom_components/dashboard_share` mit allen Unterordnern nach `/config/custom_components/dashboard_share`.
2. Starte Home Assistant neu. Öffne **Einstellungen → Geräte & Dienste → Integration hinzufügen → Dashboard Share** und schließe die Einrichtung ab. Bei einem Update genügt nach dem Neustart ein Neuladen der Seite.
3. Öffne **Dashboard Share** in der Seitenleiste. In Version 0.3.0 heißt die Schaltfläche noch **+ Gastkonto**.

### Erste Freigabe anlegen

1. **Gastkonto** · Wähle **Neue Freigabe**. Vergib einen Benutzernamen und ein eigenes Kennwort mit mindestens 12 Zeichen. Lass **Konto aktiviert** eingeschaltet, wenn der Zugang im gewählten Zeitraum funktionieren soll. Mit **Nur über einen persönlichen Link anmelden** gelingt die Anmeldung nur über den Link dieses Kontos.
2. **Zugriffszeiten** · Wähle die erlaubten Tage. Leere Datums- und Zeitfelder erlauben ganztägigen Zugriff an diesen Tagen. Die Sitzungsdauer begrenzt die Zeit bis zur nächsten Anmeldung.
3. **Dashboards und Rechte** · Klicke den Dashboard-Namen an. Wähle das gesamte Dashboard oder einzelne Tabs und bestätige die angezeigte Freigabe. Wähle unter **Live-Daten** die benötigten Entitäten aus. Für reinen Lesezugriff lass Steuerung und Bearbeitung ausgeschaltet.
4. **Speichern und testen** · Klicke **Speichern** und beim Konto auf **Persönlicher Link → Link kopieren**. Öffne den Link in einem privaten Browserfenster und teste die Rechte. Übermittle das Kennwort separat.

### Nur einzelne Tabs teilen

Unter **Dashboard Share → Bearbeiten → Dashboards und Rechte** kannst du zum Beispiel den Tab „Wohnzimmer“ freigeben und „Büro“ privat lassen.

1. Markiere „Wohnzimmer“. Bei einer bestehenden Gesamtfreigabe entferne zuerst den Haken bei **Gesamtes Dashboard einschließlich versteckter und zukünftiger Tabs freigeben**. Prüfe vor dem Speichern die angezeigte Tab-Liste. Wähle benötigte Unteransichten ebenfalls aus.
2. Bestätige die Freigabe der Tab-Konfiguration. Prüfe die gefilterte Entitätsliste und speichere. Teste auch Links zwischen Karten und Ansichten.
3. Neue Freigaben starten ohne ausgewählte Tabs. Neue Tabs bleiben bei Einzelwahl ausgeschlossen. Bestehende Freigaben ohne Tab-Auswahl umfassen weiterhin das ganze Dashboard.

Ausgewählte Tabs sieht der Gast auch dann, wenn Home Assistant sie sonst ausblendet oder nur bestimmten Benutzern zeigt. Gibst du das gesamte Dashboard frei, bleiben solche Tabs beim Gast ausgeblendet und ohne Live-Daten.

Die Auswahl folgt dem URL-Pfad des Tabs, ersatzweise seinem Titel. Verwende eindeutige, dauerhafte Pfade und nutze freigegebene Pfade oder Titel nie für private Inhalte. Die Reihenfolge darf sich ändern. Fehlt eine Kennung oder wird sie mehrdeutig, sperrt der Server den Zugriff auf dieses Dashboard bis zur Korrektur. Bei ausgegrauten Tabs vergib in Lovelace einen eindeutigen URL-Pfad. Automatisch per Strategie erzeugte Dashboards unterstützen keine Tab-Auswahl.

**FP2 und mehrfach verwendete Sensoren ab 0.4.3**

Alle Karten in den freigegebenen Tabs eines Dashboards teilen dieselben zugelassenen Live-Daten. Für vollständig getrennte Datenbereiche verwende getrennte Dashboards. Der Server ersetzt Karten mit dem Typ `custom:fp2-…` auch bei bestehenden Freigaben standardmäßig durch ein Schloss. Unter **Bearbeiten → Dashboards und Rechte** kannst du FP2 pro Dashboard ausdrücklich aktivieren. Dann werden auch Grundriss, Geräte- und Raumkonfiguration übertragen. Wähle die erlaubten Grundrisswerte unter **Live-Daten** aus. Andere Custom Cards und statische Bilder können eigene Inhalte anzeigen.

**Vor einer Freigabe prüfen**

Bei Tab-Auswahl sendet der Server nur die gewählten Ansichten und gemeinsame Einstellungen. Diese können weiterhin Links, Namen und Entitäts-IDs enthalten. Bei Freigabe des gesamten Dashboards erhalten Gäste die **vollständige Dashboard-Konfiguration** einschließlich ausgeblendeter Ansichten, Entitäts-IDs, Kartentexte, Links, Ressourcen und späterer Änderungen. Die Auswahl der Entitäten begrenzt die Live-Daten und Bedienrechte. Hinterlege keine Geheimnisse in den freigegebenen Dashboards. Verwende nur vertrauenswürdige Ressourcen. Eine Karte kann eigenen JavaScript-Code ausführen und eigene Dialoge öffnen.

### Gastzugang verwalten

Für eine reine Messwertanzeige deaktiviere die Optionen für Details, Steuerung und Verlauf. Sind Details und Steuerung ausgeschaltet, reagieren Karten und Badges nicht auf Eingaben. Die Dashboard-Tabs und das Gastmenü bleiben bedienbar.

Unter **Links zur Gastanmeldung** siehst du die aktuelle Adresse, lokale Adressen, die externe HTTPS-Adresse, aktive Home-Assistant-Cloud-Adressen und erkannte Domains der laufenden Apps Cloudflared und NGINX Home Assistant SSL proxy. Die Liste aktualisiert sich beim Öffnen, bei Rückkehr zum Browser-Tab und jede Minute. Jede Adresse erscheint einmal. Bei Cloudflared werden zusätzliche Hosts nur mit eindeutigem Ziel Home Assistant übernommen. Domains, die nur beim Anbieter hinterlegt sind, etwa bei einem per Token verwalteten Tunnel, kannst du über **Eigene Remote-URL hinzufügen** ergänzen. Trage nur die HTTPS-Basisadresse deiner Instanz ein, zum Beispiel `https://ha.example.org`. Dashboard Share ergänzt `/api/dashboard_share/guest`. Kopiere den passenden Link und teste ihn über Mobilfunk. Eine Anmeldung bei Cloudflare Access kann zusätzlich erforderlich sein.

Die Linkliste ist nur für Administratoren sichtbar. Hinzufügen und Entfernen ändern weder den Fernzugriff noch die Berechtigungen.

Über **☰** unten rechts wechseln Gäste das Dashboard oder melden sich ab. Unter **Dashboard Share → Bearbeiten** kannst du weitere Dashboards zum Konto hinzufügen. **Sperren** beendet aktive Sitzungen sofort. Zum Entsperren wähle **Bearbeiten → Konto aktiviert → Speichern**. Ist ein persönlicher Link in falsche Hände geraten, wähle **Neuen Link erzeugen**. Der alte funktioniert dann nicht mehr. Bestehende Konten behalten ihre bisherige Anmeldung, bis du unter **Bearbeiten** auf den persönlichen Link umstellst.

Bei jedem Konto siehst du die offenen Sitzungen, die letzte Anmeldung und falsche Kennwörter der letzten 24 Stunden. Ein Neustart von Home Assistant setzt diese Angaben zurück. **Überall abmelden** beendet alle Sitzungen und vergisst gemerkte Geräte. Nach zehn falschen Kennwörtern benachrichtigt dich Home Assistant. Jede Anmeldung mit Kennwort löst das Ereignis `dashboard_share_sign_in` mit dem Benutzernamen in `username` aus, jede Bedienung `dashboard_share_action` mit zusätzlich `action` und `entity_id`. Beides steht im Logbuch und eignet sich für Automationen, etwa für eine Nachricht an dich.

Passt eine Freigabe nicht mehr zu ihrem Dashboard, etwa weil ein Tab fehlt oder eine freigegebene Taste geändert wurde, erscheint ein Hinweis unter **Einstellungen → System → Reparaturen**. Für Fehlerberichte kannst du bei der Integration die Diagnosedaten herunterladen. Sie enthalten weder Namen noch Adressen oder Schlüssel.

**Update von 0.1.0**

Die alte Gastansicht entfällt. Alte Freigaben bleiben gesperrt, bis du das Konto unter **Dashboard Share → Bearbeiten** öffnest, die vollständige Freigabe pro Dashboard bestätigst und speicherst. Gastnamen und Reihenfolgen aus der früheren separaten Darstellung werden nicht übernommen.

**Zurück zu einer älteren Version**

Version 0.5.5 und ältere kennen weder persönliche Links noch die Auswahl einzelner Geräte. Dort genügen wieder Name und Kennwort, und **Steuerung** umfasst alle freigegebenen Lichter, Schalter, Ventilatoren und Helfer. Sperre betroffene Konten, bevor du zurückgehst.

Bei unbekannter Sprache oder fehlenden Texten verwendet Dashboard Share Englisch. Regionale Varianten wie `de-AT` verwenden die Basissprache, sofern es keinen eigenen Katalog gibt. Ohne Linkvorgabe verwendet die Gastanmeldung die Browsersprache. Mit `?lang=de` oder `?lang=en` kannst du die Sprache vorbelegen. Zustände, Symbole und Nachkommastellen zeigt die Gastansicht wie Home Assistant.

Dashboard Share stellt ausgewählte Lovelace-Dashboards über eigene Gastkonten bereit. Seit Version 0.2.0 lädt der Gastbrowser die Lovelace-Oberfläche aus deiner Home-Assistant-Installation, die gespeicherte Originalkonfiguration, die Themes und die registrierten lokalen Dashboard-Ressourcen. Lovelace selbst platziert Ansichten, Abschnitte, Stapel, Badges und Karten. Dadurch gelten auch die üblichen Unterschiede zwischen Mobilgerät und Desktop.

### Rechte und Kompatibilität

| Einstellung | Wirkung |
| --- | --- |
| Entitäten | Aktueller Zustand und für Karten ausgewählte Attribute. Neue Entitäten müssen ausdrücklich freigegeben werden. Ohne Freigabe kann eine Karte „Entität nicht verfügbar“ anzeigen. |
| Zusätzliche Attribute | Unter jeder ausgewählten Entität kannst du einzelne zusätzliche Text- und Zahlenwerte für Widgets zulassen. Auch bei gesperrtem Detaildialog sind diese Werte sichtbar. Prüfe ihren Inhalt vorab. |
| Details | Erlaubt den regulären HA-Detaildialog. Bei ausgeschalteten Details sperrt die Integration die Standarddialoge und hält zusätzliche Detailfelder zurück. Bereits für die Darstellung gelieferte Werte bleiben einsehbar. |
| Verlauf | Bei aktivem Recorder bis zu 24 Stunden Zustandsverlauf je ausgewählter Entität, auch für Zeiten vor der Anmeldung. Maximal 4.000 Einträge pro Entität. |
| Monats- und Jahreswerte | Langzeitstatistik je ausgewählter Entität für die Karten `statistic` und `statistics-graph`, auch für Zeiten vor der Anmeldung. Maximal 4.000 Einträge pro Entität. |
| Kameras | Standbild und Live-Ansicht ausgewählter Kameras. Die Live-Ansicht benötigt eine Kamera, die Home Assistant über WebRTC ausliefert. Andere Kameras zeigen Standbilder (`camera_view: auto`). Sprechen über eine Kamera erfordert zusätzlich die Steuerung. |
| Kalender | Termine ausgewählter Kalender für die Kalenderkarte, höchstens 62 Tage je Abfrage. Beschreibung und Ort erscheinen nur, wenn auch **Details** erlaubt sind. |
| Textvorlagen | Home Assistant rechnet die Vorlagen (`{{ … }}` und `{% … %}`) der freigegebenen Karten aus. Das Ergebnis kann auch Werte nicht ausgewählter Entitäten zeigen. Eigene Ausdrücke kann der Gast nicht senden. Ohne dieses Recht funktionieren nur einfache Abfragen freigegebener Entitäten. |
| Tasten | Einzelne Aktionen aus Karten, etwa eine Taste zum Öffnen der Haustür (`perform-action`). Home Assistant führt sie genau so aus, wie sie im Dashboard stehen. Andere Werte oder Ziele kann der Gast nicht senden. Eine geänderte Aktion bleibt gesperrt, bis du sie neu freigibst. Unabhängig von der Steuerung. |
| Steuerung | Bedienen einzeln ausgewählter Geräte: Licht, Schalter, Ventilatoren und Helfer, auf Wunsch auch Heizung, Rollläden, Schlösser, Taster, Szenen, Skripte, Wiedergabe und weitere. Jede Aktion zielt auf eine freigegebene Entität, und jeder Wert muss in den Grenzen des Geräts liegen. Freigaben aus früheren Versionen behalten ihren Umfang, bis du sie neu speicherst. |
| Original bearbeiten | Bei Storage-Dashboards dürfen Gäste ausgewählte ✎-Karten umbenennen und direkt benachbarte freigegebene Karten in derselben Liste tauschen. Das betrifft alle Benutzer. Unterstützt werden eindeutige Karten der Typen `tile`, `entity`, `button`, `gauge`, `sensor` und `light`. |

Sichere vor Schreibfreigaben die Originalkonfiguration. Zum Zurücksetzen die Karten zurücktauschen und den bisherigen Namen im Karteneditor wiederherstellen. Sperren oder Löschen eines Kontos macht Änderungen am Original nicht rückgängig.

**Grenzen der Kartenunterstützung**

Das Original-Layout bedeutet keine uneingeschränkte HA-Sitzung. Dashboard Share liefert nur freigegebene Zustände, ausgewählte Attribute und begrenzte Schnittstellen. Native Karten sowie lokale Custom Cards, die damit auskommen, können im Original laufen. Unterstützt sind unter anderem einfache Markdown-Texte mit `{{ states('sensor.room') }}` / `{{ state_attr('sensor.room', 'heat_index') }}`, Wettervorhersagen, einfache Verlaufsabfragen und Sichtbarkeitsregeln, die sich aus freigegebenen Werten entscheiden lassen. Beliebige Dienste, Kamera-Streams über HLS oder MJPEG, das Energie-Dashboard, externe Skripte und integrationsspezifische APIs können fehlen. Bei dynamisch erzeugten Karten können Entitätsverweise unerkannt bleiben. Teste jedes Dashboard mit einem Gastkonto. Es gibt keine Ersatzdarstellung.

### Zeitregeln und Betrieb

Die Zeitzone von Home Assistant gilt. Leere Datumsfelder lassen die jeweilige Grenze offen. Zwei leere Zeitfelder bedeuten ganztägig. Der Anfang ist eingeschlossen, das Ende ausgeschlossen. Freitag 22:00 bis 06:00 läuft bis Samstagmorgen, sofern Freitag nicht zugleich das letzte erlaubte Datum ist. In diesem Fall endet der Zugriff um Mitternacht.

Der Server prüft jede Anfrage. Im aktiven Browser kommen neue Werte etwa alle vier Sekunden an, nach einer eigenen Aktion sofort. Braucht ein Gerät für eine Aktion länger als zehn Sekunden, geht es ohne Rückmeldung weiter. Eine verdeckte Seite fragt nur noch jede Minute. Eine Sitzung dauert maximal 1–1.440 Minuten gemäß Einstellung. Sperren, Ändern oder Löschen des Kontos beendet Sitzungen. Schon übertragene Daten können auf dem Endgerät verbleiben. Das Entfernen der Integration löscht die Konten. Bei einem Netzaussetzer bleibt die Ansicht stehen und verbindet sich von selbst wieder. Nach dem Neuladen der Gastseite oder einem Neustart von Home Assistant ist eine neue Anmeldung nötig, außer auf gemerkten Geräten.

Mit **Angemeldet bleiben erlauben** kann ein Gast sein Gerät merken lassen, bis zu zehn je Konto. Der Schlüssel dafür liegt in einem Cookie, das Skripte nicht lesen können. Home Assistant speichert nur seinen Hash. Gemerkte Geräte verlieren den Zugang mit einem neuen Kennwort oder Link, durch **Sperren** oder **Überall abmelden**, wenn der Gast sich abmeldet und nach 90 Tagen ohne Nutzung. Zugriffszeiten gelten auch für sie. Ein Tablet an der Wand meldet sich von selbst wieder an, sobald die nächste beginnt.

Verwende HTTPS oder einen vertrauenswürdigen VPN-Zugang, ein separates Browserprofil ohne angemeldeten HA-Benutzer und individuelle Gastkennwörter. Bereits vorhandene Home-Assistant-Konten behalten ihre eigenen Zugriffsrechte. Die Integration speichert Kennwörter als scrypt-Hash mit individuellem Salt und hält Sitzungstokens im Arbeitsspeicher. Über einen persönlichen Link sind zehn Anmeldeversuche pro Minute möglich. Konten ohne ihn teilen sich sechs Versuche je Adresse (IPv6: je /64-Netz) und 40 insgesamt pro Minute, einschließlich erfolgreicher Anmeldungen.

Je Konto bleiben höchstens 20 Sitzungen offen. Danach endet die älteste. Schaltbefehle und Änderungen sind nach 20 schnellen Aktionen auf eine alle zwei Sekunden begrenzt, Abfragen nach 300 auf zehn pro Sekunde. Zugleich laufen höchstens 24 Live-Ansichten, und nach 40 schnellen Starts beginnt eine neue alle fünf Sekunden.

## English

**Version 0.5.5** · [Security and open advisories](SECURITY.md#english) · [Adding languages and features](CONTRIBUTING.md#english)

Give guests access to selected dashboards without creating Home Assistant accounts for them. For example, a holiday rental can offer guests a dashboard with room temperature and lighting controls starting at 3 pm on arrival day.

**Already set up?** As an administrator, open **Sidebar → Dashboard Share → New share**. There is no extra icon on the dashboard itself. If the entry is missing, open `/dashboard-share` on your Home Assistant host. Check your admin privileges and hidden sidebar items.

### Installation

1. Open [Dashboard Share in Marketplace](https://my.home-assistant.io/redirect/marketplace_repository/?owner=Nomis91&repository=ha-dashboard-share&category=integration), confirm adding the repository if prompted and install the integration. If the search returns no results, add `https://github.com/Nomis91/ha-dashboard-share` as a custom repository in the **Integration** category. Alternatively, copy the entire `custom_components/dashboard_share` folder to `/config/custom_components/dashboard_share`.
2. Restart Home Assistant. Open **Settings → Devices & services → Add integration → Dashboard Share** and complete setup. For an update, refresh the page after restarting.
3. Open **Dashboard Share** in the sidebar. In version 0.3.0 the button is still called **+ Guest account**.

### Create your first share

1. **Guest account** · Select **New share**. Choose a username and a unique password of at least 12 characters. Leave **Account enabled** checked for access during the selected period. With **Sign in through a personal link only**, guests need the link of this account to sign in.
2. **Access times** · Select the allowed days. Leave dates and times blank for all-day access on those days. Session length determines when guests must sign in again.
3. **Dashboards and permissions** · Click the dashboard name. Choose the whole dashboard or individual tabs and confirm the displayed scope. Under **Live data**, select the required entities. For read-only access, leave controls and editing disabled.
4. **Save and test** · Select **Save**, then **Personal link → Copy link** with the account. Open the link in a private browser window to verify access. Send the password separately.

### Share individual tabs

Under **Dashboard Share → Edit → Dashboards and permissions**, you can share a Living room tab while keeping an Office tab private.

1. Select Living room. For an existing whole-dashboard share, first clear **Share entire dashboard including hidden and future tabs**. Check the displayed tab list before saving. Include any required subviews explicitly.
2. Confirm sharing the selected tab configurations. Review the filtered list of entities and save. Test links between cards and views.
3. New shares start with no tabs selected. New tabs stay excluded when sharing individual tabs. Existing shares without a tab selection continue to include the entire dashboard.

Guests see selected tabs even if Home Assistant hides them otherwise or shows them only to certain users. If you share the entire dashboard, such tabs stay hidden from guests and without live data.

Selection follows the tab URL path or, if absent, its title. Use stable, unique paths and never reuse a shared path or title for private content. Reordering is safe. If an identifier disappears or becomes ambiguous, the server blocks access to that dashboard until corrected. For disabled tabs, assign a unique URL path in Lovelace. Strategy-generated dashboards do not support tab selection.

**FP2 and shared sensors since 0.4.3**

All cards across shared tabs on one dashboard have access to the same approved live data. Use separate dashboards for independent data permissions. The server replaces `custom:fp2-…` cards with a lock by default, including existing shares. Enable FP2 explicitly per dashboard under **Edit → Dashboards and permissions** to share floor plans, devices and room configuration. Choose the permitted floor plan values under **Live data**. Other custom cards and static images can display their own content.

**Before sharing**

With tab selection, the server sends only selected views and shared dashboard settings. These can still contain links, names and entity IDs. Sharing the entire dashboard sends the **complete dashboard configuration**, including hidden views, entity IDs, card text, links, resources and future changes. Entity selection limits live data and control permissions. Keep secrets out of shared configurations. Only use trusted resources. Cards can run their own JavaScript and open their own dialogs.

### Manage guest access

For a display-only dashboard, disable details, controls and history. With both details and controls disabled, cards and badges ignore input. Dashboard tabs and the guest menu remain available.

**Guest sign-in links** shows the current address, local addresses, external HTTPS URL, active Home Assistant Cloud addresses and domains detected from running Cloudflared and NGINX Home Assistant SSL proxy apps. The list refreshes on opening, on returning to the browser tab and every minute. Each address appears once. Additional Cloudflared hosts must explicitly target Home Assistant. For domains known only to your provider, such as a token-managed tunnel, choose **Add a custom remote URL**. Enter only the HTTPS origin of your own instance, such as `https://ha.example.org`. Dashboard Share appends `/api/dashboard_share/guest`. Copy the appropriate link and test it over mobile data. Cloudflare Access may require a separate sign-in.

Only administrators see the link list. Adding or removing URLs does not change remote access or guest permissions.

Guests can switch dashboards or sign out using **☰** at the bottom right. Use **Dashboard Share → Edit** to add dashboards to an existing account. **Disable** ends active sessions immediately. To restore access, choose **Edit → Account enabled → Save**. If a personal link got into the wrong hands, select **Create new link**. The old one stops working. Existing accounts keep their previous sign-in until you switch them to a personal link under **Edit**.

Each account shows its open sessions, the last sign-in and wrong passwords of the last 24 hours. Restarting Home Assistant resets these figures. **Sign out everywhere** ends all sessions and forgets remembered devices. After ten wrong passwords, Home Assistant notifies you. Every sign-in with a password fires the event `dashboard_share_sign_in` with the account name in `username`, and every control `dashboard_share_action` with `action` and `entity_id` as well. Both appear in the logbook and work for automations, for example to send you a message.

If a share no longer fits its dashboard, for example because a tab is missing or an approved button was changed, **Settings → System → Repairs** tells you. For bug reports, you can download diagnostics from the integration. They contain no names, addresses or keys.

**Upgrading from 0.1.0**

The separate guest layout has been retired. Existing shares remain blocked until you open **Dashboard Share → Edit**, confirm full configuration sharing for each dashboard and save the account. Custom names and ordering from the old guest layout are discarded.

**Going back to an older version**

Version 0.5.5 and older know neither personal links nor the choice of single devices. There, name and password are enough again, and **Controls** covers all approved lights, switches, fans and helpers. Disable affected accounts before you go back.

Dashboard Share falls back to English for unknown languages and missing messages. Regional variants such as `de-AT` use the base language if no exact catalog exists. Guest sign-in uses the browser language unless the link specifies a language. Append `?lang=en` or `?lang=de` to preselect a language. States, icons and decimal places appear as in Home Assistant.

Dashboard Share provides separate guest accounts for selected Lovelace dashboards. Starting with 0.2.0 the guest browser loads the Lovelace frontend from your Home Assistant installation, the saved original configuration, themes and registered local dashboard resources. Lovelace arranges views, sections, stacks, badges and cards. Its normal responsive layout applies on desktop and mobile.

### Permissions and compatibility

| Option | Effect |
| --- | --- |
| Entities | Current states and selected attributes needed by cards. New entities require explicit approval. Cards without a selected entity may show an unavailable state. |
| Additional attributes | Expand a selected entity to approve individual additional text and numeric values for widgets. These are visible even when details are disabled. Check their contents first. |
| Details | Enables the standard HA more-info dialog. When disabled, the integration blocks standard dialogs and withholds additional detail fields. Guests can still inspect data delivered for rendering. |
| History | With Recorder enabled, allows up to 24 hours of state history per selected entity, including periods before sign-in. Limited to 4,000 entries per entity. |
| Monthly and yearly values | Long-term statistics per selected entity for `statistic` and `statistics-graph` cards, including periods before sign-in. Limited to 4,000 entries per entity. |
| Cameras | Still pictures and live views of selected cameras. Live views need a camera that Home Assistant serves over WebRTC. Other cameras show still pictures (`camera_view: auto`). Talking through a camera also requires controls. |
| Calendars | Events of selected calendars for the calendar card, up to 62 days per request. Description and location appear only if **Details** are allowed as well. |
| Templates | Home Assistant evaluates the templates (`{{ … }}` and `{% … %}`) of shared cards. The result can also show values of entities that are not selected. Guests cannot send expressions of their own. Without this right, only simple reads of approved entities work. |
| Buttons | Individual actions of cards, such as a button that opens the front door (`perform-action`). Home Assistant performs them exactly as saved on the dashboard. Guests cannot send other values or targets. A changed action stays blocked until you approve it again. Independent of controls. |
| Controls | Control individually selected devices: lights, switches, fans and helpers, and if you choose so heating, covers, locks, buttons, scenes, scripts, media players and more. Every action targets one approved entity, and every value has to be within the limits of the device. Shares from earlier versions keep their scope until you save them again. |
| Edit original | On storage dashboards, guests may rename selected ✎ cards and swap adjacent approved cards in the same list. This affects everyone. Supported unique card types are `tile`, `entity`, `button`, `gauge`, `sensor` and `light`. |

Back up the original before enabling write access. To undo edits, swap cards back and restore their previous names in the card editor. Disabling or deleting an account leaves previous edits in place.

**Card compatibility limits**

The original layout runs with a restricted guest data connection. Dashboard Share supplies only approved states, selected attributes and limited APIs. Built-in and local custom cards that can use those interfaces can run in place. Supported features include plain Markdown with simple `{{ states('sensor.room') }}` / `{{ state_attr('sensor.room', 'heat_index') }}` substitutions, weather forecasts, basic history requests and visibility conditions that approved values can decide. Unrestricted services, camera streams over HLS or MJPEG, the energy dashboard, external scripts and integration-specific APIs may be unavailable. Dynamically generated cards may have undetected entity references. Test each dashboard with a guest account. There is no fallback layout.

### Time rules and operation

Home Assistant's time zone applies. Blank dates leave the corresponding boundary open. Two blank time fields mean all day. Start times are inclusive and end times exclusive. Friday 22:00 to 06:00 extends into Saturday morning unless Friday is the last permitted date. In that case access ends at midnight.

The server checks every request. Active browsers refresh states about every four seconds, and right after an action of the guest. If a device takes more than ten seconds to act, the page goes on without a result. Hidden pages ask only once a minute. Sessions last 1–1,440 minutes as configured. Disabling, changing or deleting an account ends its sessions. Previously delivered data can remain on the device. Removing the integration deletes the accounts. When the network fails, the page stays open and reconnects on its own. After refreshing the guest page or restarting Home Assistant, guests need to sign in again, except on remembered devices.

With **Allow staying signed in**, guests can have up to ten devices per account remembered. The key is kept in a cookie that scripts cannot read. Home Assistant stores only its hash. Remembered devices lose access with a new password or link, through **Disable** or **Sign out everywhere**, when the guest signs out and after 90 days without use. Access times apply to them as well. A tablet on the wall signs in again by itself once the next one begins.

Use HTTPS or a trusted VPN, a dedicated browser profile without a signed-in HA account and individual guest passwords. Existing HA accounts retain their own access. Passwords are hashed with scrypt and a unique salt. Session tokens are kept in memory. A personal link allows ten sign-in attempts per minute. Accounts without one share six attempts per address (IPv6: per /64 network) and 40 overall per minute, including successful attempts.

Each account keeps up to 20 sessions. After that, the oldest one ends. After 20 quick actions, controls and edits are limited to one every two seconds, and after 300 requests to ten per second. Up to 24 live views run at a time, and after 40 quick starts a new one begins every five seconds.

## Entwicklung / Development

[Automatisierte Tests / Automated tests](.github/workflows/test.yml) · [Home Assistant Core](tests/core_smoke.py) · [Browser](tests/browser.py)

Die Browser-Tests verwenden das offizielle Frontend und synthetische Daten. Der Core-Test verwendet eine temporäre Instanz im offiziellen Container. Prüfe beide nach Updates des Frontends und der internen Lovelace-Schnittstellen.

Browser tests use the official frontend and synthetic data. The Core test runs a temporary instance in the official container. Run both after updates to the frontend or internal Lovelace APIs.
