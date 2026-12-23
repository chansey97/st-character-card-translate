[简体中文](README.md) | [English](README.en.md)

# SillyTavern Character Card Translator

## Introduction

Translate SillyTavern V2-style JSON character cards into your chosen language through an OpenAI-compatible API, while preserving other fields and extensions.

- **Languages and models**: Choose any source and target language, and connect to a local or remote OpenAI-compatible API.
- **Chunked translation**: Split lorebook entries into chunks by entry count; process each greeting separately.
- **Multi-round review** finds and fixes untranslated or duplicated source text. Only items flagged in the previous round are checked again. The initial translation and each round are saved.
- **Terminal output** shows start, end, and elapsed times for the run and each stage. Review lists files by round and reports each round’s duration, proposed corrections, and actual changes. Saved JSON files let you resume after an interruption.
- **Editable glossary**: Extract terms automatically, keep translations consistent, and add, remove, or edit entries manually.
- **Consistent lorebook keywords**: Use a shared glossary for body text and `keys`/`secondary_keys` to reduce trigger failures caused by inconsistent translations. Terms and keywords can also be kept in their original language.
- **Custom context**: Supply a text file with setting details and style guidance.

PNG cards, V1/V3 cards, and lorebook keywords in `/pattern/flags` form are currently unsupported.

## Usage

### Installation

