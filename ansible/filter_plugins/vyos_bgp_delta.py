"""Ansible filter plugin: compute a delta for the lab's VyOS BGP config.

The goal is to stop deleting and rebuilding the whole ``protocols bgp`` tree
on every run.  Instead:

1. parse the running configuration (``show configuration commands``) and the
   desired configuration (the ``set`` lines rendered from NetBox) into the
   small model this lab manages;
2. compare the models;
3. return only the ``set`` / ``delete`` commands needed to converge.

Notes
-----
* Only the fields this lab manages are compared.  Anything else found under
  ``protocols bgp`` is left alone and reported as ``unmanaged``.
* A removed neighbour is deleted as a whole (``delete protocols bgp neighbor
  <ip>``); a removed leaf is deleted precisely (for example ``delete
  protocols bgp neighbor <ip> description``).
* Values are normalised for comparison (single/double quotes are stripped),
  because VyOS quotes descriptions in ``show configuration commands`` output.
"""

from __future__ import annotations

import re

AF = "address-family ipv4-unicast"


def _unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        return value[1:-1]
    return value


def _new_af() -> dict:
    return {"soft_reconfiguration": False, "maximum_prefix": None}


def _af(neighbor: dict) -> dict:
    if neighbor["af"] is None:
        neighbor["af"] = _new_af()
    return neighbor["af"]


def _neighbor(model: dict, peer: str) -> dict:
    if peer not in model["neighbors"]:
        model["neighbors"][peer] = {
            "remote_as": None,
            "description": None,
            "af": None,
        }
    return model["neighbors"][peer]


def _empty_model() -> dict:
    return {
        "system_as": None,
        "router_id": None,
        "log_neighbor_changes": False,
        "neighbors": {},
        "networks": set(),
        "loopback_addresses": set(),
        "unmanaged": [],
    }


def parse_config(text: str) -> dict:
    """Parse VyOS ``set`` lines into the lab's BGP model."""
    model = _empty_model()

    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or not line.startswith("set "):
            continue
        body = line[4:].strip()

        match = re.match(r"^protocols bgp system-as (\S+)$", body)
        if match:
            model["system_as"] = _unquote(match.group(1))
            continue

        match = re.match(r"^protocols bgp parameters router-id (\S+)$", body)
        if match:
            model["router_id"] = _unquote(match.group(1))
            continue

        if re.match(r"^protocols bgp parameters log-neighbor-changes$", body):
            model["log_neighbor_changes"] = True
            continue

        match = re.match(rf"^protocols bgp neighbor (\S+) {AF} soft-reconfiguration inbound$", body)
        if match:
            _af(_neighbor(model, match.group(1)))["soft_reconfiguration"] = True
            continue

        match = re.match(rf"^protocols bgp neighbor (\S+) {AF} maximum-prefix (\S+)$", body)
        if match:
            _af(_neighbor(model, match.group(1)))["maximum_prefix"] = _unquote(match.group(2))
            continue

        match = re.match(rf"^protocols bgp neighbor (\S+) {AF}$", body)
        if match:
            _af(_neighbor(model, match.group(1)))
            continue

        match = re.match(r"^protocols bgp neighbor (\S+) remote-as (\S+)$", body)
        if match:
            _neighbor(model, match.group(1))["remote_as"] = _unquote(match.group(2))
            continue

        match = re.match(r"^protocols bgp neighbor (\S+) description (.+)$", body)
        if match:
            value = _unquote(match.group(2))
            _neighbor(model, match.group(1))["description"] = value or None
            continue

        match = re.match(r"^protocols bgp address-family ipv4-unicast network (\S+)$", body)
        if match:
            model["networks"].add(_unquote(match.group(1)))
            continue

        match = re.match(r"^interfaces loopback lo address (\S+)$", body)
        if match:
            model["loopback_addresses"].add(_unquote(match.group(1)))
            continue

        # Keep track of BGP / loopback settings this lab does not manage, so
        # the playbook can show them instead of silently ignoring them.
        if body.startswith("protocols bgp") or body.startswith("interfaces loopback lo"):
            model["unmanaged"].append("set " + body)

    return model


def _description_line(peer: str, description: str) -> str:
    # The template already strips apostrophes; do it again so a hand-edited
    # NetBox description cannot break the VyOS command parser.
    safe = str(description).replace("'", "")
    return f"set protocols bgp neighbor {peer} description '{safe}'"


def _neighbor_set_lines(peer: str, neighbor: dict) -> list[str]:
    lines: list[str] = []
    if neighbor["remote_as"] is not None:
        lines.append(f"set protocols bgp neighbor {peer} remote-as {neighbor['remote_as']}")
    if neighbor["description"]:
        lines.append(_description_line(peer, neighbor["description"]))

    af = neighbor["af"]
    if af is not None:
        lines.append(f"set protocols bgp neighbor {peer} {AF}")
        if af["soft_reconfiguration"]:
            lines.append(f"set protocols bgp neighbor {peer} {AF} soft-reconfiguration inbound")
        if af["maximum_prefix"] is not None:
            lines.append(
                f"set protocols bgp neighbor {peer} {AF} maximum-prefix {af['maximum_prefix']}"
            )
    return lines


