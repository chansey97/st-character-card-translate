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


def test_rounds_span_files_and_only_revisit_pending_fields(
    tmp_path, save_json, entry, fake_client, model_args, capsys,
):
    rows = [entry(42, content="Red", comment="Note"), entry(7, content="Green")]
    prepare(tmp_path, save_json, WORLD, rows, rows, {})
    prepare(tmp_path, save_json, TEXT, {"text": "Hello"}, {"text": "Hello"}, {})
    prepare(tmp_path, save_json, "data.first_mes.json", {"text": "Hi"}, {"text": "嗨"}, {})
    client = fake_client([
        # Round 1 covers both lorebook fields, then both ordinary files.
        corrections((42, "红")), corrections(), corrections((1, "Hello")), corrections(),
        # Round 2 covers only the first content item and the unchanged description.
        corrections(), corrections((1, "你好")),
        corrections(),
    ])
    outputs = run(tmp_path, client, **model_args)
    assert [c["temperature"] for c in client.calls] == [0, 0, 0, 0, 0.2, 0.2, 0.5]
    assert [[e["translation"] for e in q["entries"]] for q in client.requests] == [
        ["Red", "Green"], ["Note"], ["Hello"], ["嗨"], ["红"], ["Hello"], ["你好"],
    ]
    root = tmp_path / "review"
    names = [WORLD, TEXT, "data.first_mes.json"]
    assert outputs == [root / "final" / name for name in names]
    assert {p.name for p in root.iterdir()} == {"round-1", "round-2", "round-3", "final"}
    for number, expected in enumerate([names, [WORLD, TEXT], [TEXT]], start=1):
        assert sorted(p.name for p in (root / f"round-{number}").iterdir()) == expected
    assert read_json(root / "round-1" / TEXT)["text"]["request"] == client.requests[2]
    assert set(read_json(root / "round-2" / WORLD)) == {"content"}
    assert read_json(outputs[0]) == [{**rows[0], "content": "红"}, rows[1]]
    assert read_json(outputs[1]) == {"text": "你好"}
    lines = capsys.readouterr().out.splitlines()
    markers = [
        line.split("] ", 1)[1].split(" |", 1)[0].strip()
        for line in lines if "[round " in line or "[review]" in line
    ]
    assert markers == [
        "[round 1/3] START", f"[review] 1/3 {WORLD}", f"[review] 2/3 {TEXT}",
        "[review] 3/3 data.first_mes.json", "[round 1/3] END",
        "[round 2/3] START", f"[review] 1/2 {WORLD}", f"[review] 2/2 {TEXT}", "[round 2/3] END",
        "[round 3/3] START", f"[review] 1/1 {TEXT}", "[round 3/3] END",
    ]
    endings = [line for line in lines if "[round " in line and " END " in line]
    assert endings[0].endswith("items=5 | corrections=2 | changed=1")
    assert endings[1].endswith("items=2 | corrections=1 | changed=1")
    assert endings[2].endswith("items=1 | corrections=0 | changed=0 | stop=empty")


