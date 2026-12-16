import subprocess
import sys

from conftest import SECRET


def run(*args, env=None):
    import os

    full = {k: v for k, v in os.environ.items() if not k.startswith(("APPRISE", "ROUTING", "RENDER_"))}
    full.update(env or {})
    return subprocess.run([sys.executable, "-m", "render_apprise_router.cli", *args], capture_output=True, text=True, env=full)


def test_validate_ok_and_error():
    ok = run("validate", env={"ROUTING_PATH": "examples/routing.yml", "APPRISE_CONFIG_PATH": "examples/apprise.yml"})
    assert ok.returncode == 0, ok.stderr
    assert "OK: 5 rules" in ok.stdout
    bad = run("validate", env={"APPRISE_URLS": "oncall=json://127.0.0.1:9/x"})
    assert bad.returncode == 1
    assert "['alerts']" in bad.stderr


def test_validate_require_secret():
    r = run("validate", "--require-secret", env={"APPRISE_URLS": "alerts=json://127.0.0.1:9/x"})
    assert r.returncode == 1 and "RENDER_WEBHOOK_SECRET" in r.stderr
    r = run("validate", "--require-secret", env={"APPRISE_URLS": "alerts=json://127.0.0.1:9/x", "RENDER_WEBHOOK_SECRET": SECRET})
    assert r.returncode == 0


def test_simulate_prints_routes():
    env = {"ROUTING_PATH": "examples/routing.yml", "APPRISE_CONFIG_PATH": "examples/apprise.yml"}
    r = run("simulate", "--type", "deploy_ended", "--status", "failed", "--service", "prod-api", env=env)
    assert r.returncode == 0, r.stderr
    assert "rule deploy-failed → tags ['alerts', 'deploys'] (failure)" in r.stdout
    assert "title: [prod-api] deploy_ended failed" in r.stdout
    r = run("simulate", "--type", "deploy_started", env=env)
    assert "no rule matched" in r.stdout


def test_send_test(catcher):
    r = run("send-test", "--tag", "alerts", env={"APPRISE_URLS": "alerts=" + catcher.url("a")})
    assert r.returncode == 0, r.stderr
    assert catcher.paths() == ["/a"]
    r = run("send-test", "--tag", "nope", env={"APPRISE_URLS": "alerts=" + catcher.url("a")})
    assert r.returncode == 1


def test_schema_matches_committed_file():
    r = run("schema")
    with open("schema/routing.schema.json") as fh:
        assert r.stdout == fh.read(), "run `render-apprise-router schema -o schema/routing.schema.json`"
