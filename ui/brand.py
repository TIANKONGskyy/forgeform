"""Shared, offline interaction feedback for Studio and the Gradio workspace."""
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=1)
def brand_head():
    root = Path(__file__).parent
    css = (root / 'brand.css').read_text(encoding='utf-8')
    script = (root / 'brand.js').read_text(encoding='utf-8')
    return f'<style id="ff-brand-style">{css}</style><script>{script}</script>'
