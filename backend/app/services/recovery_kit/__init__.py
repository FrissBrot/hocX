"""Notfallmappe (Admin-Konsole › Backups): Skript, das auf dem Server alle für einen Restore nötigen
Werte und Schlüssel in eine Datei schreibt. Das Backend liest dafür nie Secret-Werte - es kennt nur
Namen, Herkunft und Bedeutung (catalog.py) und den nicht geheimen Zustand der Installation."""
