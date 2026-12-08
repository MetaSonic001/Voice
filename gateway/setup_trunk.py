"""Tell the gateway which calls to accept and where to put them. Run once after `docker compose up -d`, and again
whenever CUBE's addresses or the numbers change (it replaces its own trunk and rule; nothing else is touched).

    pipecat\\.venv\\Scripts\\python gateway\\setup_trunk.py            create (or replace) the trunk and the rule
    pipecat\\.venv\\Scripts\\python gateway\\setup_trunk.py --show     list what the gateway has now

It creates:
  - an inbound trunk "au-cube": calls are accepted only from CUBE_ADDRESSES (IPs or subnets), optionally only to
    PHONE_NUMBERS; audio encryption per SIP_MEDIA_ENCRYPTION;
  - a dispatch rule "au-calls": every call gets its own new room "call-<number dialled>_<random>". The caller's number is not in
    the room name (it would end up in logs); Pipecat reads it from the caller's SIP attributes instead.

Settings come from gateway/.env (see .env.example), then the environment. Needs the livekit-api package, which the
Pipecat service already has (pipecat/requirements.txt). LIVEKIT_URL defaults to the gateway on this machine.
"""

import argparse
import asyncio
import os
from pathlib import Path

from livekit import api

HERE = Path(__file__).resolve().parent
TRUNK, RULE = "au-cube", "au-calls"
ENCRYPTION = {"disable": api.SIPMediaEncryption.SIP_MEDIA_ENCRYPT_DISABLE,
              "allow": api.SIPMediaEncryption.SIP_MEDIA_ENCRYPT_ALLOW,
              "require": api.SIPMediaEncryption.SIP_MEDIA_ENCRYPT_REQUIRE}


def settings() -> dict[str, str]:
    """gateway/.env, then the environment on top (plain KEY=value lines; # starts a comment)."""
    out: dict[str, str] = {}
    env = HERE / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip()
    out.update({k: v for k, v in os.environ.items() if k in out or k.startswith(("LIVEKIT_", "CUBE_", "PHONE_", "SIP_"))})
    return out


def split(value: str) -> list[str]:
    return [x.strip() for x in (value or "").split(",") if x.strip()]


async def show(lk: api.LiveKitAPI) -> None:
    trunks = (await lk.sip.list_inbound_trunk(api.ListSIPInboundTrunkRequest())).items
    rules = (await lk.sip.list_dispatch_rule(api.ListSIPDispatchRuleRequest())).items
    for t in trunks:
        print(f"trunk {t.name or '-':10} {t.sip_trunk_id}  from {list(t.allowed_addresses) or 'anyone'}"
              f"  numbers {list(t.numbers) or 'any'}  encryption {api.SIPMediaEncryption.Name(t.media_encryption)}")
    for r in rules:
        print(f"rule  {r.name or '-':10} {r.sip_dispatch_rule_id}  trunks {list(r.trunk_ids) or 'all'}")
    if not trunks and not rules:
        print("nothing set up yet")


async def setup(lk: api.LiveKitAPI, s: dict[str, str]) -> None:
    addresses = split(s.get("CUBE_ADDRESSES", ""))
    if not addresses:
        raise SystemExit("set CUBE_ADDRESSES in gateway/.env: without it any SIP sender on the network could call in")
    encryption = s.get("SIP_MEDIA_ENCRYPTION", "allow").lower()
    if encryption not in ENCRYPTION:
        raise SystemExit(f"SIP_MEDIA_ENCRYPTION must be one of {', '.join(ENCRYPTION)}")

    for t in (await lk.sip.list_inbound_trunk(api.ListSIPInboundTrunkRequest())).items:
        if t.name == TRUNK:
            await lk.sip.delete_trunk(api.DeleteSIPTrunkRequest(sip_trunk_id=t.sip_trunk_id))
    for r in (await lk.sip.list_dispatch_rule(api.ListSIPDispatchRuleRequest())).items:
        if r.name == RULE:
            await lk.sip.delete_dispatch_rule(api.DeleteSIPDispatchRuleRequest(sip_dispatch_rule_id=r.sip_dispatch_rule_id))

    trunk = await lk.sip.create_inbound_trunk(api.CreateSIPInboundTrunkRequest(trunk=api.SIPInboundTrunkInfo(
        name=TRUNK, allowed_addresses=addresses, numbers=split(s.get("PHONE_NUMBERS", "")),
        media_encryption=ENCRYPTION[encryption])))
    rule = await lk.sip.create_dispatch_rule(api.CreateSIPDispatchRuleRequest(dispatch_rule=api.SIPDispatchRuleInfo(
        name=RULE, trunk_ids=[trunk.sip_trunk_id],
        # "callee": the room is named after the AU number dialled plus a random part, never the caller's number
        rule=api.SIPDispatchRule(dispatch_rule_callee=api.SIPDispatchRuleCallee(room_prefix="call-", randomize=True)))))
    print(f"trunk {TRUNK}: {trunk.sip_trunk_id} (calls from {', '.join(addresses)})")
    print(f"rule  {RULE}: {rule.sip_dispatch_rule_id} (each call -> its own room call-<number dialled>_<random>)")
    print("Ready. Point CUBE (or a softphone) at sip:<any number>@GATEWAY_IP:5060 and start the Pipecat service with "
          "LIVEKIT_URL set (README.md).")


async def main() -> None:
    ap = argparse.ArgumentParser(description="Set up the gateway's inbound trunk and dispatch rule")
    ap.add_argument("--show", action="store_true", help="only list the trunks and rules the gateway has")
    args = ap.parse_args()
    s = settings()
    key, secret = s.get("LIVEKIT_API_KEY", ""), s.get("LIVEKIT_API_SECRET", "")
    if not key or not secret:
        raise SystemExit("set LIVEKIT_API_KEY and LIVEKIT_API_SECRET in gateway/.env")
    url = s.get("LIVEKIT_URL", "http://127.0.0.1:7880").replace("ws://", "http://", 1).replace("wss://", "https://", 1)
    async with api.LiveKitAPI(url, key, secret) as lk:
        await (show(lk) if args.show else setup(lk, s))


if __name__ == "__main__":
    asyncio.run(main())
