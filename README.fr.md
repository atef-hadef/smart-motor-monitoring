# Smart Motor Monitoring

**De l'automate au machine learning : un contrôleur virtuel pilote un moteur électrique, publie ses données en OPC UA, et un détecteur signale les pannes avant l'arrêt par l'automate.**

[English version](README.md) · [Guide de compréhension](docs/GUIDE_FR.md)

![Supervision avec alerte précoce](assets/dashboard.png)

> Toutes les données sont **simulées**. Aucun moteur ni automate physique n'a été utilisé.

## Fonctionnement

1. Un modèle de moteur 7,5 kW simule vitesse, courant, température et vibration, avec 4 pannes possibles.
2. Un automate virtuel gère le cycle de marche et les protections. La même logique existe en Structured Text.
3. Un serveur OPC UA expose les mesures et les commandes.
4. Un collecteur lit les données, calcule un score d'anomalie et remplit une base SQLite.
5. Une supervision Streamlit affiche l'état, les tendances et les alarmes, et envoie les commandes.

## Résultats

40 essais avec panne et 59,3 h de marche saine, sur des machines simulées jamais vues.

| Méthode | Pannes détectées | Fausses alarmes |
|---|---|---|
| Seuils fixes | 40/40 | 0 |
| Isolation Forest, signaux bruts | 7/40 | 0 |
| Isolation Forest, résidus | 25/40 | 1 |
| **Distance de Mahalanobis, résidus** | **40/40** | **3** |

Délai médian de détection, seuils fixes puis détecteur retenu : roulement 32,4 → 9,1 min ; refroidissement 45,4 → 22,2 min ; surcharge 50,9 → 42,8 min ; déséquilibre de phases 76,8 → 11,0 min.

Le détecteur alerte plus tôt, mais avec quelques fausses alarmes. Il a aussi alerté avant le début de la panne dans 4 des 40 essais.

## Lancer le projet

```bash
git clone https://github.com/atef-hadef/smart-motor-monitoring.git
cd smart-motor-monitoring
python -m venv .venv
.venv\Scripts\activate          # Windows. Linux/macOS : source .venv/bin/activate
pip install -e ".[dev]"
python -m smm.demo
```

Clique sur **Start**, attends environ 30 s, puis injecte une panne.

## Limites

- Un vrai moteur donnerait des performances plus faibles, à mesurer.
- Le bloc Structured Text est vérifié par un analyseur, mais n'a **pas encore** été exécuté dans CODESYS ou TIA Portal.
- Le serveur OPC UA n'a ni authentification ni chiffrement : usage local uniquement.
- L'arrêt d'urgence logiciel est une démonstration. Un vrai est câblé et certifié.

Licence MIT.
