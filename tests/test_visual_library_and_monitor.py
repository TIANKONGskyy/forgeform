from backend import asset_ui


def test_visual_assets_groups_only_supported_formats(monkeypatch):
    monkeypatch.setattr(asset_ui, 'choices', lambda: [
        ('Picture', 'C:/work/a.png'), ('Object', 'C:/work/b.glb'),
        ('Other', 'C:/work/report.txt')])
    images, models = asset_ui.visual_assets()
    assert images == [('C:/work/a.png', 'Picture')]
    assert models == [('C:/work/b.glb', 'Object')]


def test_hardware_timer_hides_loading_indicator():
    import inspect
    from ui import hardware_panel
    source = inspect.getsource(hardware_panel.wire)
    assert 'show_progress="hidden"' in source
    assert 'queue=False' in source
