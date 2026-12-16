import pytest

from render_apprise_router.config import ConfigError, load_config
from conftest import SECRET

URLS = "alerts=json://127.0.0.1:9/a deploys,alerts=json://127.0.0.1:9/b"


def test_builtin_default_with_apprise_urls():
    cfg = load_config({"APPRISE_URLS": "alerts=json://127.0.0.1:9/a"})
    assert cfg.routing_source == "built-in default"
    assert cfg.notifier.tags() == {"alerts"}


def test_multiple_tags_and_masking():
    cfg = load_config({"APPRISE_URLS": URLS})
    assert cfg.notifier.tags() == {"alerts", "deploys"}
    assert len(cfg.notifier.targets_for(["deploys"])) == 1


def test_routing_path_and_inline(tmp_path):
    f = tmp_path / "r.yml"
    f.write_text("rules:\n  - tags: [deploys]\n")
    assert load_config({"ROUTING_PATH": str(f), "APPRISE_URLS": URLS}).routing_source == str(f)
    assert load_config({"ROUTING_YAML": "rules: [{tags: [alerts]}]", "APPRISE_URLS": URLS}).routing_source == "ROUTING_YAML"


def test_apprise_yaml_file(tmp_path):
    f = tmp_path / "apprise.yml"
    f.write_text("version: 1\nurls:\n  - json://127.0.0.1:9/x:\n      - tag: alerts, oncall\n")
    cfg = load_config({"APPRISE_CONFIG_PATH": str(f)})
    assert cfg.notifier.tags() == {"alerts", "oncall"}


@pytest.mark.parametrize(
    "env, message",
    [
        ({"APPRISE_URLS": "oncall=json://127.0.0.1:9/a"}, "tag(s) ['alerts']"),
        ({}, "no Apprise targets"),
        ({"APPRISE_URLS": "alerts=notascheme://foo"}, "Apprise"),
        ({"APPRISE_URLS": "alerts"}, "not a URL"),
        ({"APPRISE_URLS": URLS, "ROUTING_YAML": "rules: [{tags: [x], title: '{bogus}'}]"}, "bogus"),
        ({"APPRISE_URLS": URLS, "ROUTING_YAML": "rules: [{tags: [alerts], mtach: {}}]"}, "rules.0.mtach: unknown key"),
        ({"APPRISE_URLS": URLS, "ROUTING_YAML": "rules: [\n"}, "not valid YAML"),
        ({"APPRISE_URLS": URLS, "ROUTING_PATH": "/nonexistent.yml"}, "cannot read ROUTING_PATH"),
        ({"APPRISE_URLS": URLS, "RENDER_WEBHOOK_SECRET": "abc"}, "whsec_"),
    ],
)
def test_bad_config_raises_readable_error(env, message):
    with pytest.raises(ConfigError) as e:
        load_config(env)
    assert message in str(e.value)


def test_secret_required_for_server():
    with pytest.raises(ConfigError, match="RENDER_WEBHOOK_SECRET"):
        load_config({"APPRISE_URLS": URLS}, require_secret=True)
    assert load_config({"APPRISE_URLS": URLS, "RENDER_WEBHOOK_SECRET": SECRET}, require_secret=True).webhook_secret == SECRET


def test_example_configs_are_valid():
    cfg = load_config({"ROUTING_PATH": "examples/routing.yml", "APPRISE_CONFIG_PATH": "examples/apprise.yml"})
    assert len(cfg.routing.rules) == 5
