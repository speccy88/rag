"""Short anchor markers reviewed on the pinned manufacturer PDF pages."""

# document id, PDF page (one-based), section, extracted markers, group, question,
# expected value, unit, conditions, task kind. Related publications share a split.
PUBLIC_QUESTIONS = [
    ("acs355-user-manual-en", 3, "Title page", ["3AUA0000066143 Rev E"], "en_en", "Which revision of ABB’s English ACS355 user manual 3AUA0000066143 is in this collection?", "E", "", "English user manual", "revision"),
    ("acs355-user-manual-fr", 3, "Page de titre", ["3AUA0000071760 Rév D", "3AUA0000066143"], "fr_fr", "Quelle est la référence du document original indiquée sur la page de titre du manuel de l’utilisateur ACS355 en français?", "3AUA0000066143", "", "traduction 3AUA0000071760", "identifier"),
    ("acs355-quick-guide-en", 2, "Fault codes", ["0001 OVERCURRENT", "trip limit"], "fr_en", "Dans le guide rapide ACS355 anglais rév. C, que signifie le code 0001 pour le courant de sortie?", "overcurrent", "", "output current exceeds trip limit", "troubleshooting"),
    ("acs355-quick-guide-fr", 2, "Codes de défaut", ["0001 SURINTENSITÉ", "valeur de déclenchement"], "en_fr", "What fault name does ABB’s French ACS355 quick guide give for 0001?", "SURINTENSITÉ", "", "current above trip limit", "troubleshooting"),
    ("acs355-quick-guide-fr", 2, "Mise en route", ["vitesse mini (2001)", "temps d’accélération 1 (2202)"], "fr_fr", "Quel paramètre règle le premier temps d’accélération dans le guide rapide ACS355 3AXD50000629435?", "2202", "", "temps d’accélération 1", "identifier"),
    ("ti-lm358", 1, "Features", ["300µA/ch", "B, BA versions"], "fr_en", "Quel est le courant de repos typique par canal des versions B et BA dans la fiche LM358 de Texas Instruments?", "300", "µA/channel", "B and BA versions, typical", "fact"),
    ("ti-lm358", 10, "5.7 Electrical Characteristics", ["VOS Input offset voltage", "LM358A"], "en_en", "Which two amplifier grades share section 5.7 of the TI LM358 datasheet’s electrical characteristics?", "LM358 and LM358A", "", "section 5.7", "table"),
    ("atv320-programming-en", 1, "Title page", ["NVE41295.06", "Programming Manual"], "en_en", "What revision of the English ATV320 programming manual NVE41295 is in the corpus?", "06", "", "English programming manual", "revision"),
    ("atv320-programming-fr", 1, "Page de titre", ["NVE41296_05", "programmation"], "fr_fr", "Quelle révision du guide de programmation français NVE41296 figure dans le corpus?", "05", "", "guide de programmation français", "revision"),
    ("atv320-installation-en", 15, "Related Documents", ["NVE21777 (English)", "Annex (SCCR)"], "fr_en", "Quelle référence du manuel d’installation anglais ATV320 désigne l’annexe de démarrage SCCR?", "NVE21777", "", "Getting Started Annex (SCCR)", "table"),
    ("atv320-installation-fr", 16, "Documents à consulter", ["NVE21777 (Anglais)", "NVE41296 (Français)"], "en_fr", "What is the French programming guide’s reference in the French ATV320 installation manual’s related documents?", "NVE41296", "", "French programming guide", "table"),
    ("atv320-getting-started-en", 1, "Download the manuals", ["NVE41289", "NVE41295"], "en_en", "Which ATV320 installation and programming manuals are listed together under Download the manuals in the English start-up leaflet?", "NVE41289 and NVE41295", "", "English installation and programming manuals", "identifier"),
    ("atv320-getting-started-fr", 1, "Téléchargement des guides", ["NVE41290", "NVE41296"], "en_fr", "Which installation and programming references appear together in the French ATV320 getting-started leaflet?", "NVE41290 and NVE41296", "", "French installation and programming manuals", "identifier"),
    ("ti-lm393", 17, "Overview", ["open-collector outputs", "level shift"], "en_en", "What type of output stage lets the dual comparators level-shift in the TI LM393 datasheet’s overview?", "open-collector", "", "level shift independent of VCC", "fact"),
]

PUBLIC_SPLIT = {"ABB ACS355": "dev", "TI LM358": "dev", "Schneider ATV320": "test", "TI LM393": "test"}
