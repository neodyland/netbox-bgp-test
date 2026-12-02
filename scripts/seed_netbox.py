#!/usr/bin/env python3
"""Populate NetBox with the three-router VyOS BGP lab.

The script is idempotent: run it as often as you like, it only creates what is
missing and keeps the BGP session attributes in sync with the definitions
below.  This is the "source of truth" seed for the lab.

Usage:
    .venv/bin/python scripts/seed_netbox.py
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import pynetbox
import requests

ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = ROOT / ".env"

SITE = {
    "name": "BGP Lab",
    "slug": "bgp-lab",
    "description": "Containerlab + VyOS + Ansible + NetBox practice lab",
}

# name, ASN, loopback /32, management address, data interfaces
ROUTERS = [
    {
        "name": "r1",
        "asn": 65001,
        "router_id": "10.255.0.1",
        "mgmt": "172.20.20.11/24",
        "interfaces": {"eth1": "10.0.12.1/30", "eth2": "10.0.13.1/30"},
    },
    {
        "name": "r2",
        "asn": 65002,
        "router_id": "10.255.0.2",
        "mgmt": "172.20.20.12/24",
        "interfaces": {"eth1": "10.0.12.2/30", "eth2": "10.0.23.1/30"},
    },
    {
        "name": "r3",
        "asn": 65003,
        "router_id": "10.255.0.3",
        "mgmt": "172.20.20.13/24",
        "interfaces": {"eth1": "10.0.13.2/30", "eth2": "10.0.23.2/30"},
    },
]

# local router, remote router, local address, remote address
SESSIONS = [
    ("r1", "r2", "10.0.12.1/30", "10.0.12.2/30"),
    ("r2", "r1", "10.0.12.2/30", "10.0.12.1/30"),
    ("r1", "r3", "10.0.13.1/30", "10.0.13.2/30"),
    ("r3", "r1", "10.0.13.2/30", "10.0.13.1/30"),
    ("r2", "r3", "10.0.23.1/30", "10.0.23.2/30"),
    ("r3", "r2", "10.0.23.2/30", "10.0.23.1/30"),
]


def load_env() -> None:
    """Read .env without overriding variables already exported."""
    if not ENV_FILE.exists():
        sys.exit(".env がありません。先に 'make init' を実行してください。")
    for raw in ENV_FILE.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip())


def wait_for_netbox(url: str, token: str) -> None:
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    deadline = time.time() + 180
    while time.time() < deadline:
        try:
            response = requests.get(f"{url}/api/", headers=headers, timeout=5)
            if response.status_code == 200:
                return
            if response.status_code in (401, 403):
                sys.exit(
                    f"NetBox API 認証に失敗しました ({response.status_code})。"
                    "'make token' でトークンを作り直してください。"
                )
        except requests.RequestException:
            pass
        print("NetBox の起動を待っています ...", flush=True)
        time.sleep(5)
    sys.exit("NetBox API に接続できませんでした。")


class Seeder:
    def __init__(self, nb: pynetbox.api) -> None:
        self.nb = nb
        self.site = None
        self.device_type = None
        self.role = None

    def log(self, message: str) -> None:
        print(f"  {message}")

    def setup_site(self) -> None:
        site = self.nb.dcim.sites.get(slug=SITE["slug"])
        if site is None:
            site = self.nb.dcim.sites.create(**SITE)
            self.log(f"site を作成: {site.name}")
        self.site = site

        manufacturer = self.nb.dcim.manufacturers.get(slug="vyos")
        if manufacturer is None:
            manufacturer = self.nb.dcim.manufacturers.create(
                name="VyOS", slug="vyos", description="VyOS Networks"
            )
            self.log("manufacturer を作成: VyOS")

        device_type = self.nb.dcim.device_types.get(slug="vyos-1-5")
        if device_type is None:
            device_type = self.nb.dcim.device_types.create(
                manufacturer=manufacturer.id,
                model="VyOS 1.5",
                slug="vyos-1-5",
                u_height=1,
            )
            self.log("device type を作成: VyOS 1.5")
        self.device_type = device_type

        rir = self.nb.ipam.rirs.get(slug="private-asn")
        if rir is None:
            rir = self.nb.ipam.rirs.create(
                name="Private ASN", slug="private-asn", is_private=True
            )
            self.log("RIR を作成: Private ASN")

        role = self.nb.dcim.device_roles.get(slug="router")
        if role is None:
            role = self.nb.dcim.device_roles.create(
                name="router", slug="router", color="2196f3", vm_role=False
            )
            self.log("device role を作成: router")
        self.role = role
        self.rir = rir

    def setup_routers(self) -> dict[str, dict]:
        routers: dict[str, dict] = {}
        for spec in ROUTERS:
            device = self.nb.dcim.devices.get(name=spec["name"], site_id=self.site.id)
            if device is None:
                device = self.nb.dcim.devices.create(
                    name=spec["name"],
                    site=self.site.id,
                    device_type=self.device_type.id,
                    role=self.role.id,
                    status="active",
                    description=f"VyOS eBGP router (AS{spec['asn']})",
                )
                self.log(f"device を作成: {spec['name']}")
            else:
                self.log(f"device は既存: {spec['name']}")

            # Device-local config context.  The API exposes it merged into
            # the read-only `config_context` field, which is what Ansible reads.
            context = {"bgp": {"asn": spec["asn"], "router_id": spec["router_id"]}}
            if device.local_context_data != context:
                device.update({"local_context_data": context})

            asn = self.nb.ipam.asns.get(asn=spec["asn"])
            if asn is None:
                asn = self.nb.ipam.asns.create(
                    asn=spec["asn"],
                    rir=self.rir.id,
                    description=f"BGP Lab {spec['name']}",
                )
                self.log(f"ASN を作成: AS{spec['asn']}")

            interfaces = self.ensure_interfaces(device, spec)
            mgmt_ip = self.ensure_ip(spec["mgmt"], interfaces["eth0"])
            device.update({"primary_ip4": mgmt_ip.id})
            for name, address in spec["interfaces"].items():
                self.ensure_ip(address, interfaces[name])
            self.ensure_ip(f"{spec['router_id']}/32", interfaces["lo"])

            routers[spec["name"]] = {"device": device, "asn": asn, "spec": spec}
        return routers

    def ensure_interfaces(self, device, spec: dict) -> dict:
        interfaces = {}
        definitions = {
            "eth0": ("1000base-t", True, "management network"),
            "lo": ("virtual", False, "BGP router-id / loopback"),
        }
        for name in spec["interfaces"]:
            definitions[name] = ("1000base-t", False, "containerlab point-to-point link")

        for name, (iface_type, mgmt_only, description) in definitions.items():
            interface = self.nb.dcim.interfaces.get(device_id=device.id, name=name)
            if interface is None:
                interface = self.nb.dcim.interfaces.create(
                    device=device.id,
                    name=name,
                    type=iface_type,
                    mgmt_only=mgmt_only,
                    description=description,
                )
                self.log(f"  interface を作成: {device.name}:{name}")
            interfaces[name] = interface
        return interfaces

    def ensure_ip(self, address: str, interface):
        ip = self.nb.ipam.ip_addresses.get(address=address)
        if ip is not None:
            # Keep the address attached to the interface this script expects.
            if ip.assigned_object_id != interface.id:
                ip.update(
                    {
                        "assigned_object_type": "dcim.interface",
                        "assigned_object_id": interface.id,
                    }
                )
                self.log(f"  IP を再割当: {address} -> {interface.name}")
            return ip
        try:
            device_name = interface.device.name
        except AttributeError:
            device_name = ""
        ip = self.nb.ipam.ip_addresses.create(
            address=address,
            status="active",
            assigned_object_type="dcim.interface",
            assigned_object_id=interface.id,
            description=f"{device_name} {interface.name}".strip(),
        )
        self.log(f"  IP を作成: {address} -> {interface.name}")
        return ip

    def setup_peer_group(self):
        group = self.nb.plugins.bgp.peer_group.get(name="PG-EBGP-LAB")
        if group is None:
            group = self.nb.plugins.bgp.peer_group.create(
                name="PG-EBGP-LAB",
                description="eBGP practice peer group (documentation only)",
            )
            self.log("peer group を作成: PG-EBGP-LAB")
        return group

    def setup_sessions(self, routers: dict[str, dict], peer_group) -> None:
        for local_name, remote_name, local_addr, remote_addr in SESSIONS:
            local = routers[local_name]
            remote = routers[remote_name]
            local_ip = self.nb.ipam.ip_addresses.get(address=local_addr)
            remote_ip = self.nb.ipam.ip_addresses.get(address=remote_addr)
            if local_ip is None or remote_ip is None:
                sys.exit(f"IP が見つかりません: {local_addr} / {remote_addr}")

            name = f"{local_name}-{remote_name}"
            payload = {
                "name": name,
                "device": local["device"].id,
                "local_address": local_ip.id,
                "local_as": local["asn"].id,
                "remote_address": remote_ip.id,
                "remote_as": remote["asn"].id,
                "peer_group": peer_group.id,
                "status": "active",
                "description": f"{local_name} <-> {remote_name} eBGP",
                "max_prefixes": 100,
            }
            session = self.nb.plugins.bgp.session.get(name=name)
            if session is None:
                self.nb.plugins.bgp.session.create(**payload)
                self.log(f"BGP session を作成: {name} ({local_addr} -> {remote_addr})")
            else:
                session.update(payload)

    def run(self) -> None:
        self.setup_site()
        routers = self.setup_routers()
        peer_group = self.setup_peer_group()
        self.setup_sessions(routers, peer_group)


def main() -> None:
    load_env()
    url = os.environ.get("NETBOX_URL", "http://127.0.0.1:8000").rstrip("/")
    token = os.environ.get("NETBOX_TOKEN", "")
    if not token:
        sys.exit("NETBOX_TOKEN が空です。'make token' を実行してください。")

    wait_for_netbox(url, token)
    nb = pynetbox.api(url, token=token, threading=True)
    nb.http_session.verify = False

    print(f"NetBox ({url}) にラボデータを投入します")
    Seeder(nb).run()
    print()
    print("完了しました。")
    print(f"  NetBox UI : {url}/")
    print("  BGP Peers : Plugins > BGP > Sessions")
    print("  次の手順  : make render  (設定生成のみ) / make sync (VyOS へ反映)")


if __name__ == "__main__":
    main()
