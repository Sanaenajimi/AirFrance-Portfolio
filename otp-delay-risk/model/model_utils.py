"""Feature engineering pour un score illustratif à J−1, à partir du programme connu."""

import pandas as pd

# Ne pas inclure les mesures opérationnelles réalisées (météo observée, retard
# de rotation, handling, équipage, etc.) : elles ne sont pas connues à J−1.
FEATURE_COLUMNS = [
    "hub", "destination", "haul_type", "aircraft_type",
    "day_of_week", "month", "is_holiday_period", "scheduled_hour",
    "min_turnaround_required",
]
CATEGORICAL_COLUMNS = ["hub", "destination", "haul_type", "aircraft_type"]
TARGET_COLUMN = "otp_breach_15min"


def load_dataset(path: str) -> pd.DataFrame:
    return pd.read_csv(path, parse_dates=["scheduled_departure"])


def build_features(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    out["scheduled_hour"] = out["scheduled_departure"].dt.hour
    return out