def test_resume_mid_round_replays_only_unfinished_files(tmp_path, save_json, fake_client, model_args):
    for name in (TEXT, "data.first_mes.json", "data.scenario.json"):
        prepare(tmp_path, save_json, name, {"text": name}, {"text": name}, {})
    client = fake_client([
        corrections((1, "描述")), corrections((1, "开场")), corrections(),
        corrections((1, "新描述")), RuntimeError("interrupted"),
    ])
    with pytest.raises(StageError, match=r"round-2.*data\.first_mes\.json"):
        run(tmp_path, client, **model_args)
    assert (tmp_path / "review/final/data.scenario.json").exists()
    assert not (tmp_path / "review/final" / TEXT).exists()
    resumed = fake_client([corrections(), corrections()])
    outputs = run(tmp_path, resumed, **model_args)
    assert resumed.calls[0] == client.calls[-1]
    assert [c["temperature"] for c in resumed.calls] == [0.2, 0.5]
    assert [read_json(path)["text"] for path in outputs] == ["新描述", "开场", "data.scenario.json"]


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
    assert read_json(tmp_path / "review/round-1" / WORLD)["content"]["changed_ids"] == [42]
    last = read_json(tmp_path / "review/round-3" / WORLD)["content"]
    assert last["stop"] == "bound"
    assert last["reviewed"] == [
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
    first = read_json(tmp_path / "review/round-1" / WORLD)
    assert first["content"]["stop"] == "empty"
    assert first["comment"]["response"] == corrections((2, "太阳"))
    assert set(read_json(tmp_path / "review/round-2" / WORLD)) == {"comment"}
    assert not (tmp_path / "review/round-3").exists()


def test_resume_between_lorebook_fields_keeps_completed_content(
    tmp_path, save_json, entry, fake_client, model_args,
):
    rows = [entry(7, content="Moon", comment="Note")]
    prepare(tmp_path, save_json, WORLD, rows, rows, {})
    client = fake_client([corrections((7, "月亮")), RuntimeError("interrupted")])
    with pytest.raises(StageError, match="interrupted"):
        run(tmp_path, client, **model_args)
    checkpoint = tmp_path / "review/round-1" / WORLD
    partial = read_json(checkpoint)
    assert set(partial) == {"content"}
    assert not (tmp_path / "review/final" / WORLD).exists()

    resumed = fake_client([corrections(), corrections()])
    result = run(tmp_path, resumed, **model_args)[0]
    assert resumed.calls[0] == client.calls[-1]
    assert resumed.requests[1]["entries"] == [{"id": 7, "source": "Moon", "translation": "月亮"}]
    first = read_json(checkpoint)
    assert first["content"] == partial["content"]
    assert first["comment"]["stop"] == "empty"
    assert read_json(result) == [{**rows[0], "content": "月亮"}]


def test_resume_partial_round_keeps_identical_reply_and_omits_unspecified_temperature(
    tmp_path, save_json, fake_client, model_args, capsys,
):
    prepare(tmp_path, save_json, TEXT, {"text": "Hello"}, {"text": "Hello"}, {})
    options = ReviewConfig("high", 3, (0,))
    client = fake_client([corrections((1, "Hello")), RuntimeError("interrupted")])
    with pytest.raises(StageError, match=r"round-2.*data\.description\.json"):
        run(tmp_path, client, options=options, **model_args)
    assert not (tmp_path / "review/final" / TEXT).exists()
    resumed = fake_client([corrections((1, "你好")), corrections()])
    output = run(tmp_path, resumed, options=options, **model_args)[0]
    progress = capsys.readouterr().out
    assert "[text] START | items=1 | reused=yes" in progress
    assert "[round 2/3] START | files=1 | temperature=default" in progress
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
    with pytest.raises(StageError, match=r"round-1.*data\.description\.json"):
        run(tmp_path, fake_client([bad]), **model_args)
    assert not list((tmp_path / "review").rglob("*.json"))


def test_unexpected_fields_in_round_file_are_not_overwritten(tmp_path, save_json, fake_client, model_args):
    prepare(tmp_path, save_json, TEXT, {"text": "Hello"}, {"text": "你好"}, {})
    checkpoint = save_json(tmp_path / "review/round-1" / TEXT, {"content": {}})
    client = fake_client()
    with pytest.raises(StageError, match="Unexpected review fields"):
        run(tmp_path, client, **model_args)
    assert read_json(checkpoint) == {"content": {}}
    assert not client.calls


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
    with pytest.raises(StageError, match="round-2"):
        run(tmp_path, first, **model_args)
    save_json(tmp_path / "translations" / TEXT, {"text": "您好"})
    client = fake_client()
    with pytest.raises(StageError, match="Saved review input differs"):
        run(tmp_path, client, **model_args)
    assert not client.calls
    assert not (tmp_path / "review/final" / TEXT).exists()


def test_blank_bodies_preserve_translated_keywords_without_model_call(
    tmp_path, save_json, fake_client, model_args, entry, capsys,
):
    field = [entry(content=" \t", comment=None, keys=["OnlyKey"])]
    draft = [{**field[0], "keys": ["关键词"]}]
    prepare(tmp_path, save_json, WORLD, field, draft, {})
    client = fake_client()
    result = run(tmp_path, client, **model_args)[0]
    assert read_json(result) == draft
    assert f"[review] 1/1 {WORLD} (skipped: no text)" in capsys.readouterr().out
    assert not client.calls
    assert result == tmp_path / "review/final" / WORLD
    assert not (tmp_path / "review/round-1").exists()
