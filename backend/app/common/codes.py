"""Shared clinical code tables and pure helper functions.

FROZEN, architect-owned. Imported by ML, backend core and AI. Pure Python (stdlib only),
no I/O, no imports from other app packages. Do not change behaviour without updating
docs/ARCHITECTURE.md section 5 (departments) and docs/INTERNAL_INTERFACES.md.
"""
from __future__ import annotations

from typing import Final

# --------------------------------------------------------------------------------------
# Dataset ID mappings (from backend/data/raw/IDS_mapping.csv, cleaned labels)
# --------------------------------------------------------------------------------------

ADMISSION_TYPES: Final[dict[int, str]] = {
    1: "Emergency",
    2: "Urgent",
    3: "Elective",
    4: "Newborn",
    5: "Not available",
    6: "Not available",
    7: "Trauma center",
    8: "Not mapped",
}

DISCHARGE_DISPOSITIONS: Final[dict[int, str]] = {
    1: "Discharged to home",
    2: "Transferred to another short-term hospital",
    3: "Transferred to skilled nursing facility (SNF)",
    4: "Transferred to intermediate care facility (ICF)",
    5: "Transferred to another inpatient care institution",
    6: "Home with home health service",
    7: "Left against medical advice (AMA)",
    8: "Home under care of home IV provider",
    9: "Admitted as an inpatient to this hospital",
    10: "Neonate transferred for neonatal aftercare",
    11: "Expired",
    12: "Still patient / expected to return for outpatient services",
    13: "Hospice - home",
    14: "Hospice - medical facility",
    15: "Transferred within institution to swing bed",
    16: "Referred to another institution for outpatient services",
    17: "Referred to this institution for outpatient services",
    18: "Not available",
    19: "Expired at home (hospice)",
    20: "Expired in a medical facility (hospice)",
    21: "Expired, place unknown (hospice)",
    22: "Transferred to rehabilitation facility",
    23: "Transferred to long-term care hospital",
    24: "Transferred to Medicaid-certified nursing facility",
    25: "Not mapped",
    26: "Unknown / invalid",
    27: "Transferred to federal health care facility",
    28: "Transferred to psychiatric hospital",
    29: "Transferred to critical access hospital",
    30: "Transferred to other health care institution",
}

ADMISSION_SOURCES: Final[dict[int, str]] = {
    1: "Physician referral",
    2: "Clinic referral",
    3: "HMO referral",
    4: "Transfer from a hospital",
    5: "Transfer from a skilled nursing facility (SNF)",
    6: "Transfer from another health care facility",
    7: "Emergency room",
    8: "Court / law enforcement",
    9: "Not available",
    10: "Transfer from critical access hospital",
    11: "Normal delivery",
    12: "Premature delivery",
    13: "Sick baby",
    14: "Extramural birth",
    15: "Not available",
    17: "Not available",
    18: "Transfer from another home health agency",
    19: "Readmission to same home health agency",
    20: "Not mapped",
    21: "Unknown / invalid",
    22: "Transfer from hospital inpatient (same facility, separate claim)",
    23: "Born inside this hospital",
    24: "Born outside this hospital",
    25: "Transfer from ambulatory surgery center",
    26: "Transfer from hospice",
}

#: Encounters with these dispositions cannot be readmitted (death / hospice). They are
#: excluded from model training and from the seeded active cohort.
EXCLUDED_DISCHARGE_DISPOSITIONS: Final[frozenset[int]] = frozenset({11, 13, 14, 19, 20, 21})

#: Dispositions that mean the patient goes home without a facility looking after them.
HOME_DISPOSITIONS: Final[frozenset[int]] = frozenset({1, 6, 8})

PAYER_CODES: Final[dict[str, str]] = {
    "MC": "Medicare",
    "MD": "Medicaid",
    "HM": "HMO",
    "UN": "Uninsured",
    "BC": "Blue Cross / Blue Shield",
    "SP": "Self-pay",
    "CP": "Private (commercial)",
    "SI": "Supplemental insurance",
    "DM": "Dual Medicare/Medicaid",
    "CM": "Champus / military",
    "CH": "CHAMPVA",
    "PO": "Point of service",
    "WC": "Workers compensation",
    "OT": "Other",
    "OG": "Other government",
    "MP": "Managed care (private)",
    "FR": "Free care",
    "Unknown": "Unknown",
}

