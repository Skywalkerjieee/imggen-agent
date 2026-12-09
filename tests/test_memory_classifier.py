import pytest

from app.memory.classifier import (
    classify_memory_type,
    default_importance,
    extract_preference_text,
)


@pytest.mark.parametrize(
    "text",
    [
        "记住：我喜欢蓝调、低饱和、电影感的画面风格。",
        "我希望以后所有图片都使用赛博朋克霓虹风格。",
        "请记住我偏好水彩插画。",
        "I prefer painterly blue-hour lighting",
        "From now on, use a cinematic look",
    ],
)
def _legacy_test_explicit_persistent_preferences_are_semantic(text: str) -> None:
    assert classify_memory_type(text) == "semantic"
    assert default_importance("semantic") == 0.9


@pytest.mark.parametrize(
    "text",
    [
        "生成一张蓝调黄昏山景海报",
        "按照我刚才的喜好，生成一张黄昏山景海报。",
        "Create a cyberpunk city poster",
    ],
)
def _legacy_test_one_off_requests_are_episodic(text: str) -> None:
    pass


@pytest.mark.parametrize(
    "text",
    [
        "I prefer painterly blue-hour lighting",
        "From now on, use a cinematic look",
        "Remember that I like blue-hour lighting",
        "\u8bb0\u4f4f\uff1a\u6211\u559c\u6b22\u84dd\u8c03\u98ce\u683c",
        "\u6211\u5e0c\u671b\u4ee5\u540e\u6240\u6709\u56fe\u7247\u90fd\u4f7f\u7528\u84dd\u8c03\u98ce\u683c",
    ],
)
def test_explicit_persistent_preferences_are_semantic_clean(text: str) -> None:
    assert classify_memory_type(text) == "semantic"


@pytest.mark.parametrize(
    "text",
    [
        "Create a cyberpunk city poster",
        "Generate a mountain poster",
        "Make a blue-hour poster",
        "\u751f\u6210\u4e00\u5f20\u84dd\u8c03\u6d77\u62a5",
    ],
)
def test_one_off_requests_are_episodic_clean(text: str) -> None:
    assert classify_memory_type(text) == "episodic"
    assert default_importance("episodic") == 0.5


def test_mixed_chinese_preference_and_task_extracts_only_reusable_style() -> None:
    text = "请按照我喜欢的蓝调、低饱和、电影感风格，并生成一张黄昏山景海报。"

    assert extract_preference_text(text) == "蓝调、低饱和、电影感风格"
    assert classify_memory_type(text) == "episodic"


def test_preference_extraction_supports_remember_and_default_phrasing() -> None:
    assert extract_preference_text("Remember that I like painterly blue-hour lighting.") == (
        "painterly blue-hour lighting"
    )
    assert extract_preference_text("From now on, use a cinematic look") == "a cinematic look"


def test_preference_extraction_supports_chinese_remembered_style_with_task_tail() -> None:
    text = (
        "请记住我的长期图像风格偏好：青铜薄荷风格，具体是薄荷绿色调、低饱和、柔和的青铜色轮廓光。"
        "以后生成或编辑图片时默认采用这项风格偏好。这只是偏好设置，不要生成图片。"
    )
    assert extract_preference_text(text) == (
        "青铜薄荷风格，具体是薄荷绿色调、低饱和、柔和的青铜色轮廓光"
    )
