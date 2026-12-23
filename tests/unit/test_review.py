import pytest

from st_character_card_translate.common import StageError, read_json
from st_character_card_translate.config import ReviewConfig
from st_character_card_translate.phase_review import review
from st_character_card_translate.prompts import REVIEW


WORLD = "data.character_book.entries_000001_000003.json"
TEXT = "data.description.json"


def prepare(root, save_json, name, original, draft, glossary):
    save_json(root / "fields" / name, original)
    save_json(root / "translations" / name, draft)
    save_json(root / "subsets" / name, {
        "glossary": glossary, "keywords_glossary": {"OnlyKey": "关键词"},
    })


def run(root, client, **kwargs):
    return review(
        root / "fields", root / "subsets", root / "translations", root / "review",
        client=client, **kwargs,
    )


def corrections(*changes):
    return {"corrections": [
        {"id": id_, "edit_instruction": "补译原文。", "translation": text}
        for id_, text in changes
    ]}


def test_unchanged_corrections_continue_and_only_pending_sources_match_glossary(
    tmp_path, save_json, entry, fake_client, model_args,
):
    original = [
        entry(42, content="Ailin", keys=["OnlyKey"]), entry(7, content="BETA"),
        entry(105, content="Gamma"),
    ]
    initial = [{**original[0], "keys": ["关键词"]}, original[1], original[2]]
    prepare(tmp_path, save_json, WORLD, original, initial, {"Ailin": "艾琳", "Beta": "贝塔", "Gamma": "伽马"})
    client = fake_client([
        corrections((7, "BETA"), (42, "艾琳")),
        corrections((7, "名称: 贝塔")),
        corrections((7, "贝塔")),
    ])
    result = run(tmp_path, client, **model_args)[0]
    assert [call["temperature"] for call in client.calls] == [0, 0.2, 0.5]
    assert all(call["messages"][0]["content"] == REVIEW for call in client.calls)
    assert [r["glossary"] for r in client.requests] == [
        {"Ailin": "艾琳", "Beta": "贝塔", "Gamma": "伽马"},
        {"Ailin": "艾琳", "Beta": "贝塔"}, {"Beta": "贝塔"},
    ]
    assert client.requests[1]["entries"] == [
        {"id": 42, "source": "Ailin", "translation": "艾琳"},
        {"id": 7, "source": "BETA", "translation": "BETA"},
    ]
    assert client.requests[2]["entries"] == [{"id": 7, "source": "BETA", "translation": "名称: 贝塔"}]
    assert read_json(result) == [
        {**initial[0], "content": "艾琳"}, {**initial[1], "content": "贝塔"}, initial[2],
    ]
    assert read_json(tmp_path / "translations" / WORLD) == initial
    folder = result.parent / result.stem / "content"
    assert read_json(folder / "round-1.json")["changed_ids"] == [42]
    assert read_json(folder / "round-3.json")["stop"] == "bound"
    assert read_json(folder / "round-3.json")["reviewed"] == [
        {"id": 42, "translation": "艾琳"}, {"id": 7, "translation": "贝塔"},
        {"id": 105, "translation": "Gamma"},
    ]
    assert run(tmp_path, client, **model_args) == [result]
    assert len(client.calls) == 3


def test_comments_are_independent_and_duplicate_ids_keep_original_positions(
    tmp_path, save_json, entry, fake_client, model_args,
):
    rows = [
        entry(7, content="Moon", comment=" "), entry(7, content="", comment="Sun"),
        entry(3, content=None, comment="Star"),
    ]
    prepare(tmp_path, save_json, WORLD, rows, rows, {"Sun": "太阳", "Moon": "月球"})
    client = fake_client([corrections(), corrections((2, "太阳")), corrections()])
    result = run(tmp_path, client, no_translate_glossary=True, **model_args)[0]
    assert [r["glossary"] for r in client.requests] == [
        {"Moon": "Moon"}, {"Sun": "Sun"}, {"Sun": "Sun"},
    ]
    assert [c["temperature"] for c in client.calls] == [0, 0, 0.2]
    assert read_json(result) == [rows[0], {**rows[1], "comment": "太阳"}, rows[2]]
    assert read_json(result.parent / result.stem / "content/round-1.json")["stop"] == "empty"