RACES: Final[tuple[str, ...]] = ("Caucasian", "AfricanAmerican", "Hispanic", "Asian", "Other", "Unknown")
GENDERS: Final[tuple[str, ...]] = ("Female", "Male", "Unknown")
AGE_BANDS: Final[tuple[str, ...]] = (
    "[0-10)", "[10-20)", "[20-30)", "[30-40)", "[40-50)",
    "[50-60)", "[60-70)", "[70-80)", "[80-90)", "[90-100)",
)
GLUCOSE_RESULTS: Final[tuple[str, ...]] = ("NotMeasured", "Norm", ">200", ">300")
A1C_RESULTS: Final[tuple[str, ...]] = ("NotMeasured", "Norm", ">7", ">8")
MED_STATUSES: Final[tuple[str, ...]] = ("No", "Steady", "Up", "Down")

# --------------------------------------------------------------------------------------
# Diabetes medications (the 23 drug columns of the dataset, exact column names)
# --------------------------------------------------------------------------------------

MEDICATION_CLASSES: Final[dict[str, str]] = {
    "metformin": "Biguanide",
    "repaglinide": "Meglitinide",
    "nateglinide": "Meglitinide",
    "chlorpropamide": "Sulfonylurea",
    "glimepiride": "Sulfonylurea",
    "acetohexamide": "Sulfonylurea",
    "glipizide": "Sulfonylurea",
    "glyburide": "Sulfonylurea",
    "tolbutamide": "Sulfonylurea",
    "pioglitazone": "Thiazolidinedione",
    "rosiglitazone": "Thiazolidinedione",
    "acarbose": "Alpha-glucosidase inhibitor",
    "miglitol": "Alpha-glucosidase inhibitor",
    "troglitazone": "Thiazolidinedione",
    "tolazamide": "Sulfonylurea",
    "examide": "Loop diuretic",
    "citoglipton": "DPP-4 inhibitor",
    "insulin": "Insulin",
    "glyburide-metformin": "Sulfonylurea + biguanide",
    "glipizide-metformin": "Sulfonylurea + biguanide",
    "glimepiride-pioglitazone": "Sulfonylurea + thiazolidinedione",
    "metformin-rosiglitazone": "Biguanide + thiazolidinedione",
    "metformin-pioglitazone": "Biguanide + thiazolidinedione",
}
MEDICATION_NAMES: Final[tuple[str, ...]] = tuple(MEDICATION_CLASSES)

# --------------------------------------------------------------------------------------
# ICD-9 diagnosis groups
# --------------------------------------------------------------------------------------

DIAGNOSIS_GROUPS: Final[tuple[str, ...]] = (
    "Circulatory", "Respiratory", "Digestive", "Diabetes", "Injury", "Musculoskeletal",
    "Genitourinary", "Neoplasms", "Endocrine/Metabolic", "Nervous", "Mental", "Infectious",
    "Skin", "Pregnancy", "Blood", "Symptoms", "Supplementary", "Other", "Unknown",
)

# (low, high inclusive, group) over the integer part of a numeric ICD-9 code.
_ICD9_RANGES: Final[tuple[tuple[int, int, str], ...]] = (
    (1, 139, "Infectious"),
    (140, 239, "Neoplasms"),
    (240, 249, "Endocrine/Metabolic"),
    (250, 250, "Diabetes"),
    (251, 279, "Endocrine/Metabolic"),
    (280, 289, "Blood"),
    (290, 319, "Mental"),
    (320, 389, "Nervous"),
    (390, 459, "Circulatory"),
    (460, 519, "Respiratory"),
    (520, 579, "Digestive"),
    (580, 629, "Genitourinary"),
    (630, 679, "Pregnancy"),
    (680, 709, "Skin"),
    (710, 739, "Musculoskeletal"),
    (740, 759, "Other"),          # congenital anomalies
    (760, 779, "Other"),          # perinatal conditions
    (780, 784, "Symptoms"),
    (785, 785, "Circulatory"),    # symptoms involving cardiovascular system
    (786, 786, "Respiratory"),    # symptoms involving respiratory system / chest
    (787, 787, "Digestive"),      # symptoms involving digestive system
    (788, 788, "Genitourinary"),  # symptoms involving urinary system
    (789, 799, "Symptoms"),
    (800, 999, "Injury"),
)


