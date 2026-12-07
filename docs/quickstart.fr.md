# Démarrage rapide

1. Décompressez l’archive de l’application dans un dossier local. Exécutez **Launch.cmd**.
2. Cliquez sur **FR**, puis sur **Essayer un exemple**. La réponse pour M-4501 indique la révision, le fluide et la température.
3. Sélectionnez une source pour afficher l’extrait cité. **Aperçu de la page** affiche une page PDF ou une image. **Ouvrir l’original** ouvre le fichier source. Pour les tableaux, la référence indique la feuille, la cellule ou la ligne.
4. Dans **Base locale**, ouvrez ou créez un dossier sur le SSD local. Utilisez **Importer** pour ajouter des fichiers ou autoriser un dossier. Les filtres de collection, d’équipement, de révision et de langue servent aussi de métadonnées lors de l’importation.
5. Dans **Notes**, enregistrez le texte, son auteur et des étiquettes. **Historique** indique les versions enregistrées. Une note enregistrée apparaît immédiatement dans la recherche BM25. L’index vectoriel se complète en arrière-plan.

## Modèles et recherche

Au démarrage, l’application sélectionne **Hybride** si le modèle d’indexation vectorielle configuré est installé, et **BM25** dans une installation sans modèle. La réponse initiale affiche des extraits cités. Vous pouvez préciser « dans le manuel anglais » dans la question. Le filtre **Langue de la source** limite tous les résultats à la langue sélectionnée. Le mode **Faits structurés** présente les valeurs enregistrées avec leurs unités et conditions. Le **Résumé court** sélectionne des phrases parmi les premières sources. Le **Résumé de section** met en cache un extrait de la section.

Pour une installation hors ligne, décompressez l’archive facultative de modèles dans un dossier provisoire. Copiez le dossier `models` à côté de `Launch.cmd` et conservez l’archive avec ses empreintes. Dans **Paramètres**, vous pouvez choisir un autre modèle ou un dossier de modèles accessible en écriture. Le mode **Réponse générée** affiche d’abord les sources, puis le texte en cours de génération. Vérifiez la source et les conditions avant d’utiliser une réponse générée.

Le mode BM25 reste accessible sans aucun fichier de modèle. Sur un ordinateur de 8 Go, vous pouvez désactiver l’indexation en arrière-plan dans **Paramètres**. L’onglet **Avancé** affiche les scores bruts et les durées mesurées.

## Diagnostic et récupération

Si un document numérisé importé avec une ancienne version affiche un extrait vide, réimportez le fichier original avec ses métadonnées d’origine. Le nouvel importateur regroupe les lignes d’un paragraphe et conserve sa position sur la page. Pour une base publiée, réimportez le fichier sur l’ordinateur qui gère la base, puis publiez un nouvel instantané. Utilisez **Aperçu de la page** pour vérifier les séparateurs décimaux et les unités de température sur l’original.

- Les journaux du bureau et du moteur se trouvent dans `%LOCALAPPDATA%\TechnicalKnowledgeBase`. La base de démonstration y est copiée au premier démarrage.
- Dans **Paramètres**, utilisez **Télécharger ou reprendre** après une interruption. Le moteur vérifie l’empreinte SHA-256 avant de charger un modèle.
- Dans **Base locale**, la commande **Revenir** réactive la version publiée précédente. **Restaurer** charge une sauvegarde SQLite créée avec **Sauvegarder**. Conservez le dossier `objects` correspondant à la sauvegarde.
- Pour retrouver une démo vierge, copiez le dossier `demo` de la distribution dans un nouveau dossier local et ouvrez cette copie.