def test_resume_partial_round_keeps_identical_reply_and_omits_unspecified_temperature(
    tmp_path, save_json, fake_client, model_args, capsys,
):
    prepare(tmp_path, save_json, TEXT, {"text": "Hello"}, {"text": "Hello"}, {})
    options = ReviewConfig("high", 3, (0,))
    client = fake_client([corrections((1, "Hello")), RuntimeError("interrupted")])
    with pytest.raises(StageError, match="round-2.json"):
        run(tmp_path, client, options=options, **model_args)
    assert not (tmp_path / "review" / TEXT).exists()
    resumed = fake_client([corrections((1, "你好")), corrections()])
    output = run(tmp_path, resumed, options=options, **model_args)[0]
    progress = capsys.readouterr().out
    assert "[round 1/3] text START | items=1 | reused=yes" in progress
    assert "[round 2/3] text START | items=1 | temperature=default" in progress
    assert client.calls[1] == resumed.calls[0]
    assert all("temperature" not in c and c["reasoning_effort"] == "high" for c in resumed.calls)
    assert resumed.requests[1]["entries"] == [{"id": 1, "source": "Hello", "translation": "你好"}]
    assert read_json(output) == {"text": "你好"}


@pytest.mark.parametrize("bad", [
    corrections((2, "未知")), corrections((1, "甲"), (1, "乙")), corrections((1, "  ")),
    {"corrections": [{"id": 1, "translation": "缺指令"}]},
    {"corrections": [{"id": 1, "edit_instruction": " ", "translation": "空指令"}]},
    corrections((True, "布尔值")),
])
def test_invalid_corrections_do_not_create_a_checkpoint(tmp_path, save_json, fake_client, model_args, bad):
    prepare(tmp_path, save_json, TEXT, {"text": "Hello"}, {"text": "Hello"}, {})
    with pytest.raises(StageError, match="round-1.json"):
        run(tmp_path, fake_client([bad]), **model_args)
    assert not list((tmp_path / "review").rglob("*.json"))


def test_invalid_draft_alignment_fails_before_review(tmp_path, save_json, fake_client, model_args, entry):
    prepare(tmp_path, save_json, WORLD, [entry(7, content="Hello")], [entry(42, content="你好")], {})
    client = fake_client()
    with pytest.raises(StageError, match="id mismatch"):
        run(tmp_path, client, **model_args)
    assert not client.calls


def test_stale_partial_review_does_not_overwrite_a_new_draft(
    tmp_path, save_json, fake_client, model_args,
):
    prepare(tmp_path, save_json, TEXT, {"text": "Hello"}, {"text": "Hello"}, {})
    first = fake_client([corrections((1, "你好")), RuntimeError("interrupted")])
    with pytest.raises(StageError, match="round-2.json"):
        run(tmp_path, first, **model_args)
    save_json(tmp_path / "translations" / TEXT, {"text": "您好"})
    client = fake_client()
    with pytest.raises(StageError, match="Saved review input differs"):
        run(tmp_path, client, **model_args)
    assert not client.calls
    assert not (tmp_path / "review" / TEXT).exists()


def test_blank_bodies_preserve_translated_keywords_without_model_call(
    tmp_path, save_json, fake_client, model_args, entry,
):
    field = [entry(content=" \t", comment=None, keys=["OnlyKey"])]
    draft = [{**field[0], "keys": ["关键词"]}]
    prepare(tmp_path, save_json, WORLD, field, draft, {})
    client = fake_client()
    result = run(tmp_path, client, **model_args)[0]
    assert read_json(result) == draft
    assert not client.calls
    assert not (result.parent / result.stem).exists()
