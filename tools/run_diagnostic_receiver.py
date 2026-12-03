"""Start the local receiver using this Windows user's private token file."""
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.diagnostic_receiver import make_server

directory = Path(os.environ['LOCALAPPDATA']) / 'ForgeFormDiagnostics'
token = (directory / 'upload-token.txt').read_text(encoding='ascii').strip()
server = make_server('127.0.0.1', 18761, directory, token)
try:
    server.serve_forever()
finally:
    server.server_close()
