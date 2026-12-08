"""Unit tests for deterministic electrical rules (`check_electrical_mating`)."""

from __future__ import annotations

import unittest

from boardlink.models import DefectCategory, PinPair, Severity, Verdict
from boardlink.rules import (
    check_electrical_mating,
    classify_uart_direction,
    extract_voltage_v,
    is_ground_net,
    is_power_rail,
)


def _pair(
    net_a: str,
    net_b: str,
    *,
    pin_a: str = "1",
    pin_b: str = "1",
    conn_id: str = "conn_test",
) -> PinPair:
    return PinPair(
        connection_id=conn_id,
        board_a_ref="J1",
        board_a_pin=pin_a,
        board_a_net=net_a,
        board_b_ref="J2",
        board_b_pin=pin_b,
        board_b_net=net_b,
    )


class TestDeterministicElectricalRules(unittest.TestCase):
    def test_power_to_ground_short_positive_and_negative(self) -> None:
        grounds = ["GND", "AGND", "DGND", "PGND", "VSS", "AVSS", "/PWR/GND"]
        rails = ["3V3", "3.3V", "5V", "1V8", "12V", "VBAT", "VBUS", "VCC", "VDD", "VCC_3V3"]

        for gnd in grounds:
            for rail in rails:
                findings_ab = check_electrical_mating([_pair(rail, gnd, pin_a="1", pin_b="2")])
                self.assertEqual(len(findings_ab), 1, f"Expected short for {rail} <-> {gnd}")
                f = findings_ab[0]
                self.assertEqual(f.category, DefectCategory.POWER_CONFLICT)
                self.assertEqual(f.severity, Severity.CRITICAL)
                self.assertEqual(f.verdict, Verdict.DETERMINISTIC)
                self.assertEqual(f.pin_pairs, ["J1.1 <-> J2.2"])

                findings_ba = check_electrical_mating([_pair(gnd, rail, pin_a="2", pin_b="1")])
                self.assertEqual(len(findings_ba), 1, f"Expected short for {gnd} <-> {rail}")
                self.assertEqual(findings_ba[0].category, DefectCategory.POWER_CONFLICT)

        # Negative cases: GND-to-GND and control/sense/signal pins must NOT trigger power-ground short
        safe_pairs = [
            _pair("GND", "AGND"),
            _pair("DGND", "VSS"),
            _pair("5V_EN", "GND"),
            _pair("VBUS_DET", "GND"),
            _pair("VBAT_ADC", "AGND"),
            _pair("I2C_SDA_3V3", "GND"),
            _pair("GND_DETECT", "3V3"),
            _pair("VCC_PG", "GND"),
            _pair("", "GND"),
        ]
        self.assertEqual(check_electrical_mating(safe_pairs), [])
        self.assertTrue(is_ground_net("GND_5V"))
        self.assertFalse(is_power_rail("GND_5V")[0])

    def test_nominal_voltage_rail_conflicts(self) -> None:
        conflict_pairs = [
            ("5V", "3V3"),
            ("3.3V", "1V8"),
            ("12V", "5V"),
            ("+5V_USB", "VCC_3V3"),
            ("+5V", "-5V"),
            ("/PWR/VDD_3V3", "VBUS_5V"),
        ]
        for net_a, net_b in conflict_pairs:
            findings = check_electrical_mating([_pair(net_a, net_b)])
            self.assertEqual(len(findings), 1, f"Expected voltage conflict for {net_a} <-> {net_b}")
            f = findings[0]
            self.assertTrue(f.id.startswith("BL-ELEC-VOLT-"))
            self.assertEqual(f.category, DefectCategory.POWER_CONFLICT)
            self.assertEqual(f.severity, Severity.CRITICAL)
            self.assertEqual(f.verdict, Verdict.DETERMINISTIC)

        # Safe same-voltage, unannotated generic rail, or signal/enable nets
        safe_pairs = [
            _pair("3V3", "3.3V"),
            _pair("5V", "5V0"),
            _pair("VCC_3V3", "VDD_3V3"),
            _pair("5V", "VCC"),
            _pair("3V3", "VDD"),
            _pair("5V_EN", "3V3_EN"),
            _pair("UART_TX_3V3", "UART_RX_5V"),
        ]
        self.assertEqual(check_electrical_mating(safe_pairs), [])
        self.assertEqual(extract_voltage_v("-12V"), -12.0)
        self.assertEqual(extract_voltage_v("VDD1V8"), 1.8)
        self.assertEqual(extract_voltage_v("DC5V"), 5.0)
        self.assertIsNone(extract_voltage_v("0V"))

    def test_uart_direction_collision_and_token_guards(self) -> None:
        collision_pairs = [
            ("UART_TX", "UART_TX"),
            ("UART1_TX", "DBG_TX"),
            ("TXD", "TX"),
            ("UART_RX", "UART_RX"),
            ("RXD0", "RX1"),
            ("/COMM/UART_TX", "MCU_TXD"),
        ]
        for net_a, net_b in collision_pairs:
            findings = check_electrical_mating([_pair(net_a, net_b, pin_a="3", pin_b="4")])
            self.assertEqual(len(findings), 1, f"Expected UART dir conflict for {net_a} <-> {net_b}")
            f = findings[0]
            self.assertTrue(f.id.startswith("BL-ELEC-UARTDIR-"))
            self.assertEqual(f.category, DefectCategory.SIGNAL_LEVEL_DIR)
            self.assertEqual(f.severity, Severity.HIGH)
            self.assertEqual(f.verdict, Verdict.DETERMINISTIC)

        # Proper crossover and non-UART / enable tokens must NOT false-positive
        safe_pairs = [
            _pair("UART_TX", "UART_RX"),
            _pair("UART_RX", "UART_TX"),
            _pair("TX_EN", "TX_EN"),
            _pair("RS485_TX_EN", "TX_ENABLE"),
            _pair("TXEN", "TXEN"),
            _pair("TX_LED", "TX_LED"),
            _pair("TX_CLK", "TX_CLK"),
            _pair("CAN_TX", "CAN_TX"),
            _pair("RMII_TXD0", "RMII_TXD0"),
            _pair("EXT_INT", "EXT_INT"),
            _pair("UART_TX_RX", "UART_TX_RX"),
        ]
        self.assertEqual(check_electrical_mating(safe_pairs), [])
        self.assertEqual(classify_uart_direction("TX_EN"), None)
        self.assertEqual(classify_uart_direction("UART2_TXD"), "TX")
        self.assertEqual(classify_uart_direction("DEBUG_RX"), "RX")


if __name__ == "__main__":
    unittest.main()
