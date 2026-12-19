"""Factory templates for the tested recipes."""

from collections.abc import Callable

from .candidate import moonfire, rejuvenation
from .compatibility import Recipe
from .paladin import judgement_icon, seal_icon

RECIPES: dict[Recipe, Callable[[], str]] = {
    "druid": rejuvenation,
    "seal": seal_icon,
    "moonfire": moonfire,
    "judgement": judgement_icon,
}
