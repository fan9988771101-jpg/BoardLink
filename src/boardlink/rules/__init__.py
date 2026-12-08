"""Deterministic pre-check rules for physical mating and electrical hard conflicts."""

from boardlink.rules.electrical import (
    check_electrical_mating,
    classify_uart_direction,
    extract_voltage_v,
    is_ground_net,
    is_power_rail,
)
from boardlink.rules.physical import check_physical_mating

__all__ = [
    "check_electrical_mating",
    "check_physical_mating",
    "classify_uart_direction",
    "extract_voltage_v",
    "is_ground_net",
    "is_power_rail",
]
