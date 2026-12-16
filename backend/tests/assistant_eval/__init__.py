"""Evaluation des KI-Assistenten (hocX 1.17, Paket «L und Evaluation»).

- ``seed``: synthetischer Testmandant (nur erfundene Daten, deterministisch, idempotent).
- ``questions.yaml``: Testset (de/fr/it/en) mit erwarteter Art, Quellen und Zahlen.
- ``harness``: Lauf gegen einen Stack mit Testmandant - offline mit dem deterministischen
  Testmodell (``OracleModel``, CI) oder gegen den konfigurierten europäischen Anbieter (nur
  ausdrücklich, ``backend/scripts/assistant_eval.py --real``), Bericht mit Trefferquoten und
  ANON-Lecks aus der Aufzeichnung (``Recorder``).

Claude/Anthropic ist hier nie Anbieter; das Produkt kennt nur ``app/assistant/provider.py``.
"""
