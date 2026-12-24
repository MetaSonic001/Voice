"""The same ports in Docker and without it: a mismatch once pointed `python app.py` at another stack's database (24 Dec)."""
import re

from tests.kit.paths import ROOT


def test_docker_and_python_use_the_same_ports():
    compose = (ROOT / "compose.yaml").read_text(encoding="utf-8")
    ports = {name: re.findall(rf"\$\{{{name}:-(\d+)\}}", compose) for name in ("DB_PORT", "BRAIN_PORT", "UI_PORT")}
    assert {k: set(v) for k, v in ports.items()} == {"DB_PORT": {"5433"}, "BRAIN_PORT": {"8000"}, "UI_PORT": {"3000"}}
    for example in (".env.example", "brain/.env.example"):
        text = (ROOT / example).read_text(encoding="utf-8")
        assert set(re.findall(r"@127\.0\.0\.1:(\d+)/au_voice", text)) == {"5433"}, example
        assert not re.search(r"^#? ?(DB_PORT|BRAIN_PORT|UI_PORT)=", text, re.M), example
