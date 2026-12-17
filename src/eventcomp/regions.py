"""Federal state -> macro-region mapping (R5)."""

MACRO_REGIONS: dict[str, tuple[str, ...]] = {
    "North": ("Hamburg", "Schleswig-Holstein", "Bremen", "Lower Saxony", "Mecklenburg-Western Pomerania"),
    "East": ("Berlin", "Brandenburg", "Saxony", "Saxony-Anhalt", "Thuringia"),
    "West": ("North Rhine-Westphalia",),
    "Central": ("Hesse", "Rhineland-Palatinate", "Saarland"),
    "South": ("Bavaria", "Baden-Württemberg"),
}

_STATE_TO_REGION = {state: region for region, states in MACRO_REGIONS.items() for state in states}


def macro_region_of(federal_state: str) -> str:
    """Return the macro-region of a federal state. Raises KeyError for an unknown state."""
    return _STATE_TO_REGION[federal_state]
