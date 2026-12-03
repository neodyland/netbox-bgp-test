"""Unit tests for the vyos_bgp_delta filter plugin.

Run with:
    .venv/bin/python -m unittest discover -s tests -v
"""

from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "vyos_bgp_delta", ROOT / "ansible" / "filter_plugins" / "vyos_bgp_delta.py"
)
delta_module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(delta_module)

delta = delta_module.bgp_delta


def peer_lines(peer, remote_as, description, max_prefix="100", soft=True):
    lines = [
        f"set protocols bgp neighbor {peer} remote-as {remote_as}",
        f"set protocols bgp neighbor {peer} description '{description}'",
        f"set protocols bgp neighbor {peer} address-family ipv4-unicast",
    ]
    if soft:
        lines.append(
            f"set protocols bgp neighbor {peer} address-family ipv4-unicast "
            "soft-reconfiguration inbound"
        )
    if max_prefix is not None:
        lines.append(
            f"set protocols bgp neighbor {peer} address-family ipv4-unicast "
            f"maximum-prefix {max_prefix}"
        )
    return lines


RUNNING = "\n".join(
    [
        "set interfaces loopback lo address 10.255.0.1/32",
        "set protocols bgp system-as 65001",
        "set protocols bgp parameters router-id 10.255.0.1",
        "set protocols bgp parameters log-neighbor-changes",
        *peer_lines("10.0.12.2", 65002, "r1 <-> r2 eBGP"),
        *peer_lines("10.0.13.2", 65003, "r1 <-> r3 eBGP"),
        "set protocols bgp address-family ipv4-unicast network 10.255.0.1/32",
        "",
    ]
)
DESIRED = RUNNING


class NoChangeTest(unittest.TestCase):
    def test_identical_config(self):
        plan = delta(RUNNING, DESIRED)
        self.assertFalse(plan["changed"])
        self.assertEqual(plan["commands"], [])

    def test_quotes_are_normalised(self):
        running = RUNNING.replace(
            "description 'r1 <-> r2 eBGP'", "description r1 <-> r2 eBGP"
        )
        plan = delta(running, DESIRED)
        self.assertFalse(plan["changed"])

    def test_delete_lines_in_desired_are_ignored(self):
        plan = delta(RUNNING, "delete protocols bgp\n" + DESIRED)
        self.assertFalse(plan["changed"])


class NeighborTest(unittest.TestCase):
    def test_add_neighbor(self):
        running = "\n".join(
            line for line in RUNNING.splitlines() if "10.0.13.2" not in line
        )
        plan = delta(running, DESIRED)
        self.assertTrue(plan["changed"])
        self.assertEqual(plan["deletes"], [])
        self.assertEqual(
            plan["sets"],
            [
                "set protocols bgp neighbor 10.0.13.2 remote-as 65003",
                "set protocols bgp neighbor 10.0.13.2 description 'r1 <-> r3 eBGP'",
                "set protocols bgp neighbor 10.0.13.2 address-family ipv4-unicast",
                "set protocols bgp neighbor 10.0.13.2 address-family ipv4-unicast "
                "soft-reconfiguration inbound",
                "set protocols bgp neighbor 10.0.13.2 address-family ipv4-unicast "
                "maximum-prefix 100",
            ],
        )

    def test_remove_neighbor(self):
        desired = "\n".join(
            line for line in DESIRED.splitlines() if "10.0.13.2" not in line
        )
        plan = delta(RUNNING, desired)
        self.assertEqual(
            plan["deletes"], ["delete protocols bgp neighbor 10.0.13.2"]
        )
        self.assertEqual(plan["sets"], [])

    def test_remove_unknown_neighbor(self):
        running = RUNNING + "set protocols bgp neighbor 10.0.99.1 remote-as 64999\n"
        plan = delta(running, DESIRED)
        self.assertEqual(
            plan["deletes"], ["delete protocols bgp neighbor 10.0.99.1"]
        )

    def test_change_description_does_not_delete_neighbor(self):
        desired = DESIRED.replace(
            "description 'r1 <-> r2 eBGP'", "description 'r1 <-> r2 (new)'"
        )
        plan = delta(RUNNING, desired)
        self.assertTrue(plan["changed"])
        self.assertEqual(plan["deletes"], [])
        self.assertEqual(
            plan["sets"],
            ["set protocols bgp neighbor 10.0.12.2 description 'r1 <-> r2 (new)'"],
        )

    def test_change_remote_as(self):
        desired = DESIRED.replace(
            "neighbor 10.0.12.2 remote-as 65002", "neighbor 10.0.12.2 remote-as 65010"
        )
        plan = delta(RUNNING, desired)
        self.assertEqual(
            plan["sets"],
            ["set protocols bgp neighbor 10.0.12.2 remote-as 65010"],
        )
        self.assertEqual(plan["deletes"], [])


