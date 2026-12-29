# Guide de compréhension

Objectif : pouvoir expliquer ce projet seul, sans notes. Compte 3 à 5 séances d'une heure.

## L'idée en 30 secondes

« Un automate protège un moteur avec des seuils fixes : il réagit quand c'est déjà grave. J'ajoute un détecteur qui apprend le comportement sain et compare chaque mesure à ce qu'elle devrait être pour la charge actuelle. Il alerte plus tôt, mais l'automate garde seul le pouvoir d'arrêter la machine. »

## Ordre de lecture

### 1. L'automate : `src/smm/plc.py`, puis `plc/FB_MotorControl.st`

- **Cycle automate** : lire les entrées, exécuter la logique, écrire les sorties. Ici toutes les 100 ms.
- **États** : IDLE → STARTING → RUNNING → STOPPING → IDLE. FAULT est accessible depuis tous les états.
- **TON** : temporisation. Une vibration doit dépasser 4,5 mm/s pendant 5 s avant l'arrêt, donc un pic ne suffit pas.
- **Front montant** : maintenir Start appuyé ne relance pas le moteur après un défaut.
- **Défaut mémorisé** : il faut un Reset, et la cause doit avoir disparu.

*Exercice : passe la temporisation de vibration à 8 s dans les deux fichiers. Quels tests échouent si tu n'en modifies qu'un ?*

### 2. Le moteur : `src/smm/motor.py`

- L'échauffement suit le **carré du courant** (pertes Joule, RI²).
- La température suit avec retard : premier ordre, constante de temps d'environ 10 minutes.
- Chaque `seed` donne une machine légèrement différente.

*Exercice : ajoute une panne « capteur de température bloqué ».*

### 3. OPC UA : `src/smm/server.py`

- Protocole standard entre automates et logiciels, indépendant du fabricant.
- Chaque variable est un **nœud** avec un identifiant et un type.
- `Time` sert aussi de **battement de cœur** : s'il se fige, le collecteur considère la liaison perdue.

*Exercice : connecte UaExpert (gratuit) à `opc.tcp://127.0.0.1:4840/smm` et écris `CmdStart`.*

### 4. La détection : `src/smm/detection.py`

- **Résidu** = mesure − valeur attendue. 60 °C peut être normal à forte charge et anormal à faible charge.
- La valeur attendue vient d'une régression Ridge sur le courant au carré, filtré sur 2, 10 et 30 minutes.
- **Distance de Mahalanobis** : éloignement du nuage sain, en tenant compte des corrélations.
- **Seuil** : quantile 99,9 % du score sur d'autres machines saines.
- **Persistance** : l'alarme exige 60 s au-dessus du seuil.

*Exercice : passe le quantile à 0,99, relance l'évaluation avec `--split dev` et commente l'effet.*

### 5. L'évaluation : `src/smm/evaluate.py`

- Machines séparées : apprentissage, calibration, développement, test.
- La méthode a été choisie sur `dev`. Les chiffres publiés viennent de `test`.

## Questions d'entretien

**Pourquoi ne pas laisser l'IA arrêter le moteur ?**
Une protection doit être déterministe et vérifiable. Une fausse alarme de l'IA coûte une inspection ; un arrêt à tort coûte de la production.

**Pourquoi un arrêt d'urgence normalement fermé ?**
Si le fil est coupé, le signal tombe et la machine s'arrête. La panne du circuit va dans le sens de la sécurité.

**Pourquoi masquer la surintensité au démarrage ?**
Le courant d'appel est normal. Sans ce masque, chaque démarrage risquerait un défaut.

**Pourquoi l'Isolation Forest a-t-elle échoué ?**
Ses arbres ne découpent que la zone apprise. Au-delà, un point un peu ou très anormal reçoit presque le même score. Une distance continue d'augmenter.

**Ton modèle a-t-il des fausses alarmes ?**
Oui : 3 en 59,3 h saines, contre 0 pour les seuils fixes. En échange, il gagne environ 8 à 66 minutes selon la panne.

**Ces résultats tiendraient-ils sur un vrai moteur ?**
Pas tels quels. Mes variables correspondent bien à la physique du simulateur. Il faudrait enregistrer des semaines de marche saine, puis réentraîner et recalibrer.

**Pourquoi SQLite ?**
Un seul moteur à 1 mesure par seconde, sans serveur à installer. Pour une usine : InfluxDB, TimescaleDB ou PI System.

**Que manque-t-il pour la production ?**
Certificats et comptes OPC UA, réseau industriel séparé, historisation robuste, suivi de la dérive et validation par la maintenance.

## Ta contribution, à faire ensuite

1. Importer `FB_MotorControl.st` dans CODESYS (gratuit), corriger si besoin, simuler les états.
2. Activer le serveur OPC UA de CODESYS et y connecter le collecteur.
3. Filmer une démonstration de 2 minutes.
4. Mettre à jour la section « Limites » du README.
