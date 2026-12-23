[简体中文](README.md) | [English](README.en.md)

# SillyTavern 角色卡翻译工具

## 介绍

通过 OpenAI 兼容接口，将 SillyTavern V2 风格 JSON 角色卡翻译为指定语言，保留原卡的其他字段和扩展。

- **多语言与自选模型**：支持任意源语言和目标语言，可连接本地或远程的 OpenAI 兼容 API。
- **分片翻译**：世界书按条目数分片，每条开场白独立处理。
- **多轮审校**可检查并修复漏译和重复的原文。后续轮次只复审上一轮报告的条目，保留初译和逐轮记录。
- **终端进度**显示任务和各阶段的起止时间与耗时。审校阶段按轮次列出文件，逐轮汇总耗时、修正数和实际改动数。中断后可复用已有的 JSON 产物继续运行。
- **可编辑词汇表**：自动提取术语并统一译名，支持手动新增、删除和修改词条。
- **世界书关键词一致性**：正文与 `keys`、`secondary_keys` 使用同一份词汇表，减少译名不一致造成的触发失效；也可保留术语和关键词原文。
- **背景定制**：通过文本文件提供作品背景和文风参考。

暂不支持 PNG、V1、V3 角色卡或 `/pattern/flags` 形式的世界书关键词。

## 用法

### 安装

