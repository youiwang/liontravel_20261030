"""Configuration constants and interim business-rule policies for Part A ETL."""

from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
PART_A_DIR = REPO_ROOT / "part_a"
DATASET_DIR = REPO_ROOT / "candidate_package" / "dataset"
SQL_DIR = PART_A_DIR / "sql"
OUTPUT_DIR = PART_A_DIR / "output"
DEFAULT_DB_PATH = OUTPUT_DIR / "warehouse.db"

# Ordered order batch definitions (base -> day1 -> day2 -> day3)
ORDER_BATCHES: list[tuple[str, str]] = [
    ("base", "orders_base.csv"),
    ("day1", "orders_incremental_day1.csv"),
    ("day2", "orders_incremental_day2.csv"),
    ("day3", "orders_incremental_day3.csv"),
]

# Deterministic member level ranking (used for same-date conflict tie-breaker)
MEMBER_LEVEL_RANK: dict[str, int] = {
    "一般": 1,
    "銀卡": 2,
    "金卡": 3,
    "白金": 4,
}

# Currency standardization mapping
CURRENCY_ALIAS_MAP: dict[str, str] = {
    "NTD": "TWD",
}

# Valid statuses & terminal statuses
VALID_ORDER_STATUSES = {"created", "paid", "completed", "cancelled"}
TERMINAL_ORDER_STATUSES = {"cancelled"}

# Date dimension boundaries (covers fx_rates 2026-04-28 .. departure_date 2026-10-30 with margin)
DIM_DATE_START = "2026-01-01"
DIM_DATE_END = "2026-12-31"
SCD2_END_OF_TIME = "9999-12-31"

# Anomaly thresholds
PRICE_RATIO_OUTLIER_THRESHOLD = 10.0          # Normal range: [0.82, 1.27]; 1000x outliers: [863, 1241]
ORPHAN_AMOUNT_TWD_SANITY_LIMIT = 10_000_000.0 # Fallback cap when product base_price_twd is unknown
BIRTH_DATE_SENTINEL = "1900-01-01"
CITY_SENTINEL = "N/A"
COUPON_SENTINEL = -1.0


@dataclass(frozen=True)
class PipelinePolicy:
    """Interim policy flags for items marked '待業務確認' (pending business confirmation)."""

    quarantine_amount_anomalies: bool = True
    block_cancelled_to_paid: bool = True
    conflict_member_level_strategy: str = "highest"  # "highest" or "lowest"
    carry_forward_city_on_na_regression: bool = True


DEFAULT_POLICY = PipelinePolicy()
