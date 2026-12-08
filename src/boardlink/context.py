"""Local subcircuit context extractor for cross-board semantic review."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import asdict, replace
from typing import Any

from boardlink.models import PinPair
from boardlink.parser.eprj3 import ComponentRecord, ParsedBoard
from boardlink.rules.electrical import extract_voltage_v, is_ground_net, is_power_rail

_RESISTOR_REF_RE = re.compile(r"^(?:R|RN)\d+$", re.IGNORECASE)
_CAPACITOR_REF_RE = re.compile(r"^C\d+$", re.IGNORECASE)
_INDUCTOR_REF_RE = re.compile(r"^(?:L|FB)\d+$", re.IGNORECASE)
_LED_REF_RE = re.compile(r"^LED\d+$", re.IGNORECASE)
_DIODE_REF_RE = re.compile(r"^(?:D|TVS|ESD|ZD)\d+$", re.IGNORECASE)
_FUSE_REF_RE = re.compile(r"^F\d+$", re.IGNORECASE)
_TRANSISTOR_REF_RE = re.compile(r"^Q\d+$", re.IGNORECASE)
_IC_REF_RE = re.compile(r"^(?:U|IC)\d+$", re.IGNORECASE)
_NON_IC_OTHER_REF_RE = re.compile(r"^(?:TP|MH|FID|SW|K|Y)\d+$", re.IGNORECASE)

_DISCRETE_PASSIVE_KINDS = frozenset(
    {"resistor", "capacitor", "inductor", "led", "diode", "fuse"}
)
_ACTIVE_KINDS = frozenset({"ic", "transistor"})

_POWER_PIN_TOKEN_RE = re.compile(
    r"^(?:[ADPV]?VDD[A-Z0-9]*|[ADPV]?VCC[A-Z0-9]*|[ADPV]?VSS[A-Z0-9]*|"
    r"[ADPMF]?GND[A-Z0-9]*|VBAT[0-9]*|VBUS[0-9]*|VIN[0-9]*|VOUT[0-9]*|"
    r"VSYS[0-9]*|VREF[A-Z0-9+-]*|VCCA|VCCB|VL|VH|VIO|VLOGIC|EP|EPAD|PWR)$"
)


def classify_component_kind(comp: ComponentRecord) -> str:
    """Classify a component into a normalized hardware kind."""
    if comp.is_connector:
        return "connector"

    ref = comp.refdes.strip()
    haystack = " ".join([comp.device_name, comp.footprint, *comp.tags]).lower()

    if _RESISTOR_REF_RE.match(ref) or "电阻" in haystack or "resistor" in haystack:
        return "resistor"
    if _CAPACITOR_REF_RE.match(ref) or "电容" in haystack or "capacitor" in haystack:
        return "capacitor"
    if (
        _INDUCTOR_REF_RE.match(ref)
        or "电感" in haystack
        or "磁珠" in haystack
        or "inductor" in haystack
        or "ferrite" in haystack
    ):
        return "inductor"
    if _LED_REF_RE.match(ref) or "发光二极管" in haystack or re.search(r"\bled\b", haystack):
        return "led"
    if (
        _DIODE_REF_RE.match(ref)
        or "二极管" in haystack
        or "diode" in haystack
        or "tvs" in haystack
        or "esd" in haystack
    ):
        return "diode"
    if _FUSE_REF_RE.match(ref) or "保险丝" in haystack or "fuse" in haystack:
        return "fuse"
    if _TRANSISTOR_REF_RE.match(ref):
        return "transistor"
    if _IC_REF_RE.match(ref) or (
        len(comp.pin_nets()) >= 3 and not _NON_IC_OTHER_REF_RE.match(ref)
    ):
        return "ic"
    return "other"


def _is_power_symbol_pin(pin_name: str, pin_type: str) -> bool:
    if "power" in pin_type.lower():
        return True
    if not pin_name:
        return False
    tokens = [t for t in re.split(r"[\s_/\-]+", pin_name.strip().upper()) if t]
    return any(_POWER_PIN_TOKEN_RE.match(t) for t in tokens)


def extract_component_power_rails(comp: ComponentRecord) -> tuple[list[str], list[float]]:
    """Extract `(power_rails, supply_voltages_v)` for an active component from its pins."""
    pin_nets = comp.pin_nets()
    if not pin_nets:
        return [], []

    rail_nets: set[str] = set()
    for pin_num, net_name in pin_nets.items():
        if not net_name:
            continue
        sym_pin = comp.symbol_pins.get(pin_num)
        pin_name = sym_pin.pin_name if sym_pin else ""
        pin_type = sym_pin.pin_type if sym_pin else ""
        if _is_power_symbol_pin(pin_name, pin_type):
            rail_nets.add(net_name)

    if not rail_nets:
        for net_name in pin_nets.values():
            if not net_name:
                continue
            if is_power_rail(net_name)[0] or is_ground_net(net_name):
                rail_nets.add(net_name)

    non_ground = sorted(n for n in rail_nets if not is_ground_net(n))
    ground = sorted(n for n in rail_nets if is_ground_net(n))
    power_rails = non_ground + ground

    voltages: set[float] = set()
    for net in non_ground:
        volt = extract_voltage_v(net)
        if volt is not None:
            voltages.add(volt)

    return power_rails, sorted(voltages)


def _trace_series_chain(
    board: ParsedBoard,
    start_net: str,
    start_refdes: str,
    *,
    max_hops: int = 3,
    visited_refs: frozenset[str] | None = None,
    visited_nets: frozenset[str] | None = None,
) -> tuple[list[dict[str, Any]], str | None]:
    """Follow intermediate nets behind a passive device to discover series loads/rails."""
    if not start_net:
        return [], None
    if is_power_rail(start_net)[0] or is_ground_net(start_net):
        return [], start_net

    refs_seen = set(visited_refs or ()) | {start_refdes}
    nets_seen = set(visited_nets or ()) | {start_net}

    endpoints = board.nets.get(start_net, [])
    if not endpoints or len(endpoints) > 4:
        return [], start_net

    chain: list[dict[str, Any]] = []
    terminated_net: str | None = None

    for ep in endpoints:
        if ep.refdes in refs_seen:
            continue
        peer_comp = board.components.get(ep.refdes)
        if peer_comp is None or peer_comp.is_connector:
            continue

        kind = classify_component_kind(peer_comp)
        pin_nets = peer_comp.pin_nets()
        other_nets = sorted(
            {
                n
                for pnum, n in pin_nets.items()
                if pnum != ep.pin_number and n
            }
        )
        entry: dict[str, Any] = {
            "designator": peer_comp.refdes,
            "kind": kind,
            "device_name": peer_comp.device_name,
            "value": peer_comp.value,
            "from_net": start_net,
            "pin_number": ep.pin_number,
            "pin_name": ep.pin_name,
            "other_pin_nets": other_nets,
        }
        if kind in _ACTIVE_KINDS:
            rails, volts = extract_component_power_rails(peer_comp)
            entry["power_rails"] = rails
            entry["supply_voltages_v"] = volts

        chain.append(entry)

        if kind in _DISCRETE_PASSIVE_KINDS and max_hops > 1 and other_nets:
            for nxt_net in other_nets:
                if is_power_rail(nxt_net)[0] or is_ground_net(nxt_net):
                    terminated_net = nxt_net
                    break
                if nxt_net not in nets_seen:
                    sub_chain, sub_term = _trace_series_chain(
                        board,
                        nxt_net,
                        peer_comp.refdes,
                        max_hops=max_hops - 1,
                        visited_refs=frozenset(refs_seen),
                        visited_nets=frozenset(nets_seen),
                    )
                    chain.extend(sub_chain)
                    if sub_term is not None:
                        terminated_net = sub_term
                    break
        elif other_nets:
            for nxt_net in other_nets:
                if is_power_rail(nxt_net)[0] or is_ground_net(nxt_net):
                    terminated_net = nxt_net
                    break

    if terminated_net is None and chain:
        last_others = chain[-1].get("other_pin_nets") or []
        if last_others:
            terminated_net = last_others[0]

    return chain, terminated_net


def _format_series_path(
    comp: ComponentRecord,
    chain: list[dict[str, Any]],
    terminated_net: str | None,
) -> str:
    label = comp.value or comp.device_name or comp.footprint
    parts = [f"{comp.refdes}({label})" if label else comp.refdes]
    for hop in chain:
        if hop.get("from_net"):
            parts.append(str(hop["from_net"]))
        hop_label = hop.get("value") or hop.get("device_name") or ""
        parts.append(
            f"{hop['designator']}({hop_label})" if hop_label else str(hop["designator"])
        )
    if terminated_net:
        parts.append(terminated_net)
    return " -> ".join(parts)


def extract_pin_subcircuit_context(
    board: ParsedBoard,
    refdes: str,
    pin_number: str,
    *,
    include_legacy_peers: bool = False,
) -> dict[str, Any]:
    """Extract rich deterministic local subcircuit context for one connector pin."""
    pin_str = str(pin_number)
    comp = board.get_component(refdes)
    matching_pads = [p for p in comp.pads if p.pin_number == pin_str]
    net_name = next((p.net_name for p in matching_pads if p.net_name), "")
    sym_pin = comp.symbol_pins.get(pin_str)

    net_is_power = bool(net_name) and (
        is_power_rail(net_name)[0] or is_ground_net(net_name)
    )

    connected_components: list[dict[str, Any]] = []
    passive_components: list[dict[str, Any]] = []
    pull_up_resistors: list[dict[str, Any]] = []
    pull_down_resistors: list[dict[str, Any]] = []
    series_paths: list[str] = []
    legacy_peers: list[dict[str, Any]] = []

    seen_endpoints: set[tuple[str, str]] = set()
    if net_name and net_name in board.nets:
        for ep in board.nets[net_name]:
            if ep.refdes == refdes and ep.pin_number == pin_str:
                continue
            dedup_key = (ep.refdes, ep.pin_number)
            if dedup_key in seen_endpoints:
                continue
            seen_endpoints.add(dedup_key)

            if include_legacy_peers:
                legacy_peers.append(asdict(ep))

            peer_comp = board.components.get(ep.refdes)
            if peer_comp is None or peer_comp.is_connector:
                continue

            kind = classify_component_kind(peer_comp)
            comp_entry: dict[str, Any] = {
                "designator": peer_comp.refdes,
                "device_name": peer_comp.device_name,
                "value": peer_comp.value,
                "footprint": peer_comp.footprint,
                "component_kind": kind,
                "pin_number": ep.pin_number,
                "pin_name": ep.pin_name,
                "pin_type": ep.pin_type,
            }

            if kind in _ACTIVE_KINDS:
                rails, volts = extract_component_power_rails(peer_comp)
                comp_entry["power_rails"] = rails
                comp_entry["supply_voltages_v"] = volts

            if kind in _DISCRETE_PASSIVE_KINDS:
                pin_nets = peer_comp.pin_nets()
                other_nets = sorted(
                    {
                        n
                        for pnum, n in pin_nets.items()
                        if pnum != ep.pin_number and n
                    }
                )
                comp_entry["other_pin_nets"] = other_nets

                role = "passive"
                series_chain: list[dict[str, Any]] = []
                terminated_net: str | None = other_nets[0] if other_nets else None

                if not net_is_power and other_nets:
                    has_pwr_other = any(is_power_rail(n)[0] for n in other_nets)
                    has_gnd_other = any(is_ground_net(n) for n in other_nets)
                    if kind == "resistor" and has_pwr_other:
                        role = "pull_up"
                        for p_net in other_nets:
                            is_pwr, volt = is_power_rail(p_net)
                            if is_pwr:
                                pull_up_resistors.append(
                                    {
                                        "designator": peer_comp.refdes,
                                        "device_name": peer_comp.device_name,
                                        "value": peer_comp.value,
                                        "to_net": p_net,
                                        "voltage_v": volt,
                                    }
                                )
                    elif kind == "resistor" and has_gnd_other:
                        role = "pull_down"
                        for g_net in other_nets:
                            if is_ground_net(g_net):
                                pull_down_resistors.append(
                                    {
                                        "designator": peer_comp.refdes,
                                        "device_name": peer_comp.device_name,
                                        "value": peer_comp.value,
                                        "to_net": g_net,
                                    }
                                )
                    elif has_pwr_other or has_gnd_other:
                        role = "shunt"
                    else:
                        role = "series"
                        series_chain, terminated_net = _trace_series_chain(
                            board,
                            other_nets[0],
                            peer_comp.refdes,
                            visited_refs=frozenset({refdes}),
                            visited_nets=frozenset({net_name}),
                        )
                        if series_chain:
                            series_paths.append(
                                _format_series_path(peer_comp, series_chain, terminated_net)
                            )

                passive_components.append(
                    {
                        "designator": peer_comp.refdes,
                        "kind": kind,
                        "device_name": peer_comp.device_name,
                        "value": peer_comp.value,
                        "pin_number": ep.pin_number,
                        "pin_name": ep.pin_name,
                        "other_pin_nets": other_nets,
                        "role": role,
                        "series_chain": series_chain,
                        "terminated_net": terminated_net,
                    }
                )

            connected_components.append(comp_entry)

    result: dict[str, Any] = {
        "board": board.name,
        "refdes": refdes,
        "pin_number": pin_str,
        "pin_name": sym_pin.pin_name if sym_pin else "",
        "pin_type": sym_pin.pin_type if sym_pin else "Undefined",
        "net_name": net_name,
        "connected_components": connected_components,
        "passive_components": passive_components,
        "pull_up_resistors": pull_up_resistors,
        "pull_down_resistors": pull_down_resistors,
        "series_paths": series_paths,
    }
    if include_legacy_peers:
        result["peer_endpoints"] = legacy_peers
    return result


def enrich_pin_pairs_context(
    pin_pairs: Sequence[PinPair],
    board_a: ParsedBoard,
    board_b: ParsedBoard,
    *,
    include_legacy_peers: bool = False,
) -> list[PinPair]:
    """Attach extracted local subcircuit context to a sequence of `PinPair` objects."""
    enriched: list[PinPair] = []
    for pair in pin_pairs:
        ctx_a = extract_pin_subcircuit_context(
            board_a,
            pair.board_a_ref,
            pair.board_a_pin,
            include_legacy_peers=include_legacy_peers,
        )
        ctx_b = extract_pin_subcircuit_context(
            board_b,
            pair.board_b_ref,
            pair.board_b_pin,
            include_legacy_peers=include_legacy_peers,
        )
        enriched.append(
            replace(
                pair,
                board_a_context=ctx_a,
                board_b_context=ctx_b,
            )
        )
    return enriched


__all__ = [
    "classify_component_kind",
    "enrich_pin_pairs_context",
    "extract_component_power_rails",
    "extract_pin_subcircuit_context",
]
