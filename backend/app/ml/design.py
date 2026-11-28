"""Design matrix: canonical PatientFeatures -> numeric model columns.

The same code builds the matrix at training time and at scoring time, so there is no
train / serve skew. Every column belongs to exactly one driver key of
`contracts.DRIVER_FEATURES` (its "parent"), except the prior-utilisation total, whose
contribution is split exactly between its three parents (see `utilisation_shares`).

Internal to app.ml (not part of the cross-team interface).
"""
from __future__ import annotations

import math
from collections import Counter
from typing import Any, Final, Mapping, Sequence

import numpy as np

from app.common import codes
from app.contracts import DRIVER_FEATURES

DRIVER_KEYS: Final[tuple[str, ...]] = tuple(DRIVER_FEATURES)
DRIVER_INDEX: Final[dict[str, int]] = {key: i for i, key in enumerate(DRIVER_KEYS)}

OTHER: Final[str] = "__other__"
#: Column whose contribution is split between the three utilisation drivers.
UTILISATION_TOTAL_COLUMN: Final[str] = "prior_visits_total_log"
UTILISATION_PARENTS: Final[tuple[str, str, str]] = ("number_inpatient", "number_emergency", "number_outpatient")

#: Minimum number of training rows for a category value to get its own column.
MIN_COUNT: Final[dict[str, int]] = {
    "payer_code": 300,
    "medical_specialty": 300,
    "admission_type": 200,
    "admission_source": 200,
    "discharge_disposition": 150,
    "diag1_code": 350,
    "sec_code": 900,
    "oral_drug": 300,
}

_AGE_COLUMNS: Final[tuple[str, ...]] = ("<30", "[30-40)", "[40-50)", "[50-60)", "[60-70)", "[70-80)", "[80-90)", "[90-100)")
_INSULIN_LEVELS: Final[tuple[str, ...]] = ("No", "Steady", "Up", "Down")


def _age_column(age_band: str) -> str:
    return "<30" if age_band in ("[0-10)", "[10-20)", "[20-30)") else age_band


def diag_code3(code: str | None) -> str | None:
    """3-digit ICD-9 category: "250.02" -> "250", "V57.1" -> "V57", None -> None."""
    if not code:
        return None
    return code.split(".")[0]


def _diabetes_subtype(code: str | None) -> str | None:
    """Fourth digit of a 250.xx code (0 = no complication, 1 ketoacidosis, 4 renal, 6 neuro,
    7 circulatory, 8 other specified...). None for non-diabetes codes."""
    if not code or not code.startswith("250"):
        return None
    parts = code.split(".")
    if parts[0] != "250":
        return None
    return parts[1][0] if len(parts) > 1 and parts[1] else "0"


# --------------------------------------------------------------------------------------
# Fitting the vocabularies
# --------------------------------------------------------------------------------------