class AddressFamilyTest(unittest.TestCase):
    def test_remove_maximum_prefix_only(self):
        desired = "\n".join(
            line
            for line in DESIRED.splitlines()
            if not (
                "10.0.12.2" in line and "maximum-prefix" in line
            )
        )
        plan = delta(RUNNING, desired)
        self.assertEqual(
            plan["deletes"],
            [
                "delete protocols bgp neighbor 10.0.12.2 address-family "
                "ipv4-unicast maximum-prefix"
            ],
        )
        self.assertEqual(plan["sets"], [])

    def test_change_maximum_prefix(self):
        desired = DESIRED.replace(
            "10.0.12.2 address-family ipv4-unicast maximum-prefix 100",
            "10.0.12.2 address-family ipv4-unicast maximum-prefix 10",
        )
        plan = delta(RUNNING, desired)
        self.assertEqual(
            plan["sets"],
            [
                "set protocols bgp neighbor 10.0.12.2 address-family "
                "ipv4-unicast maximum-prefix 10"
            ],
        )
        self.assertEqual(plan["deletes"], [])

    def test_remove_whole_address_family(self):
        desired = "\n".join(
            line
            for line in DESIRED.splitlines()
            if not ("10.0.12.2" in line and "address-family" in line)
        )
        plan = delta(RUNNING, desired)
        self.assertEqual(
            plan["deletes"],
            [
                "delete protocols bgp neighbor 10.0.12.2 address-family "
                "ipv4-unicast"
            ],
        )
        # Child deletes are unnecessary when the parent is removed.
        self.assertFalse(any("soft-reconfiguration" in d for d in plan["deletes"]))
        self.assertFalse(any("maximum-prefix" in d for d in plan["deletes"]))

    def test_remove_soft_reconfiguration_only(self):
        desired = "\n".join(
            line
            for line in DESIRED.splitlines()
            if not ("10.0.12.2" in line and "soft-reconfiguration" in line)
        )
        plan = delta(RUNNING, desired)
        self.assertEqual(
            plan["deletes"],
            [
                "delete protocols bgp neighbor 10.0.12.2 address-family "
                "ipv4-unicast soft-reconfiguration"
            ],
        )


class GlobalTest(unittest.TestCase):
    def test_empty_running_config(self):
        plan = delta("", DESIRED)
        self.assertTrue(plan["changed"])
        self.assertEqual(plan["deletes"], [])
        # Every desired line must be present, in template order.
        expected = [line for line in DESIRED.splitlines() if line.startswith("set ")]
        self.assertEqual(set(plan["sets"]), set(expected))

    def test_network_removed(self):
        desired = "\n".join(
            line
            for line in DESIRED.splitlines()
            if "network 10.255.0.1/32" not in line
        )
        plan = delta(RUNNING, desired)
        self.assertEqual(
            plan["deletes"],
            [
                "delete protocols bgp address-family ipv4-unicast "
                "network 10.255.0.1/32"
            ],
        )

    def test_loopback_changed(self):
        desired = DESIRED.replace(
            "set interfaces loopback lo address 10.255.0.1/32",
            "set interfaces loopback lo address 10.255.0.99/32",
        )
        plan = delta(RUNNING, desired)
        self.assertEqual(
            plan["deletes"], ["delete interfaces loopback lo address 10.255.0.1/32"]
        )
        self.assertEqual(
            plan["sets"], ["set interfaces loopback lo address 10.255.0.99/32"]
        )

    def test_system_as_changed(self):
        desired = DESIRED.replace("system-as 65001", "system-as 65101")
        plan = delta(RUNNING, desired)
        self.assertEqual(plan["sets"], ["set protocols bgp system-as 65101"])
        self.assertEqual(plan["deletes"], [])

    def test_log_neighbor_changes_added(self):
        running = "\n".join(
            line for line in RUNNING.splitlines()
            if "log-neighbor-changes" not in line
        )
        plan = delta(running, DESIRED)
        self.assertEqual(plan["sets"], ["set protocols bgp parameters log-neighbor-changes"])

    def test_log_neighbor_changes_removed(self):
        desired = "\n".join(
            line for line in DESIRED.splitlines()
            if "log-neighbor-changes" not in line
        )
        plan = delta(RUNNING, desired)
        self.assertEqual(
            plan["deletes"], ["delete protocols bgp parameters log-neighbor-changes"]
        )

    def test_network_added(self):
        running = "\n".join(
            line for line in RUNNING.splitlines()
            if "network 10.255.0.1/32" not in line
        )
        plan = delta(running, DESIRED)
        self.assertEqual(
            plan["sets"],
            ["set protocols bgp address-family ipv4-unicast network 10.255.0.1/32"],
        )

    def test_address_family_added(self):
        running = "\n".join(
            line
            for line in RUNNING.splitlines()
            if not ("10.0.12.2" in line and "address-family" in line)
        )
        plan = delta(running, DESIRED)
        self.assertEqual(
            plan["sets"],
            [
                "set protocols bgp neighbor 10.0.12.2 address-family ipv4-unicast",
                "set protocols bgp neighbor 10.0.12.2 address-family ipv4-unicast "
                "soft-reconfiguration inbound",
                "set protocols bgp neighbor 10.0.12.2 address-family ipv4-unicast "
                "maximum-prefix 100",
            ],
        )

    def test_unrelated_config_is_ignored(self):
        running = RUNNING + "set system host-name r1\nset service ssh\n"
        plan = delta(running, DESIRED)
        self.assertFalse(plan["changed"])
        self.assertEqual(plan["unmanaged"], [])

    def test_unmanaged_setting_is_reported_not_changed(self):
        running = RUNNING + "set protocols bgp parameters bestpath as-path multipath-relax\n"
        plan = delta(running, DESIRED)
        self.assertFalse(plan["changed"])
        self.assertEqual(plan["unmanaged"], ["set protocols bgp parameters bestpath as-path multipath-relax"])


if __name__ == "__main__":
    unittest.main()
