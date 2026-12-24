from cat_detect.cli import main


def test_check_command_with_null_detector(color_images, tmp_path, capsys):
    cfg = tmp_path / "c.yaml"
    cfg.write_text("detector:\n  type: none\n", encoding="utf-8")
    assert main(["check", str(color_images), "-c", str(cfg), "--save-dir", str(tmp_path / "out")]) == 0
    out = capsys.readouterr().out
    assert "12 フレーム中" in out
    assert len(list((tmp_path / "out").glob("*.jpg"))) == 12
