"""Deterministic electrical hard-rule checks (`POWER_CONFLICT`, `SIGNAL_LEVEL_DIR`)."""

from __future__ import annotations

import re
from collections.abc import Sequence

from boardlink.models import DefectCategory, Finding, PinPair, Severity, Verdict

_SOURCE_TAG = "deterministic_rules.electrical"

_NON_POWER_TOKENS: frozenset[str] = frozenset(
    {
        "EN",
        "ENABLE",
        "DIS",
        "DISABLE",
        "SHDN",
        "SHUTDOWN",
        "DET",
        "DETECT",
        "SENSE",
        "SENS",
        "MON",
        "MONITOR",
        "FB",
        "FEEDBACK",
        "PG",
        "PGOOD",
        "GOOD",
        "POK",
        "OK",
        "RDY",
        "READY",
        "CTRL",
        "CTL",
        "SEL",
        "GATE",
        "DRV",
        "DRIVE",
        "FAULT",
        "FLT",
        "FLAG",
        "ERR",
        "ERROR",
        "STAT",
        "STATUS",
        "ALERT",
        "INT",
        "IRQ",
        "RST",
        "RESET",
        "NRST",
        "NRES",
        "WAKE",
        "SLEEP",
        "ADC",
        "DAC",
        "PWM",
        "COMP",
        "OC",
        "OV",
        "UV",
        "OCP",
        "OVP",
        "UVP",
        "ON",
        "OFF",
        "KEY",
        "BTN",
        "BUTTON",
        "TX",
        "RX",
        "TXD",
        "RXD",
        "SDA",
        "SCL",
        "SCK",
        "SCLK",
        "CLK",
        "MCLK",
        "MOSI",
        "MISO",
        "CS",
        "NSS",
        "DIO",
        "GPIO",
        "SIG",
        "DATA",
        "TRIG",
        "ECHO",
        "DP",
        "DM",
        "DN",
    }
)

_GROUND_TOKEN_RE = re.compile(
    r"^(?:[ADPSCMFE]?GND[ADPS0-9]*|[ADP]?VSS[ADP0-9]*)$"
)
_GENERIC_POWER_TOKEN_RE = re.compile(
    r"^(?:[ADP]?VCC[ADP0-9]*|[ADP]?VDD[ADP0-9]*|VBUS[0-9]*|VBATT?[0-9]*|"
    r"VSYS[0-9]*|VIN[0-9]*|VRAW[0-9]*|VPWR[0-9]*|VMOT(?:OR)?[0-9]*|"
    r"PWR[0-9]*|POWER[0-9]*)$"
)
_VOLT_FRAC_RE = re.compile(r"^([+-]?)(?:VCC|VDD|PWR|DC|P|V)?(\d+)V(\d+)$")
_VOLT_DEC_RE = re.compile(r"^([+-]?)(?:VCC|VDD|PWR|DC|P|V)?(\d+(?:\.\d+)?)V$")

_NON_UART_BUS_TOKENS: frozenset[str] = frozenset(
    {
        "ETH",
        "RMII",
        "RGMII",
        "MII",
        "GMII",
        "SGMII",
        "CAN",
        "CAN1",
        "CAN2",
        "CANFD",
        "LIN",
        "I2S",
        "SAI",
        "SPDIF",
        "LVDS",
        "PCIE",
        "SATA",
        "HDMI",
        "MIPI",
        "DSI",
        "CSI",
        "RF",
        "ANT",
        "IR",
    }
)

_UART_EXCLUDED_MODIFIERS: frozenset[str] = frozenset(
    {
        "EN",
        "ENABLE",
        "DIS",
        "DISABLE",
        "LED",
        "IND",
        "CLK",
        "CK",
        "CTL",
        "CTRL",
        "SEL",
        "SW",
        "MODE",
        "DIR",
        "RST",
        "RESET",
        "INT",
        "IRQ",
        "ERR",
        "ER",
        "DV",
        "RDY",
        "BUSY",
        "STAT",
        "STATUS",
        "FLAG",
        "DET",
        "SENSE",
        "P",
        "N",
        "POS",
        "NEG",
        "DIFF",
        "PWR",
        "VCC",
        "VDD",
        "GND",
        "CTS",
        "RTS",
        "DTR",
        "DSR",
        "DCD",
        "RI",
    }
)

_UART_TX_TOKEN_RE = re.compile(r"^TXD?\d*$")
_UART_RX_TOKEN_RE = re.compile(r"^RXD?\d*$")