def diagnosis_group(code: str | None) -> str:
    """Map an ICD-9 code as found in the dataset ("428", "250.83", "V57", "E885", "?")
    to one of DIAGNOSIS_GROUPS.

    >>> diagnosis_group("428"), diagnosis_group("250.83"), diagnosis_group("V57"), diagnosis_group("?")
    ('Circulatory', 'Diabetes', 'Supplementary', 'Unknown')
    """
    if code is None:
        return "Unknown"
    text = str(code).strip().upper()
    if text in ("", "?", "NAN", "NONE"):
        return "Unknown"
    if text[0] in ("V", "E"):
        return "Supplementary"
    try:
        whole = int(float(text))
    except ValueError:
        return "Unknown"
    for low, high, group in _ICD9_RANGES:
        if low <= whole <= high:
            return group
    return "Other"


#: Short plain-English descriptions for the most frequent ICD-9 3-digit categories in the
#: dataset (covers the large majority of diag_1..3 values). Fallback: the group name.
ICD9_DESCRIPTIONS: Final[dict[str, str]] = {
    "8": "Intestinal infection",
    "38": "Septicemia (blood infection)",
    "112": "Candidiasis (yeast infection)",
    "153": "Colon cancer",
    "162": "Lung cancer",
    "174": "Breast cancer",
    "185": "Prostate cancer",
    "197": "Secondary cancer of respiratory/digestive system",
    "198": "Secondary cancer of other sites",
    "244": "Hypothyroidism",
    "250": "Diabetes mellitus",
    "272": "High cholesterol / lipid disorder",
    "276": "Fluid, electrolyte or acid-base disorder",
    "278": "Obesity",
    "280": "Iron deficiency anemia",
    "285": "Anemia",
    "287": "Low platelets / purpura",
    "295": "Schizophrenia",
    "296": "Mood disorder (bipolar / major depression)",
    "303": "Alcohol dependence",
    "305": "Substance use (non-dependent)",
    "311": "Depression",
    "331": "Degenerative brain disease (incl. Alzheimer's)",
    "357": "Neuropathy",
    "401": "High blood pressure (hypertension)",
    "402": "Hypertensive heart disease",
    "403": "Hypertensive chronic kidney disease",
    "404": "Hypertensive heart and kidney disease",
    "410": "Heart attack (acute myocardial infarction)",
    "411": "Unstable angina / acute coronary syndrome",
    "412": "Old heart attack",
    "413": "Angina",
    "414": "Coronary artery disease",
    "415": "Pulmonary embolism / acute pulmonary heart disease",
    "416": "Chronic pulmonary heart disease",
    "424": "Heart valve disease",
    "425": "Cardiomyopathy",
    "426": "Heart conduction disorder",
    "427": "Heart rhythm disorder (incl. atrial fibrillation)",
    "428": "Heart failure",
    "433": "Narrowing of arteries to the brain",
    "434": "Stroke (cerebral artery occlusion)",
    "435": "Transient ischemic attack (mini-stroke)",
    "436": "Stroke, unspecified",
    "438": "Late effects of stroke",
    "440": "Atherosclerosis / peripheral artery disease",
    "443": "Peripheral vascular disease",
    "453": "Venous thrombosis (blood clot)",
    "458": "Low blood pressure",
    "466": "Acute bronchitis",
    "481": "Pneumococcal pneumonia",
    "482": "Bacterial pneumonia",
    "486": "Pneumonia",
    "491": "Chronic bronchitis (COPD)",
    "492": "Emphysema (COPD)",
    "493": "Asthma",
    "496": "Chronic obstructive pulmonary disease (COPD)",
    "507": "Aspiration pneumonia",
    "511": "Pleural effusion (fluid around the lung)",
    "518": "Respiratory failure / other lung disease",
    "530": "Esophagus disorder (incl. reflux)",
    "531": "Stomach ulcer",
    "535": "Gastritis",
    "536": "Stomach function disorder (incl. gastroparesis)",
    "537": "Other stomach / duodenum disorder",
    "550": "Inguinal hernia",
    "553": "Abdominal hernia",
    "558": "Non-infectious gastroenteritis / colitis",
    "560": "Bowel obstruction",
    "562": "Diverticular disease",
    "569": "Other intestinal disorder",
    "571": "Chronic liver disease / cirrhosis",
    "574": "Gallstones",
    "575": "Gallbladder disorder",
    "577": "Pancreas disease (incl. pancreatitis)",
    "578": "Gastrointestinal bleeding",
    "584": "Acute kidney failure",
    "585": "Chronic kidney disease",
    "586": "Kidney failure, unspecified",
    "590": "Kidney infection",
    "593": "Other kidney / ureter disorder",
    "596": "Bladder disorder",
    "599": "Urinary tract infection / other urinary disorder",
    "600": "Enlarged prostate",
    "648": "Other conditions complicating pregnancy (incl. diabetes)",
    "681": "Cellulitis of finger or toe",
    "682": "Cellulitis / skin abscess",
    "707": "Chronic skin ulcer (incl. pressure ulcer)",
    "715": "Osteoarthritis",
    "721": "Spondylosis (spinal arthritis)",
    "722": "Intervertebral disc disorder",
    "724": "Back disorder",
    "730": "Bone infection (osteomyelitis)",
    "733": "Osteoporosis / other bone disorder",
    "780": "General symptoms (fever, fainting, dizziness, altered consciousness)",
    "784": "Head and neck symptoms",
    "785": "Cardiovascular symptoms (incl. gangrene, shock)",
    "786": "Chest pain / respiratory symptoms",
    "787": "Digestive symptoms (nausea, vomiting, swallowing problems)",
    "788": "Urinary symptoms",
    "789": "Abdominal pain / other abdominal symptoms",
    "790": "Abnormal blood test findings",
    "799": "Other ill-defined conditions",
    "805": "Spine fracture",
    "807": "Rib / sternum fracture",
    "808": "Pelvis fracture",
    "812": "Upper arm fracture",
    "820": "Hip fracture",
    "821": "Thigh bone fracture",
    "823": "Lower leg fracture",
    "824": "Ankle fracture",
    "852": "Bleeding around the brain after injury",
    "996": "Complication of a device, implant or graft",
    "997": "Complication after surgery affecting a body system",
    "998": "Other complication of a procedure (incl. wound infection)",
    "999": "Complication of medical care",
    "V43": "Organ or tissue replaced (e.g. joint, valve)",
    "V45": "Other post-procedural state (e.g. dialysis, pacemaker)",
    "V53": "Fitting / adjustment of a device",
    "V54": "Orthopedic aftercare",
    "V55": "Attention to artificial opening (ostomy)",
    "V56": "Dialysis encounter",
    "V57": "Rehabilitation care",
    "V58": "Aftercare / long-term medication use (incl. chemotherapy, insulin)",
    "V85": "Body mass index recorded",
}