def _dedupe(items: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            result.append(item)
    return result


def bgp_delta(running_text: str, desired_text: str) -> dict:
    """Return the commands that turn ``running`` into ``desired``.

    ``running_text`` is the output of ``show configuration commands``;
    ``desired_text`` is the rendered set-format file.  If either contains
    ``delete`` lines they are ignored: deletions are derived from the model.
    """
    running = parse_config(running_text)
    desired = parse_config(desired_text)

    deletes: list[str] = []
    sets: list[str] = []

    if running["system_as"] != desired["system_as"]:
        if desired["system_as"] is None:
            deletes.append("delete protocols bgp system-as")
        else:
            sets.append(f"set protocols bgp system-as {desired['system_as']}")

    if running["router_id"] != desired["router_id"]:
        if desired["router_id"] is None:
            deletes.append("delete protocols bgp parameters router-id")
        else:
            sets.append(f"set protocols bgp parameters router-id {desired['router_id']}")

    if running["log_neighbor_changes"] != desired["log_neighbor_changes"]:
        if desired["log_neighbor_changes"]:
            sets.append("set protocols bgp parameters log-neighbor-changes")
        else:
            deletes.append("delete protocols bgp parameters log-neighbor-changes")

    for address in sorted(desired["loopback_addresses"] - running["loopback_addresses"]):
        sets.append(f"set interfaces loopback lo address {address}")
    for address in sorted(running["loopback_addresses"] - desired["loopback_addresses"]):
        deletes.append(f"delete interfaces loopback lo address {address}")

    for network in sorted(desired["networks"] - running["networks"]):
        sets.append(f"set protocols bgp address-family ipv4-unicast network {network}")
    for network in sorted(running["networks"] - desired["networks"]):
        deletes.append(f"delete protocols bgp address-family ipv4-unicast network {network}")

    running_neighbors = running["neighbors"]
    desired_neighbors = desired["neighbors"]

    # Whole neighbours that disappeared / appeared.
    for peer in sorted(running_neighbors.keys() - desired_neighbors.keys()):
        deletes.append(f"delete protocols bgp neighbor {peer}")
    for peer in sorted(desired_neighbors.keys() - running_neighbors.keys()):
        sets.extend(_neighbor_set_lines(peer, desired_neighbors[peer]))

    # Neighbours present on both sides: compare managed attributes one by one
    # so a changed description does not reset the whole session.
    for peer in sorted(running_neighbors.keys() & desired_neighbors.keys()):
        current = running_neighbors[peer]
        wanted = desired_neighbors[peer]

        if current["remote_as"] != wanted["remote_as"]:
            if wanted["remote_as"] is None:
                deletes.append(f"delete protocols bgp neighbor {peer} remote-as")
            else:
                sets.append(f"set protocols bgp neighbor {peer} remote-as {wanted['remote_as']}")

        if current["description"] != wanted["description"]:
            if wanted["description"] is None:
                deletes.append(f"delete protocols bgp neighbor {peer} description")
            else:
                sets.append(_description_line(peer, wanted["description"]))

        current_af = current["af"]
        wanted_af = wanted["af"]

        if current_af is not None and wanted_af is None:
            deletes.append(f"delete protocols bgp neighbor {peer} {AF}")
        elif current_af is None and wanted_af is not None:
            sets.append(f"set protocols bgp neighbor {peer} {AF}")
            if wanted_af["soft_reconfiguration"]:
                sets.append(f"set protocols bgp neighbor {peer} {AF} soft-reconfiguration inbound")
            if wanted_af["maximum_prefix"] is not None:
                sets.append(
                    f"set protocols bgp neighbor {peer} {AF} maximum-prefix "
                    f"{wanted_af['maximum_prefix']}"
                )
        elif current_af is not None and wanted_af is not None:
            if current_af["soft_reconfiguration"] != wanted_af["soft_reconfiguration"]:
                if wanted_af["soft_reconfiguration"]:
                    sets.append(
                        f"set protocols bgp neighbor {peer} {AF} soft-reconfiguration inbound"
                    )
                else:
                    deletes.append(
                        f"delete protocols bgp neighbor {peer} {AF} soft-reconfiguration"
                    )

            if current_af["maximum_prefix"] != wanted_af["maximum_prefix"]:
                if wanted_af["maximum_prefix"] is None:
                    deletes.append(f"delete protocols bgp neighbor {peer} {AF} maximum-prefix")
                else:
                    sets.append(
                        f"set protocols bgp neighbor {peer} {AF} maximum-prefix "
                        f"{wanted_af['maximum_prefix']}"
                    )

    # Delete deepest paths first so a parent delete cannot race a child delete.
    deletes = sorted(set(deletes), key=lambda command: (-len(command.split()), command))
    sets = _dedupe(sets)
    commands = deletes + sets

    return {
        "changed": bool(commands),
        "commands": commands,
        "deletes": deletes,
        "sets": sets,
        "unmanaged": running["unmanaged"],
    }


class FilterModule:
    """Ansible filter entry point."""

    def filters(self) -> dict:
        return {"vyos_bgp_delta": bgp_delta}
