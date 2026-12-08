"""Deterministic pre-check rules for pitch, pin count, and power rails (Milestone M2)."""

from boardlink.rules.physical import check_physical_mating

__all__ = ["check_physical_mating"]
