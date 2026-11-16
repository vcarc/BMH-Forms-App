"""Scheduler startup and graceful signals without services or background jobs."""
import os
import signal
from unittest.mock import MagicMock, patch
import pytest
import run_scheduler

@pytest.fixture
def process(tmp_path, monkeypatch):
    marker = tmp_path / 'ready'
    monkeypatch.setattr(run_scheduler, 'READY_FILE', marker)
    with patch('app.create_app', return_value=MagicMock()) as factory, patch('app.extensions.scheduler') as scheduler, patch('run_scheduler.Event') as event, patch('run_scheduler.signal.signal') as register:
        yield marker, factory, scheduler, event.return_value, register

@pytest.mark.parametrize('termination', [signal.SIGTERM, signal.SIGINT])
def test_signals_finish_running_jobs(process, termination):
    marker, factory, scheduler, event, register = process
    scheduler.running = True
    def stop_when_waiting():
        # The healthcheck finds the scheduler through the process id in this file.
        assert marker.read_text() == str(os.getpid())
        assert marker.exists()
        assert marker.stat().st_mode & 0o777 == 0o600
        dict(call.args for call in register.call_args_list)[termination](termination, None)
    event.wait.side_effect = stop_when_waiting
    run_scheduler.main()
    factory.assert_called_once_with()
    event.set.assert_called_once_with()
    scheduler.shutdown.assert_called_once_with(wait=True)
    assert not marker.exists()

def test_failed_scheduler_clears_stale_readiness(process, capsys):
    marker, _, scheduler, event, _ = process
    marker.touch()
    scheduler.running = False
    with pytest.raises(SystemExit) as caught:
        run_scheduler.main()
    assert caught.value.code == 1
    assert 'Scheduler did not start' in capsys.readouterr().err
    event.wait.assert_not_called()
    assert not marker.exists()

def test_configuration_failure_is_visible(process):
    marker, factory, _, event, _ = process
    factory.side_effect = RuntimeError('Missing production parameter')
    with pytest.raises(RuntimeError, match='Missing production parameter'):
        run_scheduler.main()
    event.wait.assert_not_called()
    assert not marker.exists()
