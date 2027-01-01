"""Static supply-chain/container policy checks for Dockerfiles, compose and env examples."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _text(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def test_dockerfiles_non_root_and_no_fallback_install():
    hub = _text("hub/Dockerfile")
    emb = _text("embedder/Dockerfile")
    assert "|| npm install" not in hub
    assert re.search(r"^USER\s+10001", hub, re.M)
    assert "--forwarded-allow-ips" not in hub
    assert " age" in hub
    assert re.search(r"^USER\s+10001", emb, re.M)


def test_compose_hardening_and_required_secrets():
    compose = _text("docker-compose.yml")
    assert "cap_drop: [ALL]" in compose
    assert "no-new-privileges:true" in compose
    assert "read_only: true" in compose
    assert "internal: true" in compose
    assert "S3_ACCESS_KEY:-hub" not in compose
    for required in ("EMBEDDER_TOKEN:?", "MEDIA_BLOB_TOKEN:?", "BACKUP_AGE_RECIPIENT:?"):
        assert required in compose
    assert "hub-backups:/backups" in compose
    assert "FORWARDED_ALLOW_IPS" in compose
    assert "alpha" not in compose
    assert "@sha256:" in compose
    assert "127.0.0.1:9001:9001" in compose


def test_env_and_config_have_no_placeholder_secrets():
    env = _text(".env.example")
    assert "change-me" not in env
    assert "POSTGRES_PASSWORD=\n" in env or "POSTGRES_PASSWORD=" in env
    assert "chmod 600" in env
    cfg = _text("config.example.yaml")
    assert "security:" in cfg and "assistant:" in cfg
