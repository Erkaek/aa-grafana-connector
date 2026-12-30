# Relier Grafana à Alliance Auth

Le connecteur ajoute une carte **Grafana** dans **Services**. Les membres utilisent leur connexion Alliance Auth. Les responsables choisissent dans l’administration les tableaux de bord et les dossiers auxquels chaque profil donne accès.

[Gestion directe](#gestion-directe) · [Installation technique](#installation) · [Exemple de configuration](#exemple-de-configuration) · [Vérifications](#vérifications) · [Dépannage](#dépannage) · [Retour arrière](#retour-arrière)

## Gestion directe

Ouvrez **Administration → Grafana → Accès et configuration** dans Alliance Auth. Le lien direct est `/admin/grafana_connector/server/`. L’ancienne page redirige vers cette rubrique. Seuls les superutilisateurs peuvent configurer le serveur et valider les panneaux. Pour déléguer les attributions, accordez à un membre du personnel de confiance la permission `grafana_connector.manage_access`. Elle permet de modifier les accès Grafana de tous les groupes et membres.

| Onglet | Utilisation |
| --- | --- |
| Serveur | Tester le serveur, consulter le catalogue seul ou activer la synchronisation |
| Accès | Gérer les droits par groupe, membre, dossier ou tableau |
| Sources | Vérifier les requêtes des panneaux avant leur première mise à disposition |
| Comptes | Contrôler les liaisons et leur état |
| Profils et Règles | Réutiliser des combinaisons de droits avancées |

### Première connexion

Avec le [mode de configuration dans l’administration](../README.md#interactive-setup), le catalogue reste déconnecté au départ. Dans **Serveur**, renseignez l’adresse publique et le numéro de l’organisation autorisée sur le serveur. Le jeton du catalogue reste privé. **Tester la connexion** affiche le nombre de tableaux et de dossiers sans enregistrer le réglage. **Connecter le serveur** ouvre le catalogue seul si vous laissez la case décochée. Vous pourrez ensuite activer la connexion des membres et la synchronisation.

Mettre le serveur en pause arrête la synchronisation et retire le jeton de lecture ainsi que les validations des panneaux. Cela conserve les comptes, les attributions et les sessions Grafana. Révoquez les accès nécessaires avant la pause.

### Attribuer des droits

Ouvrez l’onglet **Accès**.

1. Dans **Groupes** ou **Membres**, sélectionnez une cible. La recherche prend en compte le nom du compte et son personnage principal. Utilisez **Afficher la suite** pour parcourir les résultats supplémentaires.
2. Vérifiez **Connexion à Grafana**. Choisissez **Autoriser la connexion** si nécessaire. Cette permission de base débloque également les profils déjà attribués. La valeur initiale **Ne rien changer** préserve le réglage existant.
3. Recherchez un tableau ou un dossier. Choisissez **Lecture**, **Modification** ou **Aucun** dans la colonne **Droit direct**. Vous pouvez également cocher plusieurs lignes visibles et appliquer le même niveau à toute la sélection.
4. Cliquez sur **Vérifier les changements**, relisez le récapitulatif puis choisissez **Enregistrer les modifications**. Les modifications masquées par un filtre figurent aussi dans le récapitulatif. Une sélection périmée ou modifiée par un autre administrateur est refusée.
5. Les équipes sont mises à jour au prochain passage du planificateur. **Synchroniser** lance immédiatement la synchronisation de tous les profils gérés.

Le catalogue lit les tableaux et dossiers visibles par le compte de service dans l’organisation configurée. **Actualiser le catalogue** récupère les nouvelles ressources. La consultation seule ne crée aucune permission. **Détails des accès** affiche les permissions renvoyées par Grafana et les identifiants des sources détectées, sans exposer les requêtes SQL. Les sources conservent leurs propres autorisations.

La colonne **Autres droits** indique les accès hérités ou accordés par les profils avancés. **Aucun** retire seulement le droit direct. Une autorisation de modification reçue par un groupe ou un dossier reste applicable. La vue **Toutes les attributions** affiche les règles d’Alliance Auth. Les permissions ajoutées manuellement dans Grafana restent indépendantes.

La première attribution génère un profil technique réutilisable par ressource et niveau. Les groupes et utilisateurs d’Alliance Auth restent la source des attributions. Les profils automatiques sont protégés dans l’administration avancée. Les dernières modifications sont inscrites dans le journal d’administration de Django. Les membres retrouvent les ressources attribuées dans **Grafana → Mes tableaux de bord**.

### Lecture protégée

Si des tableaux partagent une source, donner à un membre le droit de l’interroger peut lui permettre de lire d’autres données. Le connecteur propose une consultation limitée aux résultats validés dans Alliance Auth.

1. Dans **Serveur**, une fois la synchronisation activée, enregistrez le jeton d’un compte de service distinct, limité à la lecture de l’organisation et aux requêtes sur les sources nécessaires. Le jeton est chiffré. Il reste sur le serveur.
2. Dans **Sources**, choisissez un tableau, ouvrez **Vérifier les requêtes enregistrées** et sélectionnez les panneaux. Vérifiez toutes les colonnes renvoyées, y compris les colonnes masquées et les valeurs avant transformation. Une modification de la requête, du panneau ou de la période peut nécessiter une nouvelle validation.
3. Attribuez le tableau ou son dossier dans **Accès**. Les droits individuels et ceux des groupes déterminent automatiquement qui peut lire les résultats. Aucune permission supplémentaire sur les sources n’est attribuée aux membres.
4. Le membre connecté ouvre **Grafana → Mes tableaux de bord → Lecture protégée**. Il choisit le panneau puis **Afficher les résultats**. Les valeurs sont présentées sous forme de chiffre ou de tableau, avec les filtres enregistrés. La lecture native dans Grafana reste soumise à ses propres autorisations.

Les requêtes non prises en charge sont exclues. Les variables de liste ne sont pas recalculées. Le connecteur ne reproduit ni les graphiques ni les transformations du tableau. Pour arrêter la lecture d’un tableau, décochez tous les panneaux et enregistrez.

### Mise à niveau depuis les versions 0.1 et 0.2

Sauvegardez la base et la configuration, installez la nouvelle version, exécutez `python manage.py migrate grafana_connector` puis rechargez les processus Alliance Auth. Les profils existants restent disponibles. La migration n’accorde aucun droit à un membre.

## Exemple de configuration

Prenons une équipe qui doit consulter les stocks et un responsable qui doit aussi modifier le tableau de ravitaillement.

| Profil à créer | Ressource Grafana | Accès | Attribution dans Alliance Auth |
| --- | --- | --- | --- |
| Logistique | Dossier Stocks | Lecture | Groupe Logistique |
| Ravitaillement | Tableau Approvisionnement | Modification | Responsable logistique |

1. Dans **Administration → Grafana → Profils d’accès**, créez *Logistique* puis *Ravitaillement*. L’enregistrement crée automatiquement les permissions correspondantes dans Alliance Auth.
2. Ouvrez **Accès aux tableaux et dossiers → Ajouter**. Sélectionnez le profil, puis une ressource du catalogue Grafana. Choisissez **Lecture** ou **Modification**. Créez une règle par ressource. Un profil peut en regrouper plusieurs.
3. Dans les permissions du groupe *Logistique*, recherchez **Grafana**. Cochez **Can connect to Grafana** et **Grafana | Logistique**. La première permission permet de se connecter. La seconde détermine ce que le membre peut consulter.
4. Sur la fiche utilisateur du responsable, ajoutez **Grafana | Ravitaillement**. Si cette personne ne fait pas partie du groupe, donnez-lui aussi la permission de connexion. Les mêmes permissions fonctionnent dans les états d’Alliance Auth.
5. Le membre ouvre **Services → Grafana → Connecter**. Au premier passage, Grafana crée un compte distinct. Attendez la synchronisation, puis actualisez Grafana. Le premier écran peut être vide pendant quelques secondes.

Les autorisations se cumulent. Un droit reçu via un dossier s’applique aussi à ses tableaux. Accorder la lecture sur un tableau ne retire pas un droit de modification hérité. Utilisez un compte ordinaire pour les essais, car un superutilisateur Alliance Auth dispose de toutes les permissions.

## Vérifications

Dans **Connexions au service**, l’identifiant Grafana apparaît après la première connexion et la synchronisation. Vérifiez avec un membre pilote les quatre points suivants.

- Le tableau autorisé s’ouvre et ses panneaux affichent les données attendues.
- Un lien direct vers un tableau interdit reste inaccessible.
- Après retrait du profil, le membre perd le droit à la prochaine synchronisation, sauf si un autre groupe, état, dossier ou droit personnel le lui accorde encore.
- Le compte Grafana historique fonctionne toujours dans une autre session de navigateur.

**Un tableau accessible peut afficher une erreur de données.** Les comptes créés ont le rôle d’organisation `None`. Le connecteur gère les tableaux et les dossiers. Il ne donne aucun droit de requête sur les sources. Lorsque l’édition de Grafana le permet, accordez séparément les droits de requête à l’équipe indiquée sur le profil. Restreignez les données à la source. Un utilisateur autorisé à interroger une base peut construire ses propres requêtes. Le rôle global `Viewer` peut exposer des ressources supplémentaires. Consultez la [documentation Grafana sur les sources de données](https://grafana.com/docs/grafana/latest/administration/data-source-management/).

## Retirer des droits

| Besoin | Action |
| --- | --- |
| Retirer un tableau pour tout un profil | Décochez **Activé** sur la règle. |
| Changer la ressource liée | Désactivez la règle initiale et créez la nouvelle. Réactivez une règle existante si la paire est déjà connue. |
| Suspendre un profil entier | Désactivez le profil. Ses références restent disponibles pour retirer les droits. |
| Retirer un accès individuel | Vérifiez les permissions directes, les groupes et l’état du membre. |
| Bloquer la reconnexion | Retirez toutes les attributions de **Can connect to Grafana**. Le bouton **Déconnecter** permet au membre de se déconnecter volontairement. |

Le connecteur conserve le compte Grafana. Les autorisations qu’il gère sont retirées à la prochaine synchronisation réussie. Une session Grafana ouverte peut rester active. En cas d’urgence, contrôlez directement les sessions et droits supplémentaires dans Grafana. Les comptes locaux, les liens publics et l’accès anonyme restent indépendants.

## Installation

Version candidate testée avec Python 3.12, Alliance Auth 5.7.1, Django 5.2.20 et Grafana 13.3.1. Prévoyez Redis et une organisation cible. Vérifiez qu’aucun autre fournisseur n’utilise déjà **Generic OAuth**. Conservez un accès administrateur local et sauvegardez les configurations et bases.

### 1. Installer le paquet

Dans l’environnement Python d’Alliance Auth, installez la révision relue. Remplacez `main` par son identifiant de commit pour figer la version.

```sh
python -m pip install "aa-grafana-connector @ git+https://github.com/Erkaek/aa-grafana-connector.git@main"
```

### 2. Configurer Alliance Auth

Créez un compte de service Grafana dédié à l’organisation. Consultez [les actions nécessaires](../SECURITY.md). Placez le jeton dans un fichier lisible uniquement par le compte système d’Alliance Auth. Adaptez les adresses et le chemin dans `local.py`.

```python
from pathlib import Path

INSTALLED_APPS += ["oauth2_provider", "grafana_connector"]
APPS_WITH_PUBLIC_VIEWS = [*globals().get("APPS_WITH_PUBLIC_VIEWS", []), "grafana_connector_api"]
OAUTH2_PROVIDER = {
    "SCOPES": {"grafana": "Connexion à Grafana"},
    "PKCE_REQUIRED": True,
    "ACCESS_TOKEN_EXPIRE_SECONDS": 300,
    "REFRESH_TOKEN_EXPIRE_SECONDS": 600,
}
GRAFANA_CONNECTOR = {
    "PUBLIC_URL": "https://grafana.example.org",
    "API_URL": "https://grafana.example.org",
    "ORG_ID": 1,
    "CLIENT_ID": "aa-grafana",
    "TOKEN": Path("/etc/allianceauth/grafana.token").read_text().strip(),
    "ENABLED": False,
    "APPLY": False,
    "AUTO_SYNC": False,
}
```

Si Django OAuth Toolkit est déjà installé, conservez sa configuration et ajoutez uniquement la portée `grafana`. Évitez les doublons dans les applications. Seuls les deux points d’entrée de communication entre serveurs sont dispensés de la connexion interactive. Ils vérifient le code OAuth ou le jeton.

Depuis le répertoire du projet, vérifiez les migrations et créez le client OAuth. Le chemin du secret doit être nouveau et privé.

```sh
python manage.py check
python manage.py migrate oauth2_provider
python manage.py migrate grafana_connector
python manage.py grafana_setup --secret-file /chemin/prive/client.secret
python manage.py grafana_sync
```

Le jeton du compte de service permet à Alliance Auth de gérer les équipes. Le secret du client OAuth permet à Grafana de vérifier une connexion. Ce sont deux fichiers différents.

### 3. Configurer Grafana

Transférez le secret du client de manière sécurisée. Utilisez le [bloc de configuration Generic OAuth du guide technique](../README.md#installation) en adaptant les domaines, le chemin du fichier et `root_url`. Vérifiez l’organisation par défaut, l’option `use_pkce = true`, la désactivation de la connexion automatique et celle du rapprochement des comptes par adresse électronique. Rechargez Grafana. Vérifiez l’accès local avant de poursuivre.

### 4. Activer progressivement

Passez `ENABLED` à `True`, rechargez Alliance Auth et créez les premiers profils. L’activation autorise la création volontaire des comptes OAuth, même en mode simulation. Laissez `APPLY` à `False` pour examiner les changements d’équipes sans les appliquer.

```sh
python manage.py grafana_sync
```

Après contrôle, passez `APPLY` à `True` et rechargez les processus concernés. Planifiez la commande suivante toutes les minutes sous le compte système d’Alliance Auth.

```sh
python manage.py grafana_sync --apply
```

Vous pouvez aussi utiliser [Celery Beat](../README.md#installation) et activer `AUTO_SYNC` pour accélérer les mises à jour. Choisissez une seule planification périodique. Surveillez les erreurs. Planifiez également `python manage.py cleartokens` chaque jour après vérification des durées de conservation des autres clients OAuth.

## Dépannage

| Symptôme | Contrôle |
| --- | --- |
| Carte absente | Vérifiez le personnage principal, la permission de connexion et `ENABLED`. |
| Catalogue vide | Contrôlez le jeton, l’organisation et les droits de lecture des dossiers et tableaux. |
| Retour de connexion incorrect | Comparez `root_url`, `PUBLIC_URL` et l’adresse du client OAuth. Vérifiez HTTPS et le proxy inverse. |
| Connexion en attente | Terminez la première connexion, vérifiez le planificateur et exécutez la simulation. |
| Équipe inconnue ou membre inattendu | Contrôlez l’identifiant et le nom de l’équipe réservée. N’ajoutez aucun membre à la main. Le connecteur suspend les droits de cette équipe en cas de membre étranger. |
| Droit encore présent | Vérifiez la dernière synchronisation, les héritages, les droits manuels et le compte utilisé. |

## Retour arrière

Mettez `ENABLED=False` en conservant temporairement `APPLY=True`, rechargez Alliance Auth puis exécutez la synchronisation avec `--apply`. Relancez la simulation et vérifiez l’absence d’erreur et de changement en attente. Arrêtez la tâche planifiée, désactivez le fournisseur OAuth dédié et révoquez le jeton de service. Rétablissez les paramètres sauvegardés. Conservez les tables de correspondance et les comptes historiques. Si OAuth est partagé, préservez les autres clients.
