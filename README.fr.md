# Smart Motor Monitoring

**Maintenance prédictive pour petites usines : quelle machine réparer en premier, et combien coûte l'attente ?**

[English version](README.md) · [Guide de compréhension](docs/GUIDE_FR.md)

![Vue de l'atelier](assets/dashboard.png)

## Le problème

Les petites usines réparent souvent leurs moteurs après l'arrêt. Les seuils fixes alertent tard, et un score d'anomalie seul ne dit pas au technicien quoi faire.

Ce projet couvre toute la chaîne, de l'automate à la réparation :

1. **Détecter** une dérive avant les seuils de l'automate.
2. **Expliquer** la cause probable et l'action à mener.
3. **Prioriser** selon l'urgence et le coût évitable.
4. **Apprendre du terrain :** chaque alerte finit « réparée » ou « fausse alerte », et seules les réparations confirmées comptent comme économies.

## Résultats

**Banc d'essai réel** ([SKAB](https://github.com/waico/SKAB), moteur et pompe, 34 expériences)

| Méthode | F1 | Fausses alarmes | Anomalies manquées |
|---|---|---|---|
| **Ce projet** | **0,83** | 21,8 % | 16,3 % |
| Meilleur F1 du classement public | 0,78 | 13,6 % / 39,7 % | 28,0 % / 14,1 % |
| Seuils à 3 écarts-types | 0,76 | 62,8 % | 5,2 % |

Réglages choisis sur 16 expériences. Sur les 18 autres, F1 = **0,80**.

**Atelier simulé** (40 essais avec panne, 59,3 h saines)

| Délai médian | Roulement | Refroidissement | Surcharge | Déséquilibre | Fausses alarmes |
|---|---|---|---|---|---|
| Seuils fixes | 33,4 min | 53,4 min | 54,7 min | 73,8 min | 0 |
| **Ce projet** | **10,8 min** | **22,3 min** | 54,6 min | **7,2 min** | 0 |

- Cause correcte dans **38 cas sur 40**.
- Aucun gain sur la surcharge.
- Temps restant : indicatif, erreur médiane de 21 minutes.

## Lancer le projet

```bash
git clone https://github.com/atef-hadef/smart-motor-monitoring.git
cd smart-motor-monitoring
python -m venv .venv
.venv\Scripts\activate          # Windows. Linux/macOS : source .venv/bin/activate
pip install -e ".[dev]"
python -m smm.demo
```

Les six moteurs démarrent seuls. La première alerte arrive après 3 à 4 minutes.

## Limites

- L'atelier et ses coûts sont simulés.
- Sur le banc réel, le taux de fausses alarmes reste trop élevé pour un usage direct.
- Le bloc Structured Text n'a **pas encore** été exécuté dans CODESYS ou TIA Portal.
- OPC UA sans authentification ni chiffrement : usage local uniquement.
- L'arrêt d'urgence logiciel est une démonstration.

Licence MIT.