def icd9_description(code: str | None) -> str:
    """Human-readable description of an ICD-9 code; falls back to the diagnosis group.

    >>> icd9_description("428"), icd9_description("250.83"), icd9_description("999.9x"), icd9_description(None)
    ('Heart failure', 'Diabetes mellitus', 'Unknown diagnosis', 'Unknown diagnosis')
    """
    group = diagnosis_group(code)
    if group == "Unknown":
        return "Unknown diagnosis"
    text = str(code).strip().upper()
    key = text.split(".")[0].lstrip("0") or "0"
    if key in ICD9_DESCRIPTIONS:
        return ICD9_DESCRIPTIONS[key]
    return {
        "Supplementary": "Supplementary factor (history, aftercare or external cause)",
        "Other": "Other condition",
        "Symptoms": "Symptoms and ill-defined conditions",
    }.get(group, f"{group} condition")


# --------------------------------------------------------------------------------------
# Departments (docs/ARCHITECTURE.md section 5)
# --------------------------------------------------------------------------------------

DEPARTMENTS: Final[tuple[str, ...]] = (
    "Cardiology",
    "Pulmonology",
    "Endocrinology",
    "Nephrology & Urology",
    "Gastroenterology",
    "Neurology",
    "Orthopedics",
    "General Surgery",
    "Oncology",
    "Psychiatry",
    "Obstetrics & Gynecology",
    "Internal Medicine",
)

#: Synthetic staffed-bed counts per department (demo assumption used by capacity planning).
DEPARTMENT_BEDS: Final[dict[str, int]] = {
    "Cardiology": 64,
    "Pulmonology": 36,
    "Endocrinology": 24,
    "Nephrology & Urology": 28,
    "Gastroenterology": 30,
    "Neurology": 26,
    "Orthopedics": 40,
    "General Surgery": 44,
    "Oncology": 22,
    "Psychiatry": 18,
    "Obstetrics & Gynecology": 16,
    "Internal Medicine": 72,
}

