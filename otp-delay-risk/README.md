# Modèle de prédiction du risque de retard OTP — rôle Business Analyst

Ce module illustre le rôle de **Business Analyst du modèle de prédiction du
risque de retard ('OTP')** décrit dans le poste : gestion de la backlog du
modèle avec les business owners et la Data Science, maintien en conditions
opérationnelles, support aux services utilisateurs via un dashboard de
monitoring, et référent du risque retard au sein de la compagnie.

> ⚠️ **Données 100 % synthétiques.** Aucune donnée réelle Air France n'est
> utilisée. Ce module a une vocation de démonstration (portfolio).

## Structure

```
otp-delay-risk/
├── data/
│   └── generate_synthetic_data.py   # génère un dataset de vols simulé
├── model/
│   ├── model_utils.py               # feature engineering partagé
│   └── train_model.py               # entraînement + export des métriques de monitoring
├── backlog/
│   ├── backlog_modele_otp.csv       # backlog produit du modèle
│   └── README.md                    # process de gestion de la backlog
└── dashboard/
    ├── dashboard_template.html      # template du dashboard (charts en SVG/JS natif)
    ├── build_dashboard.py           # assemble le dashboard final à partir des données
    └── otp_monitoring_dashboard.html  # dashboard généré, ouvrable directement dans un navigateur
```

## Pipeline de bout en bout

```bash
cd otp-delay-risk

# 1. Génère le dataset synthétique de vols
python data/generate_synthetic_data.py --n-flights 20000 --seed 42 \
    --out data/flights_synthetic.csv

# 2. Entraîne le modèle et exporte les données de monitoring
cd model
python train_model.py --data ../data/flights_synthetic.csv
cd ..

# 3. Génère le dashboard de monitoring (HTML autonome)
cd dashboard
python build_dashboard.py
# -> ouvrir otp_monitoring_dashboard.html dans un navigateur
```

## Choix de modélisation

- **Cible** : `otp_breach_15min` — le vol dépasse-t-il 15 minutes de retard au
  départ (définition standard de l'indicateur OTP15) ?
- **Horizon J−1** : seuls le programme et le calendrier déjà connus sont utilisés (hub, destination, type d'appareil et de courrier, heure et calendrier, temps minimum requis). Les retards constatés, météo observée, équipage et handling sont exclus pour éviter les informations futures.
- **Split temporel** : entraînement sur le passé, validation sur les 3 semaines précédant le test, test sur les 6 dernières semaines. Le seuil maximise le rappel sous un budget illustratif de 20 % de vols alertés sur validation; le modèle et le seuil restent ensuite figés.
- **Modèle** : Gradient Boosting Classifier (scikit-learn), avec encodage
  one-hot des variables catégorielles (hub, destination, type de courrier,
  type d'appareil).
- **Suivi hebdomadaire** : uniquement les observations du test hors échantillon, avec AUC, précision, rappel, taux de rupture observé et taux d'alertes. La capacité fixée sur validation peut être dépassée en test en cas de dérive.

## Dashboard de monitoring

Le dashboard (`dashboard/otp_monitoring_dashboard.html`) est un fichier HTML
autonome (pas de serveur ni de dépendance externe) qui présente :

- les indicateurs clés du modèle sur la dernière fenêtre de test (AUC,
  précision, rappel, F1),
- le suivi hebdomadaire du taux de rupture OTP réel vs prédit,
- le suivi hebdomadaire de l'AUC (proxy de dérive du modèle),
- la matrice de confusion,
- le risque moyen par hub et par type de courrier, et le top 10 des
  destinations à risque,
- les facteurs contributeurs au risque (importance des variables),
- un aperçu de la backlog du modèle.

Les deux designs (local et GitHub Pages) sont régénérés depuis le même JSON.

### Résultat de démonstration reproductible

Pour 20 000 vols synthétiques (graine 42), la baseline stricte à J−1 donne AUC 0,567, précision 18,9 %, rappel 52,2 %, F1 0,277 et Brier 0,137. Le budget d'alertes est de 19,1 % sur validation mais monte à 45,3 % en test. Cela montre une faible capacité de classement et une dérive du volume d'alertes : le modèle n'est **pas prêt pour la production**. Les prochaines étapes seraient des variables réellement disponibles à J−1, une validation sur données réelles et un seuil défini avec les coûts et capacités métier.

Le dashboard local s'ouvre hors ligne.
