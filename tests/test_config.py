import pytest

from cat_detect.config import load_config


def write(tmp_path, text):
    p = tmp_path / "c.yaml"
    p.write_text(text, encoding="utf-8")
    return p


def test_defaults_are_safe():
    cfg = load_config(None)
    assert cfg.spray.mode == "dry_run"
    assert cfg.decision.block_labels == ["person"]


def test_env_expansion(tmp_path, monkeypatch):
    monkeypatch.setenv("TAPO_PASSWORD", "p@ss:w/rd")
    cfg = load_config(write(tmp_path, "source:\n  type: rtsp\n  rtsp_host: 10.0.0.2\n  rtsp_password: ${TAPO_PASSWORD}\n  rtsp_user: ${TAPO_USER:-admin}\n"))
    assert cfg.source.rtsp_password == "p@ss:w/rd"
    assert cfg.source.rtsp_user == "admin"


def test_unknown_key_is_an_error(tmp_path):
    with pytest.raises(ValueError, match="cooldown"):
        load_config(write(tmp_path, "decision:\n  cooldown: 10\n"))


def test_invalid_hits(tmp_path):
    with pytest.raises(ValueError):
        load_config(write(tmp_path, "decision:\n  window_frames: 2\n  required_hits: 3\n"))


def test_example_config_loads():
    from pathlib import Path

    cfg = load_config(Path(__file__).resolve().parents[1] / "config.example.yaml")
    assert cfg.source.type == "esp32"
