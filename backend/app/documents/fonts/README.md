# Schriften der Dokument-Engine

Mitgeliefert, damit Dev, CI und Produktion identisch rendern (der Typst-Compile nutzt keine
Systemschriften). Alle Schriften stehen unter der SIL Open Font License 1.1 (Roboto Slab:
Apache License 2.0); die Lizenztexte liegen jeweils daneben. Die Dateien sind unverändert
(keine Teilmengen, keine Umbenennung), damit die Reserved Font Names der OFL gewahrt bleiben.

| Familie | Dateien | Quelle | Lizenz |
|---|---|---|---|
| Inter 4.1 | `Inter-*.ttf` | github.com/rsms/inter | `LICENSE-Inter.txt` (OFL 1.1) |
| Liberation Sans/Serif 2.1.5 | `LiberationSans-*.ttf`, `LiberationSerif-*.ttf` | github.com/liberationfonts | `LICENSE-Liberation.txt` (OFL 1.1) |
| Noto Sans 2.015 | `NotoSans-*.ttf` | github.com/notofonts/latin-greek-cyrillic | `LICENSE-NotoSans.txt` (OFL 1.1) |
| Source Sans 3 | `SourceSans3-*.ttf` | github.com/adobe-fonts/source-sans @ `87b37a2daaed` | `LICENSE-SourceSans3.txt` (OFL 1.1) |
| Source Serif 4 | `SourceSerif4-*.ttf` | github.com/adobe-fonts/source-serif @ `80d3f8894c09` | `LICENSE-SourceSerif4.txt` (OFL 1.1) |
| Lato | `Lato-*.ttf` | github.com/google/fonts @ `8f363c2f4579` | `LICENSE-Lato.txt` (OFL 1.1) |
| Merriweather | `Merriweather-*.ttf` | github.com/SorkinType/Merriweather @ `4481226b3368` | `LICENSE-Merriweather.txt` (OFL 1.1) |
| Montserrat | `Montserrat-*.ttf` | github.com/JulietaUla/Montserrat @ `555facfb2a18` | `LICENSE-Montserrat.txt` (OFL 1.1) |
| Open Sans | `OpenSans-*.ttf` | github.com/googlefonts/opensans @ `6cbc400d4855` | `LICENSE-OpenSans.txt` (OFL 1.1) |
| IBM Plex Sans | `IBMPlexSans-*.ttf` | github.com/IBM/plex @ `ba3013d72a84` | `LICENSE-IBMPlexSans.txt` (OFL 1.1) |
| IBM Plex Serif | `IBMPlexSerif-*.ttf` | github.com/IBM/plex @ `ba3013d72a84` | `LICENSE-IBMPlexSerif.txt` (OFL 1.1) |
| Roboto Slab | `RobotoSlab-*.ttf` | github.com/googlefonts/robotoslab @ `67af3ce9c4ca` | `LICENSE-RobotoSlab.txt` (Apache 2.0) |
| Work Sans | `WorkSans-*.ttf` | github.com/weiweihuanghuang/Work-Sans @ `b35c81086186` | `LICENSE-WorkSans.txt` (OFL 1.1) |
| Noto Color Emoji 2.051 | `NotoColorEmoji.ttf` (CBDT) | github.com/googlefonts/noto-emoji | `LICENSE-NotoColorEmoji.txt` (OFL 1.1) |

Noto Sans und Noto Color Emoji sind Fallbacks für Zeichen, die die Hausschrift nicht hat.
Typst bringt zusätzlich DejaVu Sans Mono (Code) mit.

## Zusätzliche Schriften (1.13)

Auswahl im Brand Studio und in der Einrichtung (`builtin_fonts.py`, Frontend
`lib/documents/builtin-fonts.ts`). Quelle sind die statischen TTF der offiziellen Projekt-Repos
(Commit oben), Schnitte Regular, Bold, Italic, BoldItalic (Roboto Slab hat keine Kursive). Alle
decken die Zeichen für Deutsch, Französisch und Italienisch ab (inkl. « » ’ € ß œ).
Neue Schrift: Dateien `<Präfix>-<Schnitt>.ttf` und Lizenz hier ablegen, Eintrag in
`builtin_fonts.py` und `builtin-fonts.ts`, Labels `documentStudio.font.<key>` und
`documentStudio.identity.font.builtin.<key>` in allen Sprachen, Prüfsumme unten ergänzen.

SHA-256 der Dateien (Stand des Downloads):