def fit_spec(features_list: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Learn category vocabularies from the TRAINING rows and lay out the columns.
    Returns a plain JSON-like dict (stored inside the model artifact)."""
    counters: dict[str, Counter[Any]] = {name: Counter() for name in MIN_COUNT}
    for f in features_list:
        counters["payer_code"][f["payer_code"]] += 1
        counters["medical_specialty"][f["medical_specialty"]] += 1
        counters["admission_type"][f["admission_type_id"]] += 1
        counters["admission_source"][f["admission_source_id"]] += 1
        counters["discharge_disposition"][f["discharge_disposition_id"]] += 1
        code = diag_code3(f["diag_1"])
        if code:
            counters["diag1_code"][code] += 1
        for code in {diag_code3(f["diag_2"]), diag_code3(f["diag_3"])} - {None}:
            counters["sec_code"][code] += 1
        for name in f["medications"]:
            if name != "insulin":
                counters["oral_drug"][name] += 1

    def keep(name: str) -> list[Any]:
        items = [value for value, count in counters[name].items() if count >= MIN_COUNT[name]]
        return sorted(items, key=lambda value: (-counters[name][value], str(value)))

    vocab = {name: keep(name) for name in MIN_COUNT}
    spec: dict[str, Any] = {"vocab": vocab}
    columns, parents = _layout(vocab)
    spec["columns"] = columns
    spec["parents"] = parents
    return spec


def _layout(vocab: Mapping[str, list[Any]]) -> tuple[list[str], list[str | None]]:
    columns: list[str] = []
    parents: list[str | None] = []

    def add(name: str, parent: str | None) -> None:
        columns.append(name)
        parents.append(parent)

    for key in ("time_in_hospital", "num_medications", "num_lab_procedures", "number_diagnoses"):
        add(f"{key}", key)
        add(f"{key}_log", key)
    add("num_medications_ge15", "num_medications")
    add("num_medications_ge25", "num_medications")
    add("time_in_hospital_ge7", "time_in_hospital")
    add("num_procedures", "num_procedures")
    add("num_procedures_none", "num_procedures")
    for key in UTILISATION_PARENTS:
        add(f"{key}_capped", key)
        add(f"{key}_log", key)
        add(f"{key}_any", key)
    add("number_inpatient_ge2", "number_inpatient")
    add(UTILISATION_TOTAL_COLUMN, None)

    for band in _AGE_COLUMNS:
        add(f"age={band}", "age_band")
    for value in ("Female", "Male"):
        add(f"gender={value}", "gender")
    for value in codes.RACES:
        add(f"race={value}", "race")
    for value in [*vocab["payer_code"], OTHER]:
        add(f"payer={value}", "payer_code")
    for value in [*vocab["admission_type"], OTHER]:
        add(f"admission_type={value}", "admission_type")
    for value in [*vocab["admission_source"], OTHER]:
        add(f"admission_source={value}", "admission_source")
    for value in [*vocab["medical_specialty"], OTHER]:
        add(f"specialty={value}", "medical_specialty")
    for value in [*vocab["discharge_disposition"], OTHER]:
        add(f"disposition={value}", "discharge_disposition")

    for group in codes.DIAGNOSIS_GROUPS:
        add(f"diag1_group={group}", "primary_diagnosis")
    for code in vocab["diag1_code"]:
        add(f"diag1_code={code}", "primary_diagnosis")
    for digit in "0123456789":
        add(f"diag1_diabetes_subtype={digit}", "primary_diagnosis")

    for group in codes.DIAGNOSIS_GROUPS:
        add(f"sec_group={group}", "secondary_diagnoses")
    for code in vocab["sec_code"]:
        add(f"sec_code={code}", "secondary_diagnoses")
    add("sec_missing_count", "secondary_diagnoses")
    add("sec_diabetes_complicated", "secondary_diagnoses")

    for value in codes.A1C_RESULTS:
        add(f"a1c={value}", "a1c_result")
    for value in codes.GLUCOSE_RESULTS:
        add(f"glucose={value}", "max_glu_serum")

    for value in _INSULIN_LEVELS:
        add(f"insulin={value}", "insulin")
    add("oral_count", "oral_diabetes_meds")
    add("oral_changed_count", "oral_diabetes_meds")
    for name in vocab["oral_drug"]:
        add(f"oral={name}", "oral_diabetes_meds")
    add("med_change", "med_change")
    add("diabetes_med", "diabetes_med")
    return columns, parents


# --------------------------------------------------------------------------------------
# Transform
# --------------------------------------------------------------------------------------

class Encoder:
    """Fast row encoder built from a spec (pure Python loop filling a numpy array)."""

    def __init__(self, spec: Mapping[str, Any]):
        self.spec = spec
        self.columns: list[str] = list(spec["columns"])
        self.parents: list[str | None] = list(spec["parents"])
        self.n_columns = len(self.columns)
        self._col = {name: i for i, name in enumerate(self.columns)}
        vocab = spec["vocab"]

        def table(prefix: str, values: Sequence[Any]) -> tuple[dict[Any, int], int]:
            return ({value: self._col[f"{prefix}={value}"] for value in values}, self._col[f"{prefix}={OTHER}"])

        self._payer, self._payer_other = table("payer", vocab["payer_code"])
        self._adm_type, self._adm_type_other = table("admission_type", vocab["admission_type"])
        self._adm_source, self._adm_source_other = table("admission_source", vocab["admission_source"])
        self._specialty, self._specialty_other = table("specialty", vocab["medical_specialty"])
        self._disposition, self._disposition_other = table("disposition", vocab["discharge_disposition"])
        self._age = {band: self._col[f"age={band}"] for band in _AGE_COLUMNS}
        self._gender = {value: self._col[f"gender={value}"] for value in ("Female", "Male")}
        self._race = {value: self._col[f"race={value}"] for value in codes.RACES}
        self._d1_group = {g: self._col[f"diag1_group={g}"] for g in codes.DIAGNOSIS_GROUPS}
        self._d1_code = {c: self._col[f"diag1_code={c}"] for c in vocab["diag1_code"]}
        self._d1_sub = {d: self._col[f"diag1_diabetes_subtype={d}"] for d in "0123456789"}
        self._sec_group = {g: self._col[f"sec_group={g}"] for g in codes.DIAGNOSIS_GROUPS}
        self._sec_code = {c: self._col[f"sec_code={c}"] for c in vocab["sec_code"]}
        self._a1c = {v: self._col[f"a1c={v}"] for v in codes.A1C_RESULTS}
        self._glucose = {v: self._col[f"glucose={v}"] for v in codes.GLUCOSE_RESULTS}
        self._insulin = {v: self._col[f"insulin={v}"] for v in _INSULIN_LEVELS}
        self._oral = {name: self._col[f"oral={name}"] for name in vocab["oral_drug"]}
        self.total_index = self._col[UTILISATION_TOTAL_COLUMN]

        #: (n_columns, n_driver_keys) 0/1 matrix mapping columns to their parent driver key.
        self.group_matrix = np.zeros((self.n_columns, len(DRIVER_KEYS)), dtype=np.float64)
        for i, parent in enumerate(self.parents):
            if parent is not None:
                self.group_matrix[i, DRIVER_INDEX[parent]] = 1.0

    def transform(self, features_list: Sequence[Mapping[str, Any]]) -> np.ndarray:
        n = len(features_list)
        X = np.zeros((n, self.n_columns), dtype=np.float64)
        c = self._col
        log1p = math.log1p
        i_los, i_los_log, i_los7 = c["time_in_hospital"], c["time_in_hospital_log"], c["time_in_hospital_ge7"]
        i_med, i_med_log = c["num_medications"], c["num_medications_log"]
        i_med15, i_med25 = c["num_medications_ge15"], c["num_medications_ge25"]
        i_lab, i_lab_log = c["num_lab_procedures"], c["num_lab_procedures_log"]
        i_ndx, i_ndx_log = c["number_diagnoses"], c["number_diagnoses_log"]
        i_proc, i_proc_none = c["num_procedures"], c["num_procedures_none"]
        util = [(key, c[f"{key}_capped"], c[f"{key}_log"], c[f"{key}_any"]) for key in UTILISATION_PARENTS]
        i_inp2, i_total = c["number_inpatient_ge2"], self.total_index
        i_sec_missing, i_sec_dm = c["sec_missing_count"], c["sec_diabetes_complicated"]
        i_oral_n, i_oral_chg = c["oral_count"], c["oral_changed_count"]
        i_change, i_dmed = c["med_change"], c["diabetes_med"]
        group_of = codes.diagnosis_group

        for r, f in enumerate(features_list):
            row = X[r]
            v = f["time_in_hospital"]
            row[i_los] = v
            row[i_los_log] = log1p(v)
            if v >= 7:
                row[i_los7] = 1.0
            v = f["num_medications"]
            row[i_med] = v
            row[i_med_log] = log1p(v)
            if v >= 15:
                row[i_med15] = 1.0
            if v >= 25:
                row[i_med25] = 1.0
            v = f["num_lab_procedures"]
            row[i_lab] = v
            row[i_lab_log] = log1p(v)
            v = f["number_diagnoses"]
            row[i_ndx] = v
            row[i_ndx_log] = log1p(v)
            v = f["num_procedures"]
            row[i_proc] = v
            if v == 0:
                row[i_proc_none] = 1.0
            total = 0
            for key, i_cap, i_log, i_any in util:
                v = f[key]
                total += v
                row[i_cap] = v if v < 10 else 10
                row[i_log] = log1p(v)
                if v > 0:
                    row[i_any] = 1.0
            if f["number_inpatient"] >= 2:
                row[i_inp2] = 1.0
            row[i_total] = log1p(total)

            row[self._age[_age_column(f["age_band"])]] = 1.0
            j = self._gender.get(f["gender"])
            if j is not None:
                row[j] = 1.0
            row[self._race[f["race"]]] = 1.0
            row[self._payer.get(f["payer_code"], self._payer_other)] = 1.0
            row[self._adm_type.get(f["admission_type_id"], self._adm_type_other)] = 1.0
            row[self._adm_source.get(f["admission_source_id"], self._adm_source_other)] = 1.0
            row[self._specialty.get(f["medical_specialty"], self._specialty_other)] = 1.0
            row[self._disposition.get(f["discharge_disposition_id"], self._disposition_other)] = 1.0

            d1 = f["diag_1"]
            row[self._d1_group[group_of(d1)]] = 1.0
            if d1:
                j = self._d1_code.get(diag_code3(d1))
                if j is not None:
                    row[j] = 1.0
                sub = _diabetes_subtype(d1)
                if sub is not None:
                    row[self._d1_sub[sub]] = 1.0

            missing = 0
            complicated = 0.0
            for d in (f["diag_2"], f["diag_3"]):
                if not d:
                    missing += 1
                    continue
                row[self._sec_group[group_of(d)]] = 1.0
                j = self._sec_code.get(diag_code3(d))
                if j is not None:
                    row[j] = 1.0
                sub = _diabetes_subtype(d)
                if sub is not None and sub != "0":
                    complicated = 1.0
            row[i_sec_missing] = missing
            row[i_sec_dm] = complicated

            row[self._a1c[f["a1c_result"]]] = 1.0
            row[self._glucose[f["max_glu_serum"]]] = 1.0

            meds = f["medications"]
            row[self._insulin[meds.get("insulin", "No")]] = 1.0
            oral_n = 0
            oral_changed = 0
            for name, status in meds.items():
                if name == "insulin":
                    continue
                oral_n += 1
                if status != "Steady":
                    oral_changed += 1
                j = self._oral.get(name)
                if j is not None:
                    row[j] = 1.0
            row[i_oral_n] = oral_n
            row[i_oral_chg] = oral_changed
            if f["med_change"]:
                row[i_change] = 1.0
            if f["diabetes_med"]:
                row[i_dmed] = 1.0
        return X


def utilisation_counts(features_list: Sequence[Mapping[str, Any]]) -> np.ndarray:
    """(n, 3) array of inpatient / emergency / outpatient counts."""
    return np.array(
        [[f["number_inpatient"], f["number_emergency"], f["number_outpatient"]] for f in features_list],
        dtype=np.float64,
    ).reshape(-1, 3)


def utilisation_shares(counts: np.ndarray) -> np.ndarray:
    """Exact Shapley split of g(a, b, c) = log1p(a + b + c) between its three arguments,
    relative to (0, 0, 0). Rows sum to log1p(a + b + c), so the contribution of the
    total column can be attributed to the three utilisation drivers without any residual.
    """
    a, b, c = counts[:, 0], counts[:, 1], counts[:, 2]
    f = np.log1p

    def share(x: np.ndarray, y: np.ndarray, z: np.ndarray) -> np.ndarray:
        return (f(x) / 3.0
                + (f(x + y) - f(y)) / 6.0
                + (f(x + z) - f(z)) / 6.0
                + (f(x + y + z) - f(y + z)) / 3.0)

    return np.column_stack([share(a, b, c), share(b, a, c), share(c, a, b)])