Download and extract the entire `st-character-card-translate-windows-x64.zip` archive. Python is not required. Portable builds currently support Windows x64; Linux users can [install from source](#install-from-source).

Open PowerShell in the extracted directory to run the commands below.

### Configuration

Edit `config.toml` beside the executable, using your API service's URL, API key, and model name:

```toml
[openai]
base_url = "http://127.0.0.1:8080/v1"
api_key = "your-api-key"
model = "your-model-name"
max_retries = 2
```

The API service and model must support Chat Completions with strict JSON Schema structured output. Use `--config-file PATH` to supply a TOML file that overrides individual settings.

Set reasoning effort and sampling temperature independently for entity discovery, translation, and review. This example matches the default configuration.

```toml
[discover]
reasoning_effort = "none"
# temperature = 0

[translate]
reasoning_effort = "none"
# temperature = 0

[review]
reasoning_effort = "none"
# Set max_rounds to 0 to skip review. Unlisted rounds use the service default.
max_rounds = 3
temperatures = [0, 0.2, 0.5]
```

All three stages default to `reasoning_effort = "none"`. Supported values depend on the model. Temperatures range from 0 to 2 inclusive. Omit `temperature` for discovery or translation to use the service default.

Review is enabled by default, including for existing configurations. Each round makes separate requests for the files and fields under review.

- `max_rounds` limits the number of rounds for the review stage as a whole. Set it to `0` to skip review and use the initial translations for backfill.
- `temperatures` lists the sampling temperatures in round order, with defaults of `0`, `0.2`, and `0.5`. The tool omits the temperature for unlisted rounds and ignores values beyond the limit. Use `[]` if your service does not accept a temperature parameter.

### CLI arguments

Run `.\st-character-card-translate.exe --help` to view help.

| Argument | Default | Purpose |
| --- | --- | --- |
| `INPUT_JSON` | Required | Path to the original character card |
| `--source-lang LANG` | Required | Source language |
| `--target-lang LANG` | `zh-Hans` | Target language |
| `--output-dir PATH` | Current directory | Output parent directory; a task directory is created inside it |
| `--background PATH` | None | UTF-8 text file with context and style guidance |
| `--config-file PATH` | None | Custom TOML configuration |
| `--input-encoding NAME` | `utf-8-sig` | Input card encoding |
| `--chunk-size N` | `10` | Maximum lorebook entries per chunk; a positive integer |
| `--no-translate-glossary` | Off | Keep glossary terms and lorebook keywords in their original language |
| `--delay-between-requests SECONDS` | `0` | Seconds to wait before each model request |
| `--from-stage NAME` | `extract` | First stage to run, inclusive |
| `--to-stage NAME` | `deduplicate_keys` | Last stage to run, inclusive |

Languages use BCP 47 tags, such as `en` (English), `ja` (Japanese), `zh-Hans` (Simplified Chinese), and `zh-Hant` (Traditional Chinese). Stage names appear in the [flowchart](#how-it-works) below; running a stage range requires the relevant upstream artifacts.

### Typical workflow

First, translate an English card into Simplified Chinese:

```powershell
.\st-character-card-translate.exe "C:\cards\card.json" --source-lang en --output-dir outputs
```

The final card is saved to `outputs/card__en_to_zh-Hans/deduplicate_keys/card.json`.

If names or terminology need adjustment, open `outputs/card__en_to_zh-Hans/glossary.json`. Each entry maps a source term to its translation; add, remove, or edit entries as needed. Keep entries required by lorebook keywords.

After editing, remove `glossary_subsets/`, `translations/`, `review/`, `backfill/`, and `deduplicate_keys/` from the task directory.

Keep `fields/`, `entities/`, and your edited `glossary.json`, then rerun the original command above. The tool reuses these artifacts and regenerates the glossary subsets, translations, and final card.

After an interrupted run, rerun the same command to resume. Keep the input, languages, context, output directory, and other arguments unchanged.

### Review existing translations

Keep `fields/`, `glossary_subsets/`, and `translations/` in the same task directory. This command runs only review and leaves the initial translations and existing cards intact.

```powershell
.\st-character-card-translate.exe "C:\cards\card.json" --source-lang en --output-dir outputs --from-stage review --to-stage review
```

The first round processes all files in filename order. Each subsequent round starts after the previous round finishes, counts files from 1 again, and visits only files with pending corrections. Each ordinary field and greeting gets a separate request. Each lorebook chunk uses separate requests for `content` and `comment`.

Each round compares the source with the latest translation and matches glossary terms against the remaining source text. Every item listed in `corrections` goes to the next round, even if its translation was unchanged. Review stops when all correction lists are empty or the round limit is reached. The last round’s corrections are always applied.

- `review/round-N/` contains only the files reviewed in round N, using the same filenames as the initial translations. For example, the `text` field in `review/round-1/data.description.json` records the first round’s input, edit instructions, translations, and stop reason. Each lorebook chunk stores its `content` and `comment` records in one JSON file. Each field is saved as soon as its review finishes.
- `review/final/` contains the complete translations used for backfill, with the same filenames and structure as `translations/`. Files with no text to review are copied unchanged. Some issues may remain at the round limit. You can inspect or edit the translations here.

After an interruption, rerun the command with the same configuration and glossary mode. Review skips files already in `review/final/` and reuses saved field records for unfinished files.

If you change review settings, move the entire `review/` directory aside before restarting review. If you edit just one initial translation, move only the matching file out of each `review/round-N/` directory and `review/final/`. To generate a new card, move any old `backfill/` and `deduplicate_keys/` directories aside and resume at `backfill`. You can also omit `--to-stage review` above to run review and all subsequent stages together.

## How it works

The workflow has eight stages. Entity discovery, translation, and review call the model.

```mermaid
flowchart TD
    A[Original character card JSON] --> B["1. extract: Extract fields"]
    B --> C["fields/"]
    C --> D["2. discover: Discover, translate, and score entities<br/>LLM"]
    D --> E["entities/"]
    E --> F["3. glossary: Unify term translations"]
    F --> G["glossary.json"]
    C --> H["4. subsets: Match terms in body text<br/>and collect keyword translations"]
    G --> H
    H --> I["glossary_subsets/"]
    C --> J["5. translate: Translate<br/>LLM translates body text; code replaces keywords<br/>Check lorebook entry count and IDs"]
    I --> J
    J --> K["translations/"]
    K --> V["6. review: Check and correct translations<br/>Recheck only flagged items"]
    C --> V
    I --> V
    V --> T["review/round-N/"]
    V --> W["review/final/"]
    A --> L["7. backfill: Fill in the original card"]
    W --> L
    K -. "max_rounds = 0" .-> L
    L --> M["backfill/original-filename.json"]
    M --> N["8. deduplicate_keys: Deduplicate keywords"]
    N --> O["deduplicate_keys/original-filename.json"]
    Z["Optional context file (.txt)"] -.-> D
    Z -.-> J
    G -.-> R["Optional: Edit the global glossary"]
    R -.-> H
    I -.-> S["Optional: Edit a file's glossary subset"]
    S -.-> J
```

Code replaces lorebook keywords using exact glossary lookups. Review the model's term usage and check actual lorebook triggering.

## Development

See [PLAN.md](https://github.com/chansey97/st-character-card-translate/blob/main/PLAN.md) (in Chinese) for implementation details, data formats, and complete resume rules.

### Install from source

Requires Git and Python 3.11 or later. Clone the project:

```console
git clone https://github.com/chansey97/st-character-card-translate.git
cd st-character-card-translate
```

Create and activate a virtual environment for your system:

| System | Create environment | Activate environment |
| --- | --- | --- |
| Windows (PowerShell) | `python -m venv .venv` | `.\.venv\Scripts\Activate.ps1` |
| Linux | `python3 -m venv .venv` | `source .venv/bin/activate` |

Install the development dependencies:

```console
python -m pip install -e ".[dev]"
```

With a source installation, use `st-character-card-translate` in place of `.\st-character-card-translate.exe`. Create a `config.toml` as described under [Configuration](#configuration) and pass `--config-file config.toml` when running the tool.

### Build a portable release

On Windows, complete the source installation above with x64 Python, then run:

```powershell
.\build_portable.bat
```

Build artifacts are saved to `dist/` on success.

### Tests

```console
python -m pytest
python -m pytest tests/live -s
python -m pytest tests/portable
```

By default, pytest runs unit and integration tests without calling an API. `tests/live` calls the configured API and saves artifacts in `test_outputs/live/`. Build the portable package before running `tests/portable`, which checks the extracted application against a local mock service.
