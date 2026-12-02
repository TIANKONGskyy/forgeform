import json
import sys
from pathlib import Path

import pytest
from tools.fetch_bundle import run_bundle, validate_manifest


def _fake_fetcher(tmp_path):
    path = tmp_path / 'fake_fetch.py'
    path.write_text('''import argparse,json,os,time\np=argparse.ArgumentParser(); p.add_argument("--repo"); p.add_argument("--dest"); p.add_argument("--threads"); p.add_argument("--file-workers"); p.add_argument("--include",action="append"); p.add_argument("--exclude",action="append"); a=p.parse_args()\nwith open(os.environ["FF_BUNDLE_TEST_LOG"],"a",encoding="utf-8") as f: f.write(a.repo+" start "+str(time.time())+"\\n")\nprint("FF_PROGRESS_JSON "+json.dumps({"completed":0,"total":1,"failed":0,"active":["weights"]}),flush=True)\ntime.sleep(.4)\nwith open(os.environ["FF_BUNDLE_TEST_LOG"],"a",encoding="utf-8") as f: f.write(a.repo+" end "+str(time.time())+"\\n")\nprint("FF_PROGRESS_JSON "+json.dumps({"completed":1,"total":1,"failed":0,"active":[]}),flush=True)\nraise SystemExit(2 if a.repo == "bad" else 0)\n''', encoding='utf-8')
    return path


def test_bundle_runs_repositories_concurrently_and_aggregates_progress(tmp_path, monkeypatch, capsys):
    script = _fake_fetcher(tmp_path)
    log = tmp_path / 'timeline'; monkeypatch.setenv('FF_BUNDLE_TEST_LOG', str(log))
    items = [{'repo': 'one', 'dest': str(tmp_path / 'one')}, {'repo': 'two', 'dest': str(tmp_path / 'two')}]
    assert run_bundle(items, executable=sys.executable, script=script) == 0
    entries = [line.split() for line in log.read_text().splitlines()]
    starts = [float(x[2]) for x in entries if x[1] == 'start']
    ends = [float(x[2]) for x in entries if x[1] == 'end']
    assert max(starts) < min(ends)
    progress = [json.loads(line.split(' ', 1)[1]) for line in capsys.readouterr().out.splitlines() if line.startswith('FF_PROGRESS_JSON ')]
    assert progress[-1]['total'] == progress[-1]['completed'] == 2
    assert progress[-1]['preparing'] == 0 and progress[-1]['failed'] == 0


def test_bundle_failure_prevents_success(tmp_path, monkeypatch):
    script = _fake_fetcher(tmp_path)
    monkeypatch.setenv('FF_BUNDLE_TEST_LOG', str(tmp_path / 'timeline'))
    items = [{'repo': 'ok', 'dest': str(tmp_path / 'one')}, {'repo': 'bad', 'dest': str(tmp_path / 'two')}]
    assert run_bundle(items, executable=sys.executable, script=script) == 1


def test_bundle_rejects_overlapping_destination_roots(tmp_path):
    with pytest.raises(ValueError, match='互相包含'):
        validate_manifest([{'repo': 'one', 'dest': str(tmp_path / 'models')},
                           {'repo': 'two', 'dest': str(tmp_path / 'models' / 'nested')}])
