from backend import describer
from backend.conversation import _negative_prompt


def test_framing_survives_long_prompt_and_white_background():
    result = describer._ensure_clean_background(describer._ensure_subject_framing('subject ' * 300))
    assert 'centered composition' in result
    assert 'entire subject visible' in result
    assert len(result) <= 900
    assert result.endswith(describer._BG_SUFFIX) or result.endswith(describer._SHORT_BG_SUFFIX)


def test_custom_negative_preserves_builtin_defect_guard():
    default = _negative_prompt({}, 'a person')
    combined = _negative_prompt({'negative_prompt': 'purple hat'}, 'a person')
    assert default in combined
    assert 'purple hat' in combined


def test_subject_framing_is_early_and_idempotent():
    source = 'a ceramic fox, ' + 'ornate detail, ' * 100
    framed = describer._ensure_subject_framing(source)
    assert framed.index('centered composition') < 30
    assert describer._ensure_subject_framing(framed) == framed


def test_explicit_multiple_subjects_and_anatomy_are_not_negated():
    from backend.prompt_enhance import negative_for
    assert 'multiple objects' not in negative_for('两只猫')
    assert 'multiple heads' not in negative_for('一个三头机器人')
    assert 'three legs' not in negative_for('三条腿的狐狸')
    assert 'multiple heads' in negative_for('一只猫')


def test_fallback_retains_subject_color_and_material():
    prompt = describer._safe_english_template('蓝色陶瓷马克杯')
    assert 'blue' in prompt
    assert 'ceramic' in prompt
    assert 'mug' in prompt


def test_generic_figurine_does_not_replace_cat_subject():
    prompt = describer._safe_english_template('蓝色站立的猫摆件')
    assert 'cat' in prompt and 'blue' in prompt


def test_background_color_is_not_applied_to_subject():
    prompt = describer._safe_english_template('一只站立的蓝色陶瓷猫摆件，完整主体，白色背景')
    assert prompt.startswith('blue ceramic cat')
    assert 'white' not in prompt.split(',')[0]


def test_style_cleanup_preserves_subject_in_same_clause():
    result = describer._remove_unrequested_abstraction('sleek blue cat figurine, four legs', '蓝猫摆件')
    assert 'cat' in result and 'sleek' not in result


def test_sd15_uses_token_budget_and_reserves_white_background():
    from backend.backends.direct import _fit_sd15_prompt
    class Tokenizer:
        model_max_length = 12
        def num_special_tokens_to_add(self, pair=False): return 2
        def encode(self, text, **kwargs): return text.replace(',', '').split()
        def decode(self, tokens, **kwargs): return ' '.join(tokens)
    tokenizer = Tokenizer()
    source = 'blue cat, ' + 'detailed fur ' * 30 + ', white background'
    result = _fit_sd15_prompt(source, tokenizer)
    assert 'blue cat' in result and 'white background' in result
    assert len(tokenizer.encode(result)) <= 10


def test_explicit_multiple_subject_prompt_not_forced_single():
    from backend.prompt_enhance import requests_multiple_subjects
    zh = '两只猫'
    assert requests_multiple_subjects(zh)
    result = describer._strip_negations('two cats on a plain background', force_single=False)
    assert result.startswith('two cats')


def test_explicit_exclusion_is_preserved_in_negative_prompt():
    from backend.prompt_enhance import negative_for
    assert 'wings' in negative_for('一个不要翅膀的机器人')


def test_unrequested_abstraction_removed_but_explicit_style_preserved():
    source = 'stainless steel cat figurine, sleek modern design, clean lines, four legs'
    assert 'sleek modern design' not in describer._remove_unrequested_abstraction(source, '不锈钢猫摆件')
    assert 'four legs' in describer._remove_unrequested_abstraction(source, '不锈钢猫摆件')
    assert describer._remove_unrequested_abstraction(source, '极简抽象猫') == source


def test_recognizable_cat_features_honor_exclusions():
    from backend.prompt_enhance import recognizable_structure
    result = recognizable_structure('不锈钢猫摆件，不要尾巴')
    assert 'cat ears' in result and 'eyes' in result
    assert 'tail' not in result


def test_distilled_pipeline_without_negative_input_is_supported():
    from backend.backends.direct import _accepts_negative_prompt
    class Distilled:
        def __call__(self, prompt, guidance_scale=4.5):
            pass
    class Standard:
        def __call__(self, prompt, negative_prompt=None):
            pass
    assert not _accepts_negative_prompt(Distilled())
    assert _accepts_negative_prompt(Standard())
def test_standing_or_cartoon_cat_is_not_automatically_bipedal():
    from backend.prompt_enhance import anatomy_clause
    for prompt in ('a cat standing', '一只站立的猫', 'cartoon cat'):
        assert 'four legs' in anatomy_clause(prompt)
    assert 'two arms and two legs' in anatomy_clause('一只拟人狐狸')

