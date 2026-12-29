# Guide de compréhension

Objectif : pouvoir expliquer ce projet seul, sans notes. Compte 5 à 7 séances d'une heure.

## L'idée en 30 secondes

« Un automate protège un moteur avec des seuils fixes : il réagit quand c'est déjà grave. J'ajoute un détecteur qui apprend le comportement sain et compare chaque mesure à ce qu'elle devrait être pour la charge actuelle. Il alerte plus tôt, propose une cause et classe les réparations selon l'urgence et le coût. L'automate garde seul le pouvoir d'arrêter la machine. »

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
- Chaque variable est un **nœud** avec un identifiant et un type, par exemple `P101.Speed`.
- `Time` sert aussi de **battement de cœur** : s'il se fige, le collecteur considère la liaison perdue.

*Exercice : connecte UaExpert (gratuit) à `opc.tcp://127.0.0.1:4840/smm` et écris `P101.CmdStop`.*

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

### 6. Du score à la décision : `src/smm/diagnosis.py` et `src/smm/collector.py`

- **Cause probable** : le résidu le plus éloigné de la normale désigne la panne. Vibration → roulement, température → refroidissement.
- **Temps restant** : droite ajustée sur les 15 dernières minutes, prolongée jusqu'au seuil d'arrêt.
- **Priorité** : 1 si moins d'une heure, 2 si moins de 4 heures, 3 sinon. À priorité égale, le coût évitable décide.
- **Coût évitable** = marge perdue par heure × heures gagnées + écart entre réparation urgente et planifiée.

*Exercice : calcule à la main le coût évitable du compresseur avec `config/plant.toml`. Tu dois trouver 10 200 TND.*

### 7. Les données réelles : `src/smm/skab.py`

- SKAB vient d'un vrai moteur et d'une vraie pompe.
- **F1** combine deux erreurs : fausses alarmes et anomalies manquées.
- Le modèle apprend sur les 400 premières secondes, puis il est jugé sur la suite.
- Les réglages viennent du groupe `valve1`. Le score honnête est donc celui des autres groupes : 0,80.

*Exercice : change `SMOOTHING` de 20 à 5 et observe F1 sur `valve1`.*

## Questions d'entretien

**Quel problème résous-tu ?**
Une petite équipe de maintenance ne peut pas tout inspecter. Je lui dis quelle machine regarder en premier, pourquoi, et ce qu'elle risque à attendre.

**As-tu testé sur des données réelles ?**
Oui, sur SKAB : F1 de 0,83 au total et 0,80 hors réglage, contre 0,78 pour le meilleur du classement public. Mais 22 % de fausses alarmes : il faudrait plus de données saines avant un usage réel.

**Es-tu meilleur que les réseaux de neurones du classement ?**
En F1, sur ce jeu de données, oui. Conv-AE garde moins de fausses alarmes. Et je n'ai pas réexécuté leurs modèles, je cite leurs chiffres publiés.

**Où ton détecteur n'apporte-t-il rien ?**
Sur la surcharge. Un courant élevé peut être une charge normale, donc un seuil fixe fait aussi bien.

**Comment calcules-tu les économies ?**
Seulement sur les réparations confirmées par un technicien avant la panne. Les coûts de la démo sont fictifs.

**Pourquoi ne pas laisser l'IA arrêter le moteur ?**
Une protection doit être déterministe et vérifiable. Une fausse alarme de l'IA coûte une inspection ; un arrêt à tort coûte de la production.

**Pourquoi un arrêt d'urgence normalement fermé ?**
Si le fil est coupé, le signal tombe et la machine s'arrête. La panne du circuit va dans le sens de la sécurité.

**Pourquoi masquer la surintensité au démarrage ?**
Le courant d'appel est normal. Sans ce masque, chaque démarrage risquerait un défaut.

**Pourquoi l'Isolation Forest a-t-elle échoué ?**
Ses arbres ne découpent que la zone apprise. Au-delà, un point un peu ou très anormal reçoit presque le même score. Une distance continue d'augmenter.

**Ton modèle a-t-il des fausses alarmes ?**
Sur l'atelier simulé, aucune en 59,3 h, mais une sur le jeu de développement. Sur le banc réel, environ 22 % du temps normal est signalé à tort. C'est le premier point à améliorer.

**Ces résultats tiendraient-ils sur un vrai moteur ?**
Pas tels quels. Mes variables correspondent bien à la physique du simulateur. Il faudrait enregistrer des semaines de marche saine, puis réentraîner et recalibrer.

**Pourquoi SQLite ?**
Six moteurs à une mesure par seconde, sans serveur à installer. Pour une usine : InfluxDB, TimescaleDB ou PI System.

**Que manque-t-il pour la production ?**
Certificats et comptes OPC UA, réseau industriel séparé, historisation robuste, suivi de la dérive et validation par la maintenance.

## Ta contribution, à faire ensuite

1. Importer `FB_MotorControl.st` dans CODESYS (gratuit), corriger si besoin, simuler les états.
2. Activer le serveur OPC UA de CODESYS et y connecter le collecteur.
3. Publier la démo en ligne sur Streamlit Community Cloud (fichier `streamlit_app.py`).
4. Filmer une démonstration de 2 minutes.
5. Montrer l'outil à un technicien de maintenance et noter ses remarques.
6. Mettre à jour la section « Limites » du README.
