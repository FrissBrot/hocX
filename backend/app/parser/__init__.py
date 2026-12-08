"""Parser-Dienst (1.14, Security-Register C-06): nicht vertrauenswürdige Bilder und Dokumente werden
nur im Dienst parser-worker dekodiert. Aufrufer nutzen ``app.parser.client`` (Backend) bzw. die
Kopie von ``protocol.py`` (Abgabebox, Foto-Worker); ``app.parser.ops`` läuft nur im Kindprozess."""
