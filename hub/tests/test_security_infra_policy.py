"""Static supply-chain/container policy checks for Dockerfiles, compose and env examples."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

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
    assert "chown -R 10001:10001 /app /models" in emb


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


def test_real_multiarch_digests_and_writable_data_dir():
    compose = _text("docker-compose.yml")
    # rejects placeholder digests such as @sha256:1111.../2222.../3333.../4444...
    assert not re.search(r"@sha256:(\d)\1{63}", compose)
    digests = re.findall(r"@sha256:([0-9a-f]{64})", compose)
    assert len(digests) >= 4 and len(set(digests)) == len(digests)
    for img in (
        "rustfs/rustfs:1.0.0@sha256:",
        "pgvector/pgvector:pg17@sha256:",
        "brainicism/bgutil-ytdlp-pot-provider:2.0.2@sha256:",
        "slskd/slskd:0.26.2@sha256:",
    ):
        assert img in compose
    hub = _text("hub/Dockerfile")
    assert "/data" in hub and "chown -R 10001:10001" in hub
    assert "BACKUP_AGE_IDENTITY:-/data/backup.age.key" in compose
    assert "/backups/backup.age.key" not in compose
    readme = _text("README.md")
    assert "chown -R 10001:10001" in readme
    assert "BACKUP_AGE_IDENTITY" in readme


def _compose() -> dict:
    return yaml.safe_load(_text("docker-compose.yml"))


def _tmpfs_map(service: dict) -> dict[str, dict[str, str]]:
    raw = service.get("tmpfs") or []
    if isinstance(raw, str):
        raw = [raw]
    result: dict[str, dict[str, str]] = {}
    for item in raw:
        path, _, raw_opts = item.partition(":")
        opts: dict[str, str] = {}
        for part in raw_opts.split(","):
            if not part:
                continue
            key, sep, value = part.partition("=")
            opts[key] = value if sep else ""
        result[path] = opts
    return result


def _volumes(service: dict) -> list[str]:
    return [str(v) for v in (service.get("volumes") or [])]


def test_all_services_keep_hardening_baseline():
    compose = _compose()
    services = compose["services"]
    assert set(services) == {"rustfs", "postgres", "hub", "youtube-pot", "slskd", "embedder"}
    for name, svc in services.items():
        assert svc.get("read_only") is True, name
        assert svc.get("cap_drop") == ["ALL"], name
        assert "no-new-privileges:true" in (svc.get("security_opt") or []), name
        # privileged mode or restoring broad capabilities would defeat the hardening
        assert "privileged" not in svc or svc["privileged"] is False, name
        caps = svc.get("cap_add") or []
        assert "ALL" not in caps, name
        for forbidden in ("SYS_ADMIN", "NET_ADMIN", "SYS_PTRACE", "DAC_READ_SEARCH", "SETPCAP", "SYS_CHROOT"):
            assert forbidden not in caps, (name, forbidden)


def test_postgres_has_minimal_entrypoint_capabilities():
    postgres = _compose()["services"]["postgres"]
    # official entrypoint: chmod/chown PGDATA + /run/postgresql, then gosu postgres
    assert set(postgres["cap_add"]) == {"CHOWN", "DAC_OVERRIDE", "FOWNER", "SETGID", "SETUID"}
    tmpfs = _tmpfs_map(postgres)
    assert {"/tmp", "/run/postgresql"} <= set(tmpfs)
    assert "postgres-data:/var/lib/postgresql/data" in _volumes(postgres)


def test_rustfs_has_writable_logs_tmpfs_for_uid_10001():
    rustfs = _compose()["services"]["rustfs"]
    assert not rustfs.get("cap_add")
    tmpfs = _tmpfs_map(rustfs)
    assert "/tmp" in tmpfs and "/logs" in tmpfs
    logs = tmpfs["/logs"]
    # rustfs image runs as 10001; RustFS_OBS_LOG_DIRECTORY defaults to /logs
    assert logs.get("uid") == "10001" and logs.get("gid") == "10001"
    assert logs.get("mode") == "0750" and logs.get("size")
    assert "rustfs-data:/data" in _volumes(rustfs)


def test_hub_writable_tmpfs_and_volumes():
    hub = _compose()["services"]["hub"]
    assert not hub.get("cap_add")
    tmpfs = _tmpfs_map(hub)
    assert "/tmp" in tmpfs and "/run" in tmpfs
    run = tmpfs["/run"]
    assert run.get("uid") == "10001" and run.get("gid") == "10001"
    vols = _volumes(hub)
    for required in (
        "hub-data:/data",
        "hub-backups:/backups",
        "${MUSIC_ROOT}:/music",
        "./config.yaml:/config/config.yaml:ro",
        "soulseek-downloads:/soulseek-downloads",
    ):
        assert required in vols


def test_embedder_writable_only_models_volume():
    embedder = _compose()["services"]["embedder"]
    assert not embedder.get("cap_add")
    tmpfs = _tmpfs_map(embedder)
    assert "/tmp" in tmpfs
    vols = _volumes(embedder)
    assert "embedder-models:/models" in vols
    assert "${MUSIC_ROOT}/library:/music:ro" in vols


def test_slskd_has_executable_dotnet_extraction_tmpfs():
    slskd = _compose()["services"]["slskd"]
    assert not slskd.get("cap_add")
    assert "soulseek" in (slskd.get("profiles") or [])
    tmpfs = _tmpfs_map(slskd)
    assert "/tmp" in tmpfs
    # 0.26 bundle extraction defaults to /.net; Docker tmpfs is noexec unless requested
    assert "/.net" in tmpfs
    assert "exec" in tmpfs["/.net"]
    # extraction is not persisted on the data volume; mode 0700 keeps it private
    assert tmpfs["/.net"].get("mode") == "0700"
    vols = _volumes(slskd)
    assert "slskd-data:/app" in vols and "soulseek-downloads:/downloads" in vols


def test_youtube_pot_read_only_with_tmp():
    pot = _compose()["services"]["youtube-pot"]
    assert not pot.get("cap_add")
    assert "/tmp" in _tmpfs_map(pot)
