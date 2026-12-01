from unittest.mock import Mock, patch
import sys

import desktop


def test_desktop_uses_free_port_and_stops_its_server():
    process = Mock()
    process.poll.return_value = None
    with patch.object(sys, 'argv', ['desktop.py', '--port', '7860']), \
         patch.object(desktop, '_port_free', side_effect=[False, True]), \
         patch.object(desktop, '_start_server', return_value=process) as start, \
         patch.object(desktop, '_wait_ready', return_value=True), \
         patch.object(desktop, '_open_window', return_value=0) as window:
        assert desktop.main() == 0
    start.assert_called_once_with(7861)
    window.assert_called_once_with(7861)
    process.terminate.assert_called_once()
    process.wait.assert_called_once()


def test_desktop_stops_server_when_startup_fails():
    process = Mock()
    process.poll.return_value = None
    with patch.object(sys, 'argv', ['desktop.py']), \
         patch.object(desktop, '_port_free', return_value=True), \
         patch.object(desktop, '_start_server', return_value=process), \
         patch.object(desktop, '_wait_ready', return_value=False):
        assert desktop.main() == 1
    process.terminate.assert_called_once()


def test_desktop_does_not_open_a_browser_if_window_is_unavailable():
    with patch.dict(sys.modules, {'webview': None}), \
         patch('webbrowser.open') as browser:
        assert desktop._open_window(7860) == 1
    browser.assert_not_called()