```
9214b9d95e4231c609802815c2646c98174e2102d0d37f88978a7f8e71006e6a  SourceSans3-Bold.ttf
7978291fc1bf314db887e0366853b33c5cf2e964c7b95cfb9ce403a6ec46a842  SourceSans3-BoldItalic.ttf
192afd78f0f54a3c69eaf02d43f4d9a821e9d6110e41d3d25d61a7385cd580e4  SourceSans3-Italic.ttf
4644c81b86ec9caaa76b634889968ed3c4f4f52f054855933acc7c2b21e53b0f  SourceSans3-Regular.ttf
7cf4f4e1ad74f45058d5bc61716b82560442fbdcd9d3654d2dea96bf6c683d86  SourceSerif4-Bold.ttf
7b215b37f8873f5579f3f8d2ded3ca7c588e2f435cd996605ebfc5befe2cd5eb  SourceSerif4-BoldItalic.ttf
9d2950a8f1da66e21502c35d646a1d2148e79f9ea43fd2158cf02f5232e7f430  SourceSerif4-Italic.ttf
e5a4ee6a3d87bb9024796be390c6771e2a0eb1883dae25effaf57ca01668e24b  SourceSerif4-Regular.ttf
8a0aace75d33794eece4b28187bfc1df0bbd2888b5d8a56e01788c8d65d16be1  Lato-Bold.ttf
62c1b7f0d2e74b45960154c3520efc337b553db0961bfdc950d5618334596cc8  Lato-BoldItalic.ttf
e399c44efe1387100531d26c7e4800c5d12251b890d6654a3098c7c679cb1786  Lato-Italic.ttf
d636e4683231f931eda222d588e944d082bfd3bdba02f928bee461c0f185b251  Lato-Regular.ttf
a2fa4f57946c62036f79d9e8b4b642515001d65af1e6a98afc0b94bf669e3f11  Merriweather-Bold.ttf
f9bf9c32fc1297711b7d309cee9c9ba10ebb00148f4ceda21760f4b1b7e3e8ef  Merriweather-BoldItalic.ttf
1f73096441117e56bd867a437188e98bcf8ae7dcc7f676980da2ed2b6b51554d  Merriweather-Italic.ttf
10ec10d1f7a9b5f0eb1a964e06348ce20587d478c661ea36728cce7b57f3de1c  Merriweather-Regular.ttf
bc6e854971cea46b463be6f9eef4d9cd52f51cfc1fc0dd90c9d3e6483dc0ec61  Montserrat-Bold.ttf
b4c121b337aaa977d711b6f397c5b9672d720af622555f1e3f9d3b87f2983665  Montserrat-BoldItalic.ttf
b8fa0ea7f433669d94d27e66ea81cc627deb71861ed9d20f53d7afa1f33ba86a  Montserrat-Italic.ttf
3e8abe50c44c82e2242e97d1ec8c0d385c4890cdc50447bcdb8605c81a38cfb2  Montserrat-Regular.ttf
27da758f4dcac9a65abe914c13b463b42982b9909bc65713424099f4810bd1e6  OpenSans-Bold.ttf
d672a770037104b6af45e1336b3d3c1729c8aea940f81e010f5a8a7319c29a21  OpenSans-BoldItalic.ttf
93bc1bb6abf4e6b7c75d7131714061d5b57cc478abcabe4cb3519bb38fb917aa  OpenSans-Italic.ttf
c53aceea2dcf5b4098099c0c4d0a061d17e178a049317b42a422b1a9f7f8eb59  OpenSans-Regular.ttf
22f59d358e8b9b9fb38ac6ee26a7ea7263ffa1c89a9056c101acff5add91f5d6  IBMPlexSans-Bold.ttf
701f8c2227fac11c2b010196b205307c30d7bd582b91a806461e7e963656cbe0  IBMPlexSans-BoldItalic.ttf
fbcfd6c96fb6188d3d65498e6f8e9719c2a3c0c2932e09255b01bd6d7c78ca12  IBMPlexSans-Italic.ttf
b47ebd72b5ce53b60f909033ff84d6fc12358cc147e2981f8c321ad3f36246b6  IBMPlexSans-Regular.ttf
5fa66833dc80adb6252c793adb555716ec10833d2b1e5b0235b68c72cd69adf0  IBMPlexSerif-Bold.ttf
e33c9d0a692bb26c9c1ece4a35fd2a351317f5a60009d0e9945ae30d0297bf42  IBMPlexSerif-BoldItalic.ttf
d28aa63cf618439712d6b459c5649af1d6d789cb911994f2357f1ce44128f163  IBMPlexSerif-Italic.ttf
6c490ccd38e856c674e0d163f3f40742a75058b7b935998dbfbc1745ba54e474  IBMPlexSerif-Regular.ttf
09cd9e359296e2f9482e2445ba921041913b55e652645df083079a85a272fce4  RobotoSlab-Bold.ttf
fd4d98f8403041d58d67735f4549a42ac7cfc79464d4fac5f02345e1404dd2ca  RobotoSlab-Regular.ttf
e32ca4477095e3b259915d3db0b2acd1091e9d142706a54ba3eb2dcc54184c41  WorkSans-Bold.ttf
a1338695abc364551a6d9dfb183a59970b96371f64512fd755808f6eddc558c9  WorkSans-BoldItalic.ttf
24894df6fcdeb4f1fc993bb8d7f7c6477a64cbb99d7ba5676f972cd9a8ba2143  WorkSans-Italic.ttf
c4df840f74d05fddda0e716c9991f6d176bb278e43c39c8817760bbcbfdad3c5  WorkSans-Regular.ttf
```
