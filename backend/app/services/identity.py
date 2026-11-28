"""Synthetic patient identities (names, contacts, exact age, language, social screening flags).

The dataset is de-identified, so everything here is invented, deterministically, from a numeric
key (the dataset's patient_nbr for seeded patients). Nothing in this module is a model input.
"""
from __future__ import annotations

import random
import re
from typing import Any

_FIRST: dict[str, dict[str, tuple[str, ...]]] = {
    "en": {
        "Female": ("Mary", "Linda", "Susan", "Karen", "Nancy", "Helen", "Ruth", "Grace", "Emily", "Sarah", "Alice",
                   "Joyce", "Diane", "Martha", "Gloria", "Denise", "Rachel", "Olivia", "Hannah", "Naomi"),
        "Male": ("James", "Robert", "John", "Michael", "William", "David", "Richard", "Thomas", "Charles", "George",
                 "Kenneth", "Paul", "Mark", "Steven", "Edward", "Brian", "Walter", "Henry", "Samuel", "Peter"),
    },
    "hi": {
        "Female": ("Sunita", "Rekha", "Pooja", "Anjali", "Kiran", "Meena", "Neha", "Suman", "Geeta", "Shalini"),
        "Male": ("Rajesh", "Amit", "Sanjay", "Vijay", "Manoj", "Rakesh", "Anil", "Deepak", "Suresh", "Ashok"),
    },
    "mr": {
        "Female": ("Asha", "Vaishali", "Smita", "Sneha", "Manisha", "Shubhangi", "Madhuri", "Ujwala"),
        "Male": ("Sachin", "Nitin", "Prakash", "Mahesh", "Ganesh", "Vinayak", "Sandeep", "Hemant"),
    },
    "ta": {
        "Female": ("Lakshmi", "Meenakshi", "Revathi", "Kavitha", "Priya", "Saranya", "Vasantha", "Bhavani"),
        "Male": ("Murugan", "Karthik", "Senthil", "Ramesh", "Arun", "Prabhu", "Ganesan", "Selvam"),
    },
    "te": {
        "Female": ("Padma", "Swathi", "Sirisha", "Lavanya", "Anusha", "Jyothi", "Sravani", "Madhavi"),
        "Male": ("Venkatesh", "Srinivas", "Ravi", "Naresh", "Kiran", "Prasad", "Chandra", "Harish"),
    },
    "bn": {
        "Female": ("Mousumi", "Rina", "Sharmila", "Tanusree", "Debjani", "Sutapa", "Mita", "Ananya"),
        "Male": ("Subrata", "Debasish", "Arindam", "Sourav", "Partha", "Tapan", "Kaushik", "Anirban"),
    },
    "es": {
        "Female": ("Maria", "Carmen", "Rosa", "Ana", "Lucia", "Elena", "Isabel", "Teresa", "Gabriela", "Patricia"),
        "Male": ("Jose", "Luis", "Carlos", "Juan", "Miguel", "Pedro", "Jorge", "Rafael", "Manuel", "Antonio"),
    },
}
_LAST: dict[str, tuple[str, ...]] = {
    "en": ("Johnson", "Williams", "Brown", "Jones", "Miller", "Davis", "Wilson", "Anderson", "Taylor", "Moore",
           "Jackson", "Martin", "Thompson", "White", "Harris", "Clark", "Lewis", "Robinson", "Walker", "Young",
           "Allen", "King", "Wright", "Scott", "Green", "Baker", "Adams", "Nelson", "Carter", "Mitchell"),
    "hi": ("Sharma", "Verma", "Gupta", "Singh", "Yadav", "Mishra", "Tiwari", "Agarwal", "Chauhan", "Pandey"),
    "mr": ("Kulkarni", "Patil", "Deshpande", "Joshi", "Pawar", "Shinde", "Jadhav", "Gokhale", "Bhosale", "Kale"),
    "ta": ("Subramanian", "Krishnan", "Raman", "Natarajan", "Iyer", "Pillai", "Rajan", "Sundaram"),
    "te": ("Reddy", "Rao", "Naidu", "Chowdary", "Varma", "Goud", "Raju", "Sastry"),
    "bn": ("Banerjee", "Chatterjee", "Mukherjee", "Das", "Ghosh", "Sen", "Bose", "Roy"),
    "es": ("Garcia", "Rodriguez", "Martinez", "Hernandez", "Lopez", "Gonzalez", "Perez", "Sanchez", "Ramirez", "Torres"),
}
#: Preferred-language mix of the synthetic population (weights sum to 100).
_LANGUAGE_WEIGHTS: tuple[tuple[str, int], ...] = (
    ("en", 44), ("hi", 18), ("mr", 11), ("ta", 7), ("te", 7), ("bn", 6), ("es", 7),
)


def _slug(text: str) -> str:
    return re.sub(r"[^a-z]", "", text.lower()) or "patient"


def synthesize(key: int, gender: str, age_band: str, race: str = "Unknown") -> dict[str, Any]:
    """Deterministic synthetic identity for one patient."""
    rng = random.Random(int(key) * 2654435761 % (2 ** 32))
    if race == "Hispanic" and rng.random() < 0.6:
        language = "es"
    else:
        languages, weights = zip(*_LANGUAGE_WEIGHTS)
        language = rng.choices(languages, weights=weights, k=1)[0]
    name_gender = gender if gender in ("Female", "Male") else rng.choice(("Female", "Male"))
    first = rng.choice(_FIRST[language][name_gender])
    last = rng.choice(_LAST[language])
    try:
        low = int(age_band.strip("[)").split("-")[0])
    except (ValueError, IndexError):
        low = 60
    age = low + rng.randint(0, 9)
    return {
        "first_name": first, "last_name": last, "age": age, "preferred_language": language,
        "phone": f"+91 9{rng.randint(0, 9)}{rng.randint(100, 999)} {rng.randint(10000, 99999)}",
        "email": f"{_slug(first)}.{_slug(last)}{rng.randint(10, 99)}@example.org",
        "lives_alone": rng.random() < (0.34 if age >= 70 else 0.16),
        "has_caregiver": rng.random() < 0.66,
        "transport_barrier": rng.random() < 0.14,
    }
