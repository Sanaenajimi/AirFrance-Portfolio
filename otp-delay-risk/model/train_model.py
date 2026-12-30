"""
Entraînement et monitoring du modèle de prédiction du risque de retard OTP
============================================================================
Ce script illustre le rôle de Business Analyst du modèle OTP :
- entraînement d'un modèle de classification (risque de rupture OTP >15 min)
- évaluation / MCO (suivi de performance dans le temps, proxy de dérive)
- export des artefacts consommés par le dashboard de monitoring (JSON)

Usage:
    python train_model.py --data ../data/flights_synthetic.csv
"""

import argparse
import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import GradientBoostingClassifier
from sklearn.metrics import (
    roc_auc_score, precision_score, recall_score, f1_score,
    confusion_matrix, brier_score_loss,
)
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder

from model_utils import (
    FEATURE_COLUMNS, CATEGORICAL_COLUMNS, TARGET_COLUMN,
    load_dataset, build_features,
)


def build_pipeline() -> tuple[Pipeline, list[str]]:
    numeric_cols = [c for c in FEATURE_COLUMNS if c not in CATEGORICAL_COLUMNS]
    preproc = ColumnTransformer(
        transformers=[
            ("cat", OneHotEncoder(handle_unknown="ignore"), CATEGORICAL_COLUMNS),
        ],
        remainder="passthrough",
    )
    model = GradientBoostingClassifier(
        n_estimators=200, max_depth=3, learning_rate=0.08, random_state=42,
    )
    return Pipeline([("preproc", preproc), ("model", model)]), numeric_cols


def weekly_monitoring(df: pd.DataFrame, y_true_col: str, y_pred_proba: np.ndarray, threshold: float) -> list:
    """Suivi hebdomadaire hors échantillon, sur la période de test uniquement."""
    tmp = df[["scheduled_departure"]].copy()
    tmp["y_true"] = df[y_true_col].values
    tmp["y_proba"] = y_pred_proba
    tmp["week"] = tmp["scheduled_departure"].dt.to_period("W").apply(lambda p: p.start_time.date().isoformat())

    records = []
    for week, g in tmp.groupby("week"):
        if g["y_true"].nunique() < 2:
            auc = None
        else:
            auc = round(float(roc_auc_score(g["y_true"], g["y_proba"])), 3)
        records.append({
            "week": week,
            "n_flights": int(len(g)),
            "otp_breach_rate_actual": round(float(g["y_true"].mean()), 3),
            "otp_breach_rate_predicted": round(float((g["y_proba"] >= threshold).mean()), 3),
            "precision": round(float(precision_score(g["y_true"], g["y_proba"] >= threshold, zero_division=0)), 3),
            "recall": round(float(recall_score(g["y_true"], g["y_proba"] >= threshold, zero_division=0)), 3),
            "model_auc": auc,
        })
    return sorted(records, key=lambda r: r["week"])


