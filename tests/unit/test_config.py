import pytest

from st_character_card_translate import config
from st_character_card_translate.config import ConfigError, load_config


def test_layered_overrides_allow_zero_retries(tmp_path, isolated_config, openai_defaults):
    isolated_config.parent.mkdir()
    isolated_config.write_text('[openai]\nmodel = "user-model"\nmax_retries = 0\n', encoding="utf-8")
    explicit = tmp_path / "explicit.toml"
    explicit.write_text('[openai]\nbase_url = "http://localhost:9000/v1"\n', encoding="utf-8")
    settings = load_config(explicit)
    assert settings.model == "user-model"
    assert settings.max_retries == 0
    assert settings.base_url == "http://localhost:9000/v1"
    assert settings.api_key == openai_defaults["api_key"]


def test_stage_settings_merge_independently_by_field(tmp_path, isolated_config):
    isolated_config.parent.mkdir()
    isolated_config.write_text(
        '[discover]\nreasoning_effort = "high"\ntemperature = 0.3\n'
        '[translate]\ntemperature = 0.7\n[review]\nmax_rounds=2\ntemperatures=[1, 2]\n',
        encoding="utf-8",
    )
    explicit = tmp_path / "explicit.toml"
    explicit.write_text(
        '[discover]\ntemperature = 0\n[translate]\nreasoning_effort = "low"\n'
        '[review]\ntemperatures=[0.4]\n',
        encoding="utf-8",
    )
    settings = load_config(explicit)
    assert settings.discover.reasoning_effort == "high"
    assert settings.discover.temperature == 0
    assert settings.translate.reasoning_effort == "low"
    assert settings.translate.temperature == 0.7
    assert settings.review.max_rounds == 2
    assert settings.review.temperatures == (0.4,)


def test_defaults_do_not_create_user_config_or_load_cwd_or_env(
    tmp_path, isolated_config, monkeypatch, openai_defaults,
):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config.toml").write_text("invalid", encoding="utf-8")
    monkeypatch.setenv("OPENAI_API_KEY", "environment-must-not-override")
    monkeypatch.setenv("OPENAI_BASE_URL", "http://wrong.invalid")
    settings = load_config()
    assert settings.api_key == openai_defaults["api_key"]
    assert settings.base_url == openai_defaults["base_url"]
    assert settings.model == openai_defaults["model"]
    assert settings.max_retries == 2
    for stage in (settings.discover, settings.translate):
        assert stage.reasoning_effort == "none"
        assert stage.temperature is None
    assert settings.review == config.ReviewConfig("none", 3, (0, 0.2, 0.5))
    assert not isolated_config.parent.exists()


@pytest.mark.parametrize("contents", [
    "[other]\nx=1", "[openai]\nunknown=1", "[openai]\nmodel=42",
    '[openai]\napi_key=""', '[openai]\nbase_url="  "',
    "[openai]\nmax_retries=true", "[openai]\nmax_retries=-1",
    "[openai]\nmax_retries=1.5", '[openai]\nmax_retries="2"',
    "openai=42", "[openai", "[openai.model]\nx=1",
    "discover=42", "[translate]\nmodel=1", "[openai]\ntemperature=0",
    '[discover]\nreasoning_effort="  "', "[translate]\nreasoning_effort=false",
    "[discover]\ntemperature=true", '[translate]\ntemperature="0"',
    "[translate]\ntemperature=-0.1", "[discover]\ntemperature=2.1",
    "[discover]\ntemperature=nan", "[translate]\ntemperature=inf",
    "[review]\nmax_rounds=-1", "[review]\nmax_rounds=false", "[review]\nmax_rounds=2.5",
    "[review]\ntemperatures=0", "[review]\ntemperatures=[true]", "[review]\ntemperature=0",
    "[review]\ntemperatures=[0, 2.1]", "[review]\ntemperatures=[nan]", "[review]\ntemperatures=[-1]",
    '[review]\nreasoning_effort=""',
])
def test_each_invalid_lower_layer_fails_before_valid_override(tmp_path, isolated_config, contents):
    isolated_config.parent.mkdir()
    isolated_config.write_text(contents, encoding="utf-8")
    explicit = tmp_path / "valid.toml"
    explicit.write_text(
        '[openai]\nmodel="good"\nmax_retries=0\n'
        '[discover]\nreasoning_effort="low"\ntemperature=2\n'
        '[translate]\nreasoning_effort="none"\ntemperature=0\n', encoding="utf-8",
    )
    with pytest.raises(ConfigError) as exc:
        load_config(explicit)
    assert str(isolated_config) in str(exc.value)


