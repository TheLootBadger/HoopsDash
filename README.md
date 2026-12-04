# Hoops Desk (Web-Version)

Basketball-Widget für PC und Handy: Ergebnisse, Spielplan, Tabellen und News deiner Teams.

- **Daten:** `fetch.py` läuft per GitHub Actions alle 30 Minuten (`.github/workflows/update.yml`) und veröffentlicht `public/` auf GitHub Pages.
- **Teams ändern:** `config.json` bearbeiten und speichern. Der nächste Lauf startet automatisch.
- **Sofort aktualisieren:** Actions → „Update data“ → „Run workflow“.

Quellen: ESPN (NBA), 365Scores (EuroLeague, Betclic Élite, BBL, EuroCup, CBA, CEBL, NBL), 2basketballbundesliga.de (ProB), Google News.
