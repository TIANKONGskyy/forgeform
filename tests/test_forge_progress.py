from ui.pure import ring_html


def test_forge_progress_is_honest_and_has_live_clock(monkeypatch):
    import backend.timings as timings
    monkeypatch.setattr(timings, "samples", lambda stage: 0)
    html = ring_html("image_512")
    assert 'data-forge-start=' in html
    assert '进度暂不可量化' in html
    assert '铸' in html and 'aria-valuenow' not in html
    assert '暂无耗时样本' in html


def test_completed_progress_reports_time_without_claiming_success():
    html = ring_html("image_512", elapsed=12, done=True)
    assert '实际耗时' in html and '请查看结果确认是否成功' in html
    assert 'data-forge-start=' not in html