def _normalize_net_text(net_name: str) -> str:
    text = net_name.strip()
    if not text:
        return ""
    if text.startswith("/"):
        text = text.rsplit("/", 1)[-1].strip()
    return text.upper()


def _tokenize_power_net(net_name: str) -> list[str]:
    text = _normalize_net_text(net_name)
    if not text:
        return []
    tokens: list[str] = []
    for chunk in re.split(r"[_/\s]+", text):
        if not chunk:
            continue
        if re.match(r"^-\d", chunk):
            parts = chunk.split("-")
            # Keep leading negative sign with the first numeric token (e.g. "-5V-ANA" -> "-5V", "ANA")
            if len(parts) >= 2 and parts[1]:
                tokens.append(f"-{parts[1]}")
                tokens.extend(p for p in parts[2:] if p)
            else:
                tokens.append(chunk)
        else:
            tokens.extend(p for p in chunk.split("-") if p)
    return tokens


def is_ground_net(net_name: str) -> bool:
    """Return True if `net_name` unambiguously represents a ground reference net."""
    tokens = _tokenize_power_net(net_name)
    if not tokens:
        return False
    if any(t in _NON_POWER_TOKENS for t in tokens):
        return False
    return any(_GROUND_TOKEN_RE.match(t) for t in tokens)


def extract_voltage_v(net_name: str) -> float | None:
    """Extract nominal rail voltage in volts (e.g. `3V3` -> 3.3, `-5V` -> -5.0), or None."""
    tokens = _tokenize_power_net(net_name)
    if not tokens or any(t in _NON_POWER_TOKENS for t in tokens):
        return None
    if any(_GROUND_TOKEN_RE.match(t) for t in tokens):
        return None

    for token in tokens:
        m_frac = _VOLT_FRAC_RE.match(token)
        if m_frac:
            sign = -1.0 if m_frac.group(1) == "-" else 1.0
            whole = int(m_frac.group(2))
            frac_str = m_frac.group(3)
            val = sign * (whole + int(frac_str) / (10 ** len(frac_str)))
            if 0.5 <= abs(val) <= 100.0:
                return round(val, 4)

        m_dec = _VOLT_DEC_RE.match(token)
        if m_dec:
            sign = -1.0 if m_dec.group(1) == "-" else 1.0
            val = sign * float(m_dec.group(2))
            if 0.5 <= abs(val) <= 100.0:
                return round(val, 4)

    return None


def is_power_rail(net_name: str) -> tuple[bool, float | None]:
    """Return `(is_power, nominal_voltage_v)` for a non-ground power rail net."""
    tokens = _tokenize_power_net(net_name)
    if not tokens or any(t in _NON_POWER_TOKENS for t in tokens):
        return False, None
    if any(_GROUND_TOKEN_RE.match(t) for t in tokens):
        return False, None

    voltage = extract_voltage_v(net_name)
    if voltage is not None:
        return True, voltage

    if any(_GENERIC_POWER_TOKEN_RE.match(t) for t in tokens):
        return True, None
    return False, None


def classify_uart_direction(net_name: str) -> str | None:
    """Return `'TX'` or `'RX'` for explicit UART data nets; avoid false positives on `TX_EN` etc."""
    text = _normalize_net_text(net_name)
    if not text:
        return None
    tokens = [t for t in re.split(r"[_\-\s/]+", text) if t]
    if not tokens:
        return None
    if any(t in _NON_UART_BUS_TOKENS or t in _UART_EXCLUDED_MODIFIERS for t in tokens):
        return None

    has_tx = any(_UART_TX_TOKEN_RE.match(t) for t in tokens)
    has_rx = any(_UART_RX_TOKEN_RE.match(t) for t in tokens)
    if has_tx and has_rx:
        return None
    if has_tx:
        return "TX"
    if has_rx:
        return "RX"
    return None


def _format_voltage(v: float) -> str:
    return f"{v:g}V"


