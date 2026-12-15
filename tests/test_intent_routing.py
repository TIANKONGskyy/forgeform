"""Deterministic routing must not steal normal modeling/image requests."""
from backend import agent


def test_forgeform_intent_accepts_explicit_ops_requests():
    cases = {
        "看看铸想现在什么状态": "forgeform_status",
        "检查更新": "forgeform_update",
        "列出最近产物": "forgeform_outputs",
        "给铸想做一次环境体检": "forgeform_doctor",
        "下载一键安装器": "forgeform_download",
        "读取铸想当前配置": "forgeform_config",
        "跑一次铸想产品校验": "forgeform_verify",
    }
    for text, expected in cases.items():
        plan = agent._forgeform_intent(text)
        assert plan, text
        assert plan["actions"][0]["name"] == expected, text


def test_forgeform_intent_does_not_hijack_model_or_image_requests():
    for text in (
        "把颜色更新成蓝色，再出一版",
        "下载模型",
        "生成一个产物",
        "做一个显卡支架",
        "验证一下这个设计",
        "重新配置一下颜色",
        "更新需求：加个防滑纹",
    ):
        assert agent._forgeform_intent(text) is None, text


def test_artifact_intent_does_not_turn_physical_objects_into_office_files():
    for text in (
        "做一个能放A4文档的收纳盒",
        "做一个网站logo形状的钥匙扣",
        "做一个带表格纹的笔筒",
        "做一份报告夹",
        "做一个放报告的支架",
    ):
        assert agent._artifact_intent(text) == "", text


def test_artifact_intent_keeps_real_office_requests():
    assert agent._artifact_intent("做一份给老师汇报的PPT") == "make_pptx"
    assert agent._artifact_intent("做一个公司官网") == "make_website"
    assert agent._artifact_intent("写一份项目报告") == "make_docx"
    assert agent._artifact_intent("生成一个销售表格") == "make_xlsx"
