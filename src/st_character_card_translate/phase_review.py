"""Review and correct only the items reported by the preceding round."""

from pathlib import Path

from .common import (
    BODY_FIELDS, has_text, is_world_file, json_files, match_glossary,
    print_progress, read_json, stage_context, timed_step, write_json,
)
from .config import ReviewConfig, StageConfig
from .llm import request_json
from .prompts import REVIEW
from .schemas import GlossarySubset, Review


def _review_field(
    directory: Path, key: str, sources: dict[int, str], targets: dict[int, dict],
    glossary: dict[str, str], *, source_lang: str, target_lang: str,
    client, model: str, delay_between_requests: float, options: ReviewConfig,
) -> None:
    pending = sources
    for number in range(1, options.max_rounds + 1):
        path = directory / f"round-{number}.json"
        temperature = (
            options.temperatures[number - 1] if number <= len(options.temperatures) else None
        )
        saved = path.exists()
        label = f"      [round {number}/{options.max_rounds}] {key}"
        details = {"reused": "yes"} if saved else {
            "temperature": temperature if temperature is not None else "default",
        }
        with stage_context("review", path), timed_step(label, items=len(pending), **details) as summary:
            request = {
                "source_lang": source_lang, "target_lang": target_lang,
                "glossary": match_glossary(glossary, list(pending.values())),
                "entries": [
                    {"id": id_, "source": source, "translation": targets[id_][key]}
                    for id_, source in pending.items()
                ],
            }
            if saved:
                record = read_json(path)
                if record["request"] != request:
                    raise ValueError("Saved review input differs from the current input")
                response = Review.model_validate(record["response"]).model_dump()
            else:
                response = request_json(
                    client, model, REVIEW, request, Review, delay_between_requests,
                    options=StageConfig(options.reasoning_effort, temperature),
                )

            edits = {}
            for item in response["corrections"]:
                id_ = item["id"]
                if id_ not in pending or id_ in edits:
                    raise ValueError(f"Unknown or duplicate correction id: {id_}")
                if not item["edit_instruction"].strip() or not item["translation"].strip():
                    raise ValueError(f"Empty edit_instruction or translation for id: {id_}")
                edits[id_] = item["translation"]

            changed = [id_ for id_, text in edits.items() if text != targets[id_][key]]
            for id_, text in edits.items():
                targets[id_][key] = text
            stop = None
            if not edits:
                stop = "empty"
            elif number == options.max_rounds:
                stop = "bound"
            if not saved:
                directory.mkdir(parents=True, exist_ok=True)
                write_json(path, {
                    "round": number, "model": model, "reasoning_effort": options.reasoning_effort,
                    "temperature": temperature, "request": request, "response": response,
                    "changed_ids": changed, "stop": stop,
                    "reviewed": [
                        {"id": id_, "translation": targets[id_][key]} for id_ in sources
                    ],
                })
            summary.update(corrections=len(edits), changed=len(changed))
            if stop:
                summary["stop"] = stop
                break
            # A reported issue still needs review when the model copied the input.
            pending = {id_: source for id_, source in pending.items() if id_ in edits}


def review(
    fields_dir: Path, glossary_subsets_dir: Path, translations_dir: Path, review_dir: Path, *,
    source_lang: str, target_lang: str, client, model: str,
    no_translate_glossary: bool = False, delay_between_requests: float = 0.0,
    options: ReviewConfig = ReviewConfig(),
) -> list[Path]:
    with stage_context("review", fields_dir):
        paths = json_files(fields_dir)
        review_dir.mkdir(parents=True, exist_ok=True)
    if not paths:
        print_progress("review", 0, 0)
    outputs = []
    for index, path in enumerate(paths, start=1):
        output = review_dir / path.name
        outputs.append(output)
        skipped = output.exists()
        print_progress("review", index, len(paths), path, skipped=skipped)
        if skipped:
            continue
        with stage_context("review", path):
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
            for key in keys:
                sources = {
                    id_: item[key] for id_, item in original.items() if has_text(item[key])
                }
                if not sources:
                    continue
                _review_field(
                    review_dir / path.stem / key, key, sources, targets, glossary,
                    source_lang=source_lang, target_lang=target_lang, client=client, model=model,
                    delay_between_requests=delay_between_requests, options=options,
                )
            write_json(output, draft)
    return outputs