def check_electrical_mating(pin_pairs: Sequence[PinPair]) -> list[Finding]:
    """Run deterministic electrical hard-rule checks on a sequence of `PinPair` objects."""
    findings: list[Finding] = []

    for pair in pin_pairs:
        net_a = pair.board_a_net.strip()
        net_b = pair.board_b_net.strip()
        if not net_a or not net_b:
            continue

        pair_label = f"{pair.board_a_ref}.{pair.board_a_pin} <-> {pair.board_b_ref}.{pair.board_b_pin}"

        gnd_a = is_ground_net(net_a)
        gnd_b = is_ground_net(net_b)
        pwr_a, volt_a = is_power_rail(net_a)
        pwr_b, volt_b = is_power_rail(net_b)

        # 1. Power-to-Ground short circuit
        if (gnd_a and pwr_b) or (pwr_a and gnd_b):
            findings.append(
                Finding(
                    id=f"BL-ELEC-PWRGND-{pair.connection_id}-{pair.board_a_pin}_{pair.board_b_pin}",
                    category=DefectCategory.POWER_CONFLICT,
                    severity=Severity.CRITICAL,
                    connection_id=pair.connection_id,
                    title=f"电源对地直接短路 ({net_a} <-> {net_b})",
                    pin_pairs=[pair_label],
                    evidence=(
                        f"{pair.board_a_ref}.{pair.board_a_pin} ({net_a}) 与 "
                        f"{pair.board_b_ref}.{pair.board_b_pin} ({net_b}) 物理直连，"
                        "构成电源轨对地短路，上电将直接烧毁器件或触发电源保护。"
                    ),
                    recommendation=(
                        "立即核对双板接插件引脚定义、镜像方向及 FPC 排线极性，"
                        "严禁电源网络与 GND 直接对插。"
                    ),
                    verdict=Verdict.DETERMINISTIC,
                    sources=[_SOURCE_TAG],
                )
            )
            continue

        # 2. Conflicting nominal voltage rails directly connected
        if pwr_a and pwr_b and volt_a is not None and volt_b is not None:
            if abs(volt_a - volt_b) > 0.05:
                findings.append(
                    Finding(
                        id=f"BL-ELEC-VOLT-{pair.connection_id}-{pair.board_a_pin}_{pair.board_b_pin}",
                        category=DefectCategory.POWER_CONFLICT,
                        severity=Severity.CRITICAL,
                        connection_id=pair.connection_id,
                        title=(
                            f"不同标称电压电源轨直连冲突 "
                            f"({net_a} [{_format_voltage(volt_a)}] <-> {net_b} [{_format_voltage(volt_b)}])"
                        ),
                        pin_pairs=[pair_label],
                        evidence=(
                            f"{pair.board_a_ref}.{pair.board_a_pin} ({net_a}, 标称 {_format_voltage(volt_a)}) 与 "
                            f"{pair.board_b_ref}.{pair.board_b_pin} ({net_b}, 标称 {_format_voltage(volt_b)}) 直连，"
                            "双端电源压差超出允许范围，将造成反向灌电或过压损坏。"
                        ),
                        recommendation=(
                            "核对双端电源轨连接定义，隔离不同电压域或改接至同标称电压电源引脚。"
                        ),
                        verdict=Verdict.DETERMINISTIC,
                        sources=[_SOURCE_TAG],
                    )
                )
                continue

        # 3. Explicit UART TX-TX / RX-RX direction collision
        dir_a = classify_uart_direction(net_a)
        dir_b = classify_uart_direction(net_b)
        if dir_a is not None and dir_a == dir_b:
            findings.append(
                Finding(
                    id=f"BL-ELEC-UARTDIR-{pair.connection_id}-{pair.board_a_pin}_{pair.board_b_pin}",
                    category=DefectCategory.SIGNAL_LEVEL_DIR,
                    severity=Severity.HIGH,
                    connection_id=pair.connection_id,
                    title=f"串口信号方向对撞 ({net_a} <-> {net_b}, {dir_a}-{dir_a} 直连)",
                    pin_pairs=[pair_label],
                    evidence=(
                        f"{pair.board_a_ref}.{pair.board_a_pin} ({net_a}) 与 "
                        f"{pair.board_b_ref}.{pair.board_b_pin} ({net_b}) 均识别为 UART {dir_a} 方向引脚，"
                        f"存在 {dir_a} 对 {dir_a} 直连冲突，无法正常通信且可能引发驱动总线竞争。"
                    ),
                    recommendation=(
                        "检查板间串口收发线序交叉规则（TX 应接对端 RX，RX 应接对端 TX），"
                        "并排查接插件镜像或排线反转错误。"
                    ),
                    verdict=Verdict.DETERMINISTIC,
                    sources=[_SOURCE_TAG],
                )
            )

    return findings