#: medical_specialty values (exact dataset strings) that identify a department directly.
#: Rule 1 of derive_department. Matching is exact first, then by the listed prefixes.
_SPECIALTY_EXACT: Final[dict[str, str]] = {
    "Cardiology": "Cardiology",
    "Cardiology-Pediatric": "Cardiology",
    "Surgery-Cardiovascular": "Cardiology",
    "Surgery-Cardiovascular/Thoracic": "Cardiology",
    "Surgery-Thoracic": "Cardiology",
    "Surgery-Vascular": "Cardiology",
    "Pulmonology": "Pulmonology",
    "Pediatrics-Pulmonology": "Pulmonology",
    "Endocrinology": "Endocrinology",
    "Endocrinology-Metabolism": "Endocrinology",
    "Pediatrics-Endocrinology": "Endocrinology",
    "Nephrology": "Nephrology & Urology",
    "Urology": "Nephrology & Urology",
    "Gastroenterology": "Gastroenterology",
    "Proctology": "Gastroenterology",
    "Surgery-Colon&Rectal": "Gastroenterology",
    "Neurology": "Neurology",
    "Neurophysiology": "Neurology",
    "Pediatrics-Neurology": "Neurology",
    "Surgery-Neuro": "Neurology",
    "Orthopedics": "Orthopedics",
    "Orthopedics-Reconstructive": "Orthopedics",
    "SportsMedicine": "Orthopedics",
    "Podiatry": "Orthopedics",
    "Rheumatology": "Orthopedics",
    "PhysicalMedicineandRehabilitation": "Orthopedics",
    "Surgery-General": "General Surgery",
    "Surgeon": "General Surgery",
    "SurgicalSpecialty": "General Surgery",
    "Surgery-Plastic": "General Surgery",
    "Surgery-PlasticwithinHeadandNeck": "General Surgery",
    "Surgery-Maxillofacial": "General Surgery",
    "Surgery-Pediatric": "General Surgery",
    "Otolaryngology": "General Surgery",
    "Oncology": "Oncology",
    "Hematology": "Oncology",
    "Hematology/Oncology": "Oncology",
    "Pediatrics-Hematology-Oncology": "Oncology",
    "Obsterics&Gynecology-GynecologicOnco": "Oncology",
    "Psychiatry": "Psychiatry",
    "Psychiatry-Addictive": "Psychiatry",
    "Psychiatry-Child/Adolescent": "Psychiatry",
    "Psychology": "Psychiatry",
    "Gynecology": "Obstetrics & Gynecology",
    "Obstetrics": "Obstetrics & Gynecology",
    "ObstetricsandGynecology": "Obstetrics & Gynecology",
    "Perinatology": "Obstetrics & Gynecology",
}

#: Rule 2: for generalist / unknown specialties the primary diagnosis group routes the patient.
_DIAG_GROUP_DEPARTMENT: Final[dict[str, str]] = {
    "Circulatory": "Cardiology",
    "Respiratory": "Pulmonology",
    "Diabetes": "Endocrinology",
    "Endocrine/Metabolic": "Endocrinology",
    "Genitourinary": "Nephrology & Urology",
    "Digestive": "Gastroenterology",
    "Nervous": "Neurology",
    "Musculoskeletal": "Orthopedics",
    "Injury": "Orthopedics",
    "Neoplasms": "Oncology",
    "Mental": "Psychiatry",
    "Pregnancy": "Obstetrics & Gynecology",
}


def derive_department(medical_specialty: str | None, diag_1: str | None) -> str:
    """Derive the hospital department of an encounter.

    Rule 1: a specific attending specialty wins (see _SPECIALTY_EXACT).
    Rule 2: otherwise (unknown "?", InternalMedicine, Family/GeneralPractice,
            Emergency/Trauma, Hospitalist, Pediatrics, Radiology, ...) route by the
            primary diagnosis group (see _DIAG_GROUP_DEPARTMENT).
    Rule 3: otherwise "Internal Medicine".

    >>> derive_department("Cardiology", "250.8"), derive_department("?", "428"), derive_department("InternalMedicine", "V57")
    ('Cardiology', 'Cardiology', 'Internal Medicine')
    """
    specialty = (medical_specialty or "").strip()
    if specialty in _SPECIALTY_EXACT:
        return _SPECIALTY_EXACT[specialty]
    return _DIAG_GROUP_DEPARTMENT.get(diagnosis_group(diag_1), "Internal Medicine")


def age_band_for(age: int) -> str:
    """>>> age_band_for(74), age_band_for(100)
    ('[70-80)', '[90-100)')
    """
    decade = max(0, min(9, int(age) // 10))
    return f"[{decade * 10}-{decade * 10 + 10})"


def age_band_midpoint(age_band: str) -> int:
    """>>> age_band_midpoint("[70-80)")
    75
    """
    low = int(age_band.strip("[)").split("-")[0])
    return low + 5