def test_invalid_package_defaults_cannot_be_masked(tmp_path, isolated_config, monkeypatch):
    package = tmp_path / "package"
    package.mkdir()
    (package / "config.default.toml").write_text("[unknown]", encoding="utf-8")
    monkeypatch.setattr(config, "files", lambda _: package)
    with pytest.raises(ConfigError, match="config.default.toml"):
        load_config()


def test_explicit_missing_and_invalid_encoding_report_path(tmp_path, isolated_config):
    path = tmp_path / "explicit.toml"
    with pytest.raises(ConfigError) as exc:
        load_config(path)
    assert str(path) in str(exc.value)
    path.write_bytes(b"\xff\xff")
    with pytest.raises(ConfigError) as exc:
        load_config(path)
    assert str(path) in str(exc.value)


@pytest.fixture
def portable_config(tmp_path, monkeypatch):
    executable_dir = tmp_path / "portable app"
    executable_dir.mkdir()
    monkeypatch.setattr(config.sys, "frozen", True, raising=False)
    monkeypatch.setattr(config.sys, "executable", str(executable_dir / "app.exe"))
    monkeypatch.setattr(
        config, "user_config_path", lambda *args, **kwargs: pytest.fail("Portable must not use user config"),
    )
    return executable_dir / "config.toml"


def test_portable_uses_executable_directory_and_explicit_field_overrides(
    tmp_path, portable_config, monkeypatch, openai_defaults,
):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config.toml").write_text("invalid cwd config", encoding="utf-8")
    internal = portable_config.parent / "_internal"
    internal.mkdir()
    (internal / "config.toml").write_text("invalid internal config", encoding="utf-8")
    monkeypatch.setattr(config.sys, "_MEIPASS", str(internal), raising=False)
    portable_config.write_text('[openai]\nmodel="portable-model"\nmax_retries=0\n', encoding="utf-8")

    assert load_config().model == "portable-model"
    explicit = tmp_path / "explicit.toml"
    explicit.write_text('[openai]\nmodel="explicit-model"\nbase_url="http://localhost:9000/v1"\n', encoding="utf-8")
    settings = load_config(explicit)
    assert settings.model == "explicit-model"
    assert settings.base_url == "http://localhost:9000/v1"
    assert settings.max_retries == 0
    assert settings.api_key == openai_defaults["api_key"]


def test_missing_portable_config_uses_defaults_without_creating_file(portable_config, openai_defaults):
    settings = load_config()
    assert settings.model == openai_defaults["model"]
    assert settings.api_key == openai_defaults["api_key"]
    assert settings.max_retries == 2
    assert not portable_config.exists()


def test_invalid_portable_config_cannot_be_masked(tmp_path, portable_config):
    portable_config.write_text('[openai]\nmodel=42\n', encoding="utf-8")
    explicit = tmp_path / "valid.toml"
    explicit.write_text('[openai]\nmodel="valid"\n', encoding="utf-8")
    with pytest.raises(ConfigError) as exc:
        load_config(explicit)
    assert str(portable_config) in str(exc.value)


def test_unfrozen_uses_user_config_and_ignores_executable_directory(tmp_path, isolated_config, monkeypatch):
    monkeypatch.setattr(config.sys, "frozen", False, raising=False)
    monkeypatch.setattr(config.sys, "executable", str(tmp_path / "python.exe"))
    (tmp_path / "config.toml").write_text("invalid executable config", encoding="utf-8")
    isolated_config.parent.mkdir()
    isolated_config.write_text('[openai]\nmodel="user-model"\n', encoding="utf-8")
    assert load_config().model == "user-model"
