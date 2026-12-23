"""Review all active files once per round, then revisit only reported corrections."""

from dataclasses import dataclass
from pathlib import Path

from .common import (
    BODY_FIELDS, has_text, is_world_file, json_files, match_glossary,
    print_progress, print_status, read_json, stage_context, timed_step, write_json,
)
from .config import ReviewConfig, StageConfig
from .llm import request_json
from .prompts import REVIEW
from .schemas import GlossarySubset, Review


@dataclass
class _ReviewFile:
    draft: dict | list[dict]
    targets: dict[int, dict]
    glossary: dict[str, str]
    sources: dict[str, dict[int, str]]
    pending: dict[str, dict[int, str]]


def _load_file(
    path: Path, translations_dir: Path, glossary_subsets_dir: Path, no_translate_glossary: bool,
) -> _ReviewFile:
    field = read_json(path)
    draft = read_json(translations_dir / path.name)
    subset = GlossarySubset.model_validate(read_json(glossary_subsets_dir / path.name))
    glossary = subset.glossary
    if no_translate_glossary:
        glossary = {term: term for term in glossary}
    if is_world_file(path):
        ids = [item["id"] for item in field]
        if ids != [item["id"] for item in draft]:
            raise ValueError("Translation entry count or id mismatch")
        # A correction must identify one position even when card IDs repeat.
        if len(set(ids)) != len(ids):
            ids = list(range(1, len(field) + 1))
        original = dict(zip(ids, field, strict=True))
        targets = dict(zip(ids, draft, strict=True))
        keys = BODY_FIELDS
    else:
        original, targets, keys = {1: field}, {1: draft}, ("text",)
    sources = {}
    for key in keys:
        texts = {id_: item[key] for id_, item in original.items() if has_text(item[key])}
        if texts:
            sources[key] = texts
    return _ReviewFile(draft, targets, glossary, sources, sources.copy())


def _review_field(
    path: Path, records: dict, state: _ReviewFile, key: str, number: int, *, last_round: bool,
    source_lang: str, target_lang: str, client, model: str,
    delay_between_requests: float, options: StageConfig,
) -> tuple[int, int]:
    pending = state.pending[key]
    saved = key in records
    details = {"reused": "yes"} if saved else {}
    with (
        stage_context("review", path),
        timed_step(f"        [{key}]", items=len(pending), **details) as summary,
    ):
        request = {
            "source_lang": source_lang, "target_lang": target_lang,
            "glossary": match_glossary(state.glossary, list(pending.values())),
            "entries": [
                {"id": id_, "source": source, "translation": state.targets[id_][key]}
                for id_, source in pending.items()
            ],
        }
        if saved:
            record = records[key]
            if record["request"] != request:
                raise ValueError("Saved review input differs from the current input")
            response = Review.model_validate(record["response"]).model_dump()
        else:
            response = request_json(
                client, model, REVIEW, request, Review, delay_between_requests, options=options,
            )

        edits = {}
        for item in response["corrections"]:
            id_ = item["id"]
            if id_ not in pending or id_ in edits:
                raise ValueError(f"Unknown or duplicate correction id: {id_}")
            if not item["edit_instruction"].strip() or not item["translation"].strip():
                raise ValueError(f"Empty edit_instruction or translation for id: {id_}")
            edits[id_] = item["translation"]

        changed = [id_ for id_, text in edits.items() if text != state.targets[id_][key]]
        for id_, text in edits.items():
            state.targets[id_][key] = text
        stop = None
        if not edits:
            stop = "empty"
        elif last_round:
            stop = "bound"
        if not saved:
            path.parent.mkdir(parents=True, exist_ok=True)
            records[key] = {
                "round": number, "model": model, "reasoning_effort": options.reasoning_effort,
                "temperature": options.temperature, "request": request, "response": response,
                "changed_ids": changed, "stop": stop,
                "reviewed": [
                    {"id": id_, "translation": state.targets[id_][key]} for id_ in state.sources[key]
                ],
            }
            # Persist each field before requesting the next one in this file.
            write_json(path, records)
        summary.update(corrections=len(edits), changed=len(changed))
        if stop:
            del state.pending[key]
        else:
            # A reported issue still needs review when the model copied the input.
            state.pending[key] = {id_: text for id_, text in pending.items() if id_ in edits}
        return len(edits), len(changed)


def review(
    fields_dir: Path, glossary_subsets_dir: Path, translations_dir: Path, review_dir: Path, *,
    source_lang: str, target_lang: str, client, model: str,
    no_translate_glossary: bool = False, delay_between_requests: float = 0.0,
    options: ReviewConfig = ReviewConfig(),
) -> list[Path]:
    if options.max_rounds == 0:
        return []
    final_dir = review_dir / "final"
    with stage_context("review", fields_dir):
        paths = json_files(fields_dir)
        final_dir.mkdir(parents=True, exist_ok=True)
    if not paths:
        print_progress("review", 0, 0)
        return []

    # Load each draft on its first turn. Only unfinished files stay in memory.
    active: dict[Path, _ReviewFile | None] = dict.fromkeys(paths)
    for number in range(1, options.max_rounds + 1):
        round_dir = review_dir / f"round-{number}"
        temperature = (
            options.temperatures[number - 1] if number <= len(options.temperatures) else None
        )
        round_options = StageConfig(options.reasoning_effort, temperature)
        label = f"    [round {number}/{options.max_rounds}]"
        last_round = number == options.max_rounds
        with timed_step(
            label, files=len(active), temperature=temperature if temperature is not None else "default",
        ) as summary:
            next_round = {}
            summary.update(items=0, corrections=0, changed=0)
            for index, (path, state) in enumerate(active.items(), start=1):
                output = final_dir / path.name
                progress = f"      [review] {index}/{len(active)} {path.name}"
                if state is None and output.exists():
                    print_status(f"{progress} (skipped: exists)")
                    continue
                with stage_context("review", path):
                    if state is None:
                        state = _load_file(
                            path, translations_dir, glossary_subsets_dir, no_translate_glossary,
                        )
                    print_status(progress if state.pending else f"{progress} (skipped: no text)")
                    checkpoint = round_dir / path.name
                    records = read_json(checkpoint) if checkpoint.exists() else {}
                    if not isinstance(records, dict) or records.keys() - state.pending.keys():
                        raise ValueError(f"Unexpected review fields in {checkpoint}")
                    for key in list(state.pending):
                        summary["items"] += len(state.pending[key])
                        corrections, changed = _review_field(
                            checkpoint, records, state, key, number, last_round=last_round,
                            source_lang=source_lang, target_lang=target_lang, client=client,
                            model=model, delay_between_requests=delay_between_requests,
                            options=round_options,
                        )
                        summary["corrections"] += corrections
                        summary["changed"] += changed
                    if state.pending:
                        next_round[path] = state
                    else:
                        write_json(output, state.draft)
            if not next_round:
                summary["stop"] = "bound" if summary["corrections"] else "empty"
                break
            active = next_round
    return [final_dir / path.name for path in paths]
