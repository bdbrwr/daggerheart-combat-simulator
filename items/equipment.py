"""Resolve character-sheet equipment objects without changing the catalogue."""

from collections.abc import Callable
from dataclasses import replace

from content.aoe import band_named
from content.damage_types import damage_type_named
from content.names import canonical
from items.catalogue import TRAITS, Armor, Weapon
from items.registry import find_armor, find_weapon

_ARMOR_FIELDS = frozenset({"tier", "features"})
_WEAPON_FIELDS = _ARMOR_FIELDS | {
    "trait", "damage_die", "damage_modifier", "damage_type", "range", "burden",
}
_BURDENS = {canonical(name): name for name in ("One-Handed", "Two-Handed")}


def _reject_unknown(data: dict, allowed: frozenset) -> None:
    if unknown := sorted(data.keys() - allowed):
        raise ValueError(f"unknown key(s): {', '.join(unknown)}")


def _text(value, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty string")
    return value


def _override_value(field: str, value):
    if field == "features":
        if not isinstance(value, list):
            raise ValueError("features must be a list of feature names")
        return tuple(_text(name, "features entry") for name in value)

    if field == "damage_modifier":
        if type(value) is not int:
            raise ValueError("damage_modifier must be an integer")
        return value

    if field in {"tier", "damage_die"}:
        if type(value) is not int or value < 1:
            raise ValueError(f"{field} must be a positive integer")
        return value

    name = _text(value, field)
    if field == "range":
        return band_named(name).value
    if field == "damage_type":
        damage_type_named(name)
        return name.strip().lower()
    if field == "burden":
        if burden := _BURDENS.get(canonical(name)):
            return burden
        raise ValueError(f"burden must be One-Handed or Two-Handed, not {value!r}")

    trait = canonical(name)
    if trait not in TRAITS:
        raise ValueError(f"trait must be one of {', '.join(sorted(TRAITS))}, not {value!r}")
    return trait


def _object_fields(data: dict, allowed: frozenset) -> tuple[str, dict]:
    _reject_unknown(data, frozenset({"name", "overrides"}))
    name = _text(data.get("name"), "name")
    overrides = data.get("overrides")
    if not isinstance(overrides, dict):
        raise ValueError("overrides must be an object")
    _reject_unknown(overrides, allowed)
    changes = {}
    for field, value in overrides.items():
        try:
            changes[field] = _override_value(field, value)
        except ValueError as error:
            raise ValueError(f"invalid {field}: {error}") from None
    return name, changes


def _sheet_item[Item: (Armor, Weapon)](
    value, source: str, allowed: frozenset, lookup: Callable[[str], Item | None],
) -> str | Item | None:
    if isinstance(value, str) or value is None:
        return value
    if not isinstance(value, dict):
        raise ValueError(f"{source}: expected an item name, null, or an equipment object")
    try:
        name, changes = _object_fields(value, allowed)
        item = lookup(name)
        if item is None:
            raise ValueError(f"No item named {name!r} is catalogued.")
        return replace(item, **changes)
    except KeyError as error:
        raise ValueError(f"{source}: {error.args[0]}") from None
    except ValueError as error:
        raise ValueError(f"{source}: {error}") from None


def sheet_weapon(value, source: str) -> str | Weapon | None:
    """Keep legacy names lazy; validate and resolve object-form weapons eagerly."""
    return _sheet_item(value, source, _WEAPON_FIELDS, find_weapon)


def sheet_armor(value, source: str) -> str | Armor | None:
    """Keep the legacy armor-name fallback, but require a base for an override."""
    return _sheet_item(value, source, _ARMOR_FIELDS, find_armor)
