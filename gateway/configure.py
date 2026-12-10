"""Fill in gateway/.env and the gateway part of brain/.env in one step (standard library only: any Python 3.10+).

    python gateway\\configure.py                       this laptop's IP, a new key pair (or keep the existing one)
    python gateway\\configure.py --ip 10.20.30.40       a given IP (e.g. the gateway server's private IP)
    python gateway\\configure.py --cube 10.1.2.0/28     who may send calls (CUBE's addresses or subnets)
    python gateway\\configure.py --native               the brain runs with Python, not Docker: also sets LIVEKIT_URL

What it does:
  gateway/.env  GATEWAY_IP; LIVEKIT_API_KEY / LIVEKIT_API_SECRET (made once, then kept); CUBE_ADDRESSES (default: this
                laptop's /24 subnet plus Docker's 172.16.0.0/12, so the test call and a softphone on the same network
                are accepted)
  brain/.env    the SAME key pair (the brain's Pipecat engine reads it there); with --native also LIVEKIT_URL=ws://127.0.0.1:7880
                (in Docker, compose.yaml sets LIVEKIT_URL itself)

Other lines and comments in both files are kept. Secrets are never printed. Run it again when the laptop changes
network (the IP changes), then restart the gateway: cd gateway; docker compose up -d. After changing CUBE_ADDRESSES,
run setup_trunk.py again (gateway/README.md).
"""

import argparse
import ipaddress
import re
import secrets
import socket
from pathlib import Path

HERE = Path(__file__).resolve().parent
GATEWAY_ENV, EXAMPLE, BRAIN_ENV = HERE / ".env", HERE / ".env.example", HERE.parent / "brain" / ".env"
DOCKER_NETS = "172.16.0.0/12"


def lan_ip() -> str:
    """The IPv4 this machine uses to reach the network (no packet is sent: a UDP 'connect' only picks the route)."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]


def read(path: Path) -> dict[str, str]:
    out = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            m = re.match(r"\s*([A-Z_][A-Z0-9_]*)\s*=\s*(.*?)\s*(?:#.*)?$", line)
            if m:
                out[m.group(1)] = m.group(2)
    return out


def write(path: Path, values: dict[str, str], template: Path | None = None) -> None:
    """Set each KEY: replace its line (or its commented-out example line), else append it. Everything else stays."""
    text = path.read_text(encoding="utf-8") if path.exists() else (template.read_text(encoding="utf-8") if template else "")
    lines = text.splitlines()
    for key, value in values.items():
        pattern = re.compile(rf"^\s*#?\s*{key}\s*=")
        hit = next((i for i, line in enumerate(lines) if pattern.match(line) and not line.lstrip().startswith("#")), None)
        if hit is None:
            hit = next((i for i, line in enumerate(lines) if pattern.match(line)), None)
        if hit is None:
            lines.append(f"{key}={value}")
        else:
            lines[hit] = f"{key}={value}"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ip", help="GATEWAY_IP (default: this machine's LAN IPv4)")
    ap.add_argument("--cube", help="CUBE_ADDRESSES, comma-separated IPs or subnets (default: this /24 + Docker's)")
    ap.add_argument("--native", action="store_true", help="the brain runs with Python on this machine: set LIVEKIT_URL")
    ap.add_argument("--new-keys", action="store_true", help="make a new key pair even if one exists")
    a = ap.parse_args()

    ip = a.ip or lan_ip()
    ipaddress.IPv4Address(ip)  # a typo stops here
    current = read(GATEWAY_ENV)
    key, secret = current.get("LIVEKIT_API_KEY", ""), current.get("LIVEKIT_API_SECRET", "")
    made = a.new_keys or not (key and secret)
    if made:
        key, secret = "AU" + secrets.token_hex(6), secrets.token_urlsafe(32)
    cube = a.cube or current.get("CUBE_ADDRESSES", "")
    if not a.cube and cube in ("", "192.168.1.0/24"):  # empty or still the example's value
        cube = f"{ipaddress.ip_network(f'{ip}/24', strict=False)},{DOCKER_NETS}"
    for part in cube.split(","):
        ipaddress.ip_network(part.strip(), strict=False)

    write(GATEWAY_ENV, {"GATEWAY_IP": ip, "LIVEKIT_API_KEY": key, "LIVEKIT_API_SECRET": secret, "CUBE_ADDRESSES": cube},
          template=EXAMPLE)
    brain = {"LIVEKIT_API_KEY": key, "LIVEKIT_API_SECRET": secret}
    if a.native:
        brain["LIVEKIT_URL"] = "ws://127.0.0.1:7880"
    write(BRAIN_ENV, brain)

    print(f"gateway/.env  GATEWAY_IP={ip}  CUBE_ADDRESSES={cube}  key pair {'made' if made else 'kept'} ({key[:4]}…)")
    print(f"brain/.env    the same key pair{' and LIVEKIT_URL=ws://127.0.0.1:7880' if a.native else ''}")
    print("Next: cd gateway; docker compose up -d   (then setup_trunk.py if the trunk is new or CUBE_ADDRESSES changed;")
    print("      restart the brain so it reads the key pair)")


if __name__ == "__main__":
    main()
