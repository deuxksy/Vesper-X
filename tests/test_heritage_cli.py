"""heritage CLI — vesper heritage 커맨드와 dispatch 후 자동 트리거."""
from unittest.mock import patch
from typer.testing import CliRunner
from vesper_x.cli import app

runner = CliRunner()

ITEM = {"url": "https://a.b/f.zip", "direct_url": "https://a.b/f.zip",
        "post_url": "https://a.b/post", "note": "album"}

REPORT = {"dry_run": True, "moved": 0, "extracted": 0, "garbage": 0,
          "skipped": 0, "failed": 0, "plan": []}


def test_dispatch_has_no_heritage_flag():
    result = runner.invoke(app, ["dispatch", "--help"])
    assert "--no-heritage" in result.output


def test_heritage_command_registered():
    result = runner.invoke(app, ["heritage", "--help"])
    assert "status" in result.output and "process" in result.output


def test_heritage_process_dry_run_invokes():
    with patch("vesper_x.cli.HeritageArchive") as arch:
        arch.return_value.process.return_value = REPORT
        result = runner.invoke(app, ["heritage", "process", "--dry-run"])
        assert result.exit_code == 0
        arch.return_value.process.assert_called_once_with(dry_run=True)


def test_dispatch_triggers_heritage_by_default():
    with patch("vesper_x.cli.ModelRegistry") as reg, \
            patch("vesper_x.cli.Aria2Dispatcher") as disp, \
            patch("vesper_x.cli.MediafireResolver"), \
            patch("vesper_x.cli.HeritageArchive") as arch:
        reg.return_value.pending_collects.return_value = [ITEM]
        disp.return_value.waiting_count.return_value = 0
        disp.return_value.dispatch.return_value = "gid1"
        result = runner.invoke(app, ["dispatch"])
        assert result.exit_code == 0
        arch.return_value.process.assert_called_once_with(dry_run=False)


def test_dispatch_no_heritage_flag_skips_trigger():
    with patch("vesper_x.cli.ModelRegistry") as reg, \
            patch("vesper_x.cli.Aria2Dispatcher") as disp, \
            patch("vesper_x.cli.MediafireResolver"), \
            patch("vesper_x.cli.HeritageArchive") as arch:
        reg.return_value.pending_collects.return_value = [ITEM]
        disp.return_value.waiting_count.return_value = 0
        disp.return_value.dispatch.return_value = "gid1"
        result = runner.invoke(app, ["dispatch", "--no-heritage"])
        assert result.exit_code == 0
        arch.assert_not_called()


def test_dispatch_empty_queue_skips_trigger():
    with patch("vesper_x.cli.ModelRegistry") as reg, \
            patch("vesper_x.cli.Aria2Dispatcher"), \
            patch("vesper_x.cli.MediafireResolver"), \
            patch("vesper_x.cli.HeritageArchive") as arch:
        reg.return_value.pending_collects.return_value = []
        result = runner.invoke(app, ["dispatch"])
        assert result.exit_code == 0
        arch.assert_not_called()