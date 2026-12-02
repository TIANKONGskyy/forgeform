from pathlib import Path
from unittest.mock import MagicMock

from tools import studio


def test_desktop_window_uses_forgeform_icon():
    webview = MagicMock()
    webview.settings = {}
    studio.open_desktop(webview, 'http://127.0.0.1:1234')
    kwargs = webview.start.call_args.kwargs
    assert Path(kwargs['icon']).name == 'icon.ico'
    assert Path(kwargs['icon']).is_file()