def make_dashboard_payload(df: pd.DataFrame):
    """Fit, select the threshold on past validation data and evaluate on untouched test data."""
    df = build_features(df)
    df = df.sort_values("scheduled_departure").reset_index(drop=True)

    # Split temporel : les 6 dernières semaines simulent une fenêtre de
    # monitoring "en production" plutôt qu'un split aléatoire.
    cutoff = df["scheduled_departure"].max() - pd.Timedelta(weeks=6)
    train_df = df[df["scheduled_departure"] < cutoff]
    test_df = df[df["scheduled_departure"] >= cutoff]

    # Validation temporelle, séparée du test : budget indicatif de 20 % de vols alertés.
    validation_cutoff = cutoff - pd.Timedelta(weeks=3)
    fit_df = train_df[train_df["scheduled_departure"] < validation_cutoff]
    validation_df = train_df[train_df["scheduled_departure"] >= validation_cutoff]
    if min(len(fit_df), len(validation_df), len(test_df)) == 0:
        raise ValueError("Le dataset doit couvrir au moins 9 semaines.")
    for name, part in (("entrainement", fit_df), ("validation", validation_df), ("test", test_df)):
        if part[TARGET_COLUMN].nunique() < 2:
            raise ValueError(f"{name}: les deux classes OTP sont nécessaires.")
    pipeline, _ = build_pipeline()
    pipeline.fit(fit_df[FEATURE_COLUMNS], fit_df[TARGET_COLUMN])
    validation_proba = pipeline.predict_proba(validation_df[FEATURE_COLUMNS])[:, 1]
    # Le seuil est choisi dans le passé, sous une contrainte de capacité
    # (hypothèse de démonstration). On maximise le rappel sous ce budget.
    thresholds = np.unique(np.r_[validation_proba, 1.0])
    feasible = [float(t) for t in thresholds if (validation_proba >= t).mean() <= 0.20]
    threshold = float(max(
        feasible,
        key=lambda t: (
            recall_score(validation_df[TARGET_COLUMN], validation_proba >= t, zero_division=0),
            precision_score(validation_df[TARGET_COLUMN], validation_proba >= t, zero_division=0),
        ),
    ))
    validation_alert_rate = float((validation_proba >= threshold).mean())
    # Conserver le modèle calibré sur validation, sans ré-entraînement qui
    # changerait l'échelle des scores après sélection du seuil.
    proba_test = pipeline.predict_proba(test_df[FEATURE_COLUMNS])[:, 1]
    pred_test = (proba_test >= threshold).astype(int)
    y_test = test_df[TARGET_COLUMN].values

    metrics = {
        "auc": round(float(roc_auc_score(y_test, proba_test)), 3),
        "precision": round(float(precision_score(y_test, pred_test, zero_division=0)), 3),
        "recall": round(float(recall_score(y_test, pred_test, zero_division=0)), 3),
        "f1": round(float(f1_score(y_test, pred_test, zero_division=0)), 3),
        "brier_score": round(float(brier_score_loss(y_test, proba_test)), 3),
        "threshold": threshold,
        "threshold_selection": "Max validation recall under 20% alert budget",
        "validation_alert_rate": round(validation_alert_rate, 3),
        "test_alert_rate": round(float(pred_test.mean()), 3),
        "n_validation": int(len(validation_df)),
        "n_train": int(len(fit_df)),
        "n_test": int(len(test_df)),
        "test_period_start": test_df["scheduled_departure"].min().date().isoformat(),
        "test_period_end": test_df["scheduled_departure"].max().date().isoformat(),
    }

    cm = confusion_matrix(y_test, pred_test).tolist()

    # Feature importance (agrégée par variable d'origine, en repliant le one-hot)
    ohe_cols = pipeline.named_steps["preproc"].named_transformers_["cat"].get_feature_names_out(CATEGORICAL_COLUMNS)
    numeric_cols = [c for c in FEATURE_COLUMNS if c not in CATEGORICAL_COLUMNS]
    all_cols = list(ohe_cols) + numeric_cols
    importances = pipeline.named_steps["model"].feature_importances_
    imp_df = pd.DataFrame({"feature": all_cols, "importance": importances})

    def base_feature(f):
        for c in CATEGORICAL_COLUMNS:
            if f.startswith(c + "_"):
                return c
        return f

    imp_df["base_feature"] = imp_df["feature"].apply(base_feature)
    top_features = (
        imp_df.groupby("base_feature")["importance"].sum()
        .sort_values(ascending=False).head(10)
    )

    # Risque de retard par hub / haul type (sur l'ensemble du dataset test)
    test_df = test_df.copy()
    test_df["risk_score"] = proba_test
    risk_by_hub = (
        test_df.groupby("hub")["risk_score"].mean().round(3).to_dict()
    )
    risk_by_haul = (
        test_df.groupby("haul_type")["risk_score"].mean().round(3).to_dict()
    )
    risk_by_destination = (
        test_df.groupby("destination")["risk_score"].mean()
        .sort_values(ascending=False).head(10).round(3).to_dict()
    )

    weekly = weekly_monitoring(test_df, TARGET_COLUMN, proba_test, threshold)
    risk_by_hub_and_haul = [
        {"hub": hub, "haul_type": haul, "risk_score": round(float(g["risk_score"].mean()), 3)}
        for (hub, haul), g in test_df.groupby(["hub", "haul_type"])
    ]
    n_by_destination = test_df.groupby("destination").size().astype(int).to_dict()

    dashboard_payload = {
        "generated_at": pd.Timestamp.now(tz="UTC").isoformat(),
        "metrics": metrics,
        "confusion_matrix": {
            "labels": ["OTP respecté (<=15min)", "Rupture OTP (>15min)"],
            "matrix": cm,
        },
        "top_features": [{"feature": k, "importance": round(float(v), 3)} for k, v in top_features.items()],
        "risk_by_hub": risk_by_hub,
        "risk_by_haul_type": risk_by_haul,
        "risk_by_hub_and_haul": risk_by_hub_and_haul,
        "n_by_destination": n_by_destination,
        "risk_by_destination_top10": risk_by_destination,
        "weekly_monitoring": weekly,
        "overall_otp_breach_rate": round(float(df[TARGET_COLUMN].mean()), 3),
        "test_otp_breach_rate": round(float(test_df[TARGET_COLUMN].mean()), 3),
        "prediction_horizon": "J-1; schedule and calendar features only",
        "n_flights_total": int(len(df)),
    }

    return dashboard_payload, pipeline


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=str, default="../data/flights_synthetic.csv")
    parser.add_argument("--model-out", type=str, default="otp_model.joblib")
    parser.add_argument("--dashboard-out", type=str, default="../dashboard/otp_dashboard_data.json")
    args = parser.parse_args()

    df = load_dataset(args.data)
    dashboard_payload, pipeline = make_dashboard_payload(df)
    metrics = dashboard_payload['metrics']
    Path(args.dashboard_out).parent.mkdir(parents=True, exist_ok=True)
    with open(args.dashboard_out, "w", encoding="utf-8") as f:
        json.dump(dashboard_payload, f, ensure_ascii=False, indent=2)

    joblib.dump(pipeline, args.model_out)

    print("Modèle entraîné.")
    print(json.dumps(metrics, indent=2, ensure_ascii=False))
    print(f"Modèle sauvegardé -> {args.model_out}")
    print(f"Données dashboard exportées -> {args.dashboard_out}")


if __name__ == "__main__":
    main()