下载并完整解压 `st-character-card-translate-windows-x64.zip`，无需安装 Python。当前 portable 仅支持 Windows x64；Linux 用户可参考[从源码安装](#从源码安装)。

在解压目录打开 PowerShell，下文命令均在该目录执行。

### 配置

编辑 exe 同目录的 `config.toml`，将 API 地址、密钥和模型改为所用服务的值：

```toml
[openai]
base_url = "http://127.0.0.1:8317/v1"
api_key = "你的 API 密钥"
model = "你的模型名称"
max_retries = 2
```

API 服务和所选模型须支持 Chat Completions 的严格 JSON Schema 结构化输出。也可通过 `--config-file PATH` 指定 TOML 文件，覆盖同名配置项。

实体发现、正文翻译和审校可以分别设置推理强度和采样温度。以下示例与默认配置一致。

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

三个阶段的 `reasoning_effort` 均默认为 `"none"`，可用值取决于模型。温度范围是 0 到 2（含两端）。实体发现和翻译省略 `temperature` 时沿用服务端默认值。

审校默认开启，旧配置也会继承此设置。每轮按待审文件和字段分别请求模型。

- `max_rounds` 是整个审校阶段的轮数上限。设为 `0` 可关闭审校，直接回填初译。
- `temperatures` 按轮次取值，默认依次为 `0`、`0.2`、`0.5`。未列出的轮次不传温度，超过轮数上限的值不使用。服务不支持温度参数时，可设为 `[]`。

### CLI 参数

使用 `.\st-character-card-translate.exe --help` 查看帮助。

| 参数 | 默认值 | 用途 |
| --- | --- | --- |
| `INPUT_JSON` | 必填 | 原始角色卡路径 |
| `--source-lang LANG` | 必填 | 源语言 |
| `--target-lang LANG` | `zh-Hans` | 目标语言 |
| `--output-dir PATH` | 当前目录 | 输出父目录，工具会在其下创建任务目录 |
| `--background PATH` | 无 | UTF-8 背景及文风参考文本 |
| `--config-file PATH` | 无 | 自定义 TOML 配置 |
| `--input-encoding NAME` | `utf-8-sig` | 原卡编码 |
| `--chunk-size N` | `10` | 世界书每片最大条目数，正整数 |
| `--no-translate-glossary` | 关闭 | 保留词汇表所列术语及世界书关键词的原文 |
| `--delay-between-requests SECONDS` | `0` | 每次模型请求前等待的秒数 |
| `--from-stage NAME` | `extract` | 起始阶段，包含该阶段 |
| `--to-stage NAME` | `deduplicate_keys` | 结束阶段，包含该阶段 |

语言使用 BCP 47 标签，例如 `en`（英语）、`ja`（日语）、`zh-Hans`（简体中文）、`zh-Hant`（繁体中文）。阶段名称见下方[流程图](#工作原理)；指定阶段区间时需已有相应上游产物。

### 典型用法

先将英语角色卡翻译为简体中文：

```powershell
.\st-character-card-translate.exe "C:\cards\card.json" --source-lang en --output-dir outputs
```

最终角色卡位于 `outputs/card__en_to_zh-Hans/deduplicate_keys/card.json`。

如果译名不满意，打开 `outputs/card__en_to_zh-Hans/glossary.json`，按“原词 → 译名”的映射增删改词条。世界书关键词对应的词条需保留。

编辑后，删除该任务目录中的 `glossary_subsets/`、`translations/`、`review/`、`backfill/`、`deduplicate_keys/`，保留 `fields/`、`entities/` 和编辑后的 `glossary.json`，再执行上面的原命令。工具会复用保留的中间产物，重新生成词汇表子集、译文和最终角色卡。

任务中断后也可直接执行原命令续跑。续跑时保持输入、语言、背景和输出目录等参数不变。

### 只审校已有译文

保留同一任务下的 `fields/`、`glossary_subsets/` 和 `translations/`。以下命令只运行审校，保留初译，不生成新的回填卡。

```powershell
.\st-character-card-translate.exe "C:\cards\card.json" --source-lang en --output-dir outputs --from-stage review --to-stage review
```

第一轮按文件名顺序处理所有文件。整轮结束后，下一轮只处理仍有修正项的文件，文件进度从 1 重新计数。普通字段和每条开场白单独审校，每个世界书分片的 `content` 和 `comment` 分开请求。

每轮对照原文与当前译文，重新匹配词汇表。凡列入 `corrections` 的条目都进入下一轮，即使译文未变。所有文件的清单均为空或达到轮数上限时停止，最后一轮的修正仍会生效。

- `review/round-N/` 只保存第 N 轮实际审校的文件，文件名与初译相同。例如，`review/round-1/data.description.json` 的 `text` 字段记录首轮输入、修正指令、译文和停止原因。世界书分片的 `content` 和 `comment` 记录保存在同一个 JSON 文件中，每个字段审完即保存。
- `review/final/` 保存供回填使用的完整译文，文件名和结构与 `translations/` 一致。没有待审文本的文件也会原样保留。达到轮数上限时仍可能有漏译，可在这里检查或编辑。

审校中断后，用相同配置及术语模式重新运行即可。程序会跳过 `review/final/` 中已有的文件，复用未完成文件中已保存的字段记录。

更换审校设置后，移走整个 `review/` 再重新审校。如果只修改了一份初译，只需移走 `review/round-N/` 各轮目录和 `review/final/` 中的同名文件。要生成新卡，移走旧的 `backfill/` 和 `deduplicate_keys/`，从 `backfill` 继续。也可在上面的命令中省略 `--to-stage review`，一次完成审校和后续阶段。

## 工作原理

流程分为八个阶段，其中实体发现、正文翻译和审校调用模型。

```mermaid
flowchart TD
    A[原始角色卡 JSON] --> B["1. extract：抽取字段"]
    B --> C["fields/"]
    C --> D["2. discover：实体发现、译名和打分<br/>调用 LLM"]
    D --> E["entities/"]
    E --> F["3. glossary：统一译名"]
    F --> G["glossary.json"]
    C --> H["4. subsets：匹配正文术语、收集关键词译名"]
    G --> H
    H --> I["glossary_subsets/"]
    C --> J["5. translate：翻译<br/>LLM 翻译正文，程序替换关键词<br/>核对世界书条目数和逐项 id"]
    I --> J
    J --> K["translations/"]
    K --> V["6. review：审校并修复漏译<br/>只复审上一轮列出的条目"]
    C --> V
    I --> V
    V --> T["review/round-N/"]
    V --> W["review/final/"]
    A --> L["7. backfill：回填原卡"]
    W --> L
    K -. "max_rounds = 0" .-> L
    L --> M["backfill/原文件名.json"]
    M --> N["8. deduplicate_keys：关键词去重"]
    N --> O["deduplicate_keys/原文件名.json"]
    Z["可选背景文本 .txt"] -.-> D
    Z -.-> J
    G -.-> R["可选：编辑全局 glossary"]
    R -.-> H
    I -.-> S["可选：编辑当前文件的 glossary 子集"]
    S -.-> J
```

世界书关键词由程序按词汇表精确替换。正文的术语采用及实际触发效果仍需人工检查。

## 开发

实现方案、数据格式和完整续跑规则见 [PLAN.md](https://github.com/chansey97/st-character-card-translate/blob/main/PLAN.md)。

### 从源码安装

需要 Git 和 Python 3.11 或以上版本。克隆项目：

```console
git clone https://github.com/chansey97/st-character-card-translate.git
cd st-character-card-translate
```

按系统创建并激活虚拟环境：

| 系统 | 创建环境 | 激活环境 |
| --- | --- | --- |
| Windows（PowerShell） | `python -m venv .venv` | `.\.venv\Scripts\Activate.ps1` |
| Linux | `python3 -m venv .venv` | `source .venv/bin/activate` |

安装开发依赖：

```console
python -m pip install -e ".[dev]"
```

源码安装后，使用 `st-character-card-translate` 替换上文的 `.\st-character-card-translate.exe`。按[配置](#配置)准备 `config.toml`，运行时加上 `--config-file config.toml`。

### 构建 portable 发行包

在 Windows 上使用 x64 Python 完成上述安装后，运行：

```powershell
.\build_portable.bat
```

构建成功后，产物位于 `dist/`。

### 测试

```console
python -m pytest
python -m pytest tests/live -s
python -m pytest tests/portable
```

默认运行单元和集成测试，不连接 API。`tests/live` 使用配置中的真实 API，产物保存在 `test_outputs/live/`；`tests/portable` 需先构建发行包，使用本地模拟服务验证解压运行。
