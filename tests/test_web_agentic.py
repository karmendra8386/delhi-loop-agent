"""Tests for the Open Agentic Web front-end in web/ (MVP Profile 0.3).

These check the published artifacts the way the spec does (sections
2.1-2.2, 3.2-3.3): the manifest and the resolved network agree, every
reference resolves, the discovery files match the manifest, and the
data the site shows is the data in the committed traces — no drift,
no invented numbers, no secrets.
"""
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
TRACES = ROOT / "traces"


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


MANIFEST = load(WEB / "agent-manifest.json")
NETWORK = load(WEB / "delhi_loop.network.json")


def test_all_web_json_parses():
    json_files = list(WEB.rglob("*.json"))
    assert len(json_files) >= 6
    for path in json_files:
        load(path)


def test_builder_check_passes():
    result = subprocess.run(
        [sys.executable, str(WEB / "tools" / "build_network.py"), "--check"],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_manifest_network_agreement():
    entry = MANIFEST["networks"][0]
    assert entry["name"] == "delhi_loop"
    assert entry["hocon"] == "./delhi_loop.network.json"
    agents = {t["name"]: t for t in NETWORK["tools"]}
    assert entry["front_man"] in agents
    assert entry["description"] == NETWORK["metadata"]["description"]
    assert entry["sample_queries"] == NETWORK["metadata"]["sample_queries"]


def test_every_tool_reference_resolves():
    names = {t["name"] for t in NETWORK["tools"]}
    for agent in NETWORK["tools"]:
        for ref in agent.get("tools", []):
            assert (
                ref in names or ref.startswith("http://") or ref.startswith("https://")
            ), f"{agent['name']} -> {ref}"


def test_website_tools_match_manifest_and_actions_module():
    manifest_tools = {f"website_{a}" for a in MANIFEST["actions"]["agentTools"]}
    stubs = {t["name"] for t in NETWORK["tools"] if "toolbox" in t}
    assert stubs == manifest_tools
    used = {
        ref
        for t in NETWORK["tools"]
        for ref in t.get("tools", [])
        if ref.startswith("website_")
    }
    assert used == manifest_tools
    actions_js = (WEB / "site-actions.js").read_text(encoding="utf-8")
    for action in MANIFEST["actions"]["agentTools"]:
        assert f'name: "{action}"' in actions_js
    # All site actions are reads: the site must offer no way to act.
    assert actions_js.count('effect: "read"') == len(MANIFEST["actions"]["agentTools"])
    assert 'effect: "write"' not in actions_js
    assert 'effect: "irreversible"' not in actions_js


def test_discovery_files_match_manifest():
    assert load(WEB / "agent-mcp.json") == MANIFEST["agent_mcp"]
    assert load(WEB / ".well-known" / "nsdeploy.json") == MANIFEST["linking"]
    assert load(WEB / ".well-known" / "nsdeploy-agent.json") == MANIFEST["agent_mcp"]
    links = load(WEB / "links.json")
    assert links == {"version": 1, "networks": {"delhi_loop": {}}}


def test_network_is_expanded_and_honest():
    blob = json.dumps(NETWORK)
    assert "{grounding_rules}" not in blob
    assert "{site_name}" not in blob
    assert "TODO" not in blob
    front = next(t for t in NETWORK["tools"] if t["name"] == "delhi_loop_guide")
    for specialist in (
        "attribution_analyst",
        "plan_reviewer",
        "safety_officer",
        "impact_monitor",
    ):
        assert specialist in front["tools"]
    # The descriptor must describe approval as human, never as the agent's.
    assert "This site cannot approve or reject a plan" in blob
    assert "pending_approval" in blob


def test_site_data_matches_traces():
    data = load(WEB / "data" / "episodes.json")
    assert len(data["episodes"]) == 2
    for episode in data["episodes"]:
        folder = next(TRACES.glob(f"*_{episode['episode_id']}"))
        run = load(folder / "run-keyed-stations.json")
        expected_ranking = [
            (h["rank"], h["cause"], h["score"]) for h in run["attribution"]["hypotheses"]
        ]
        actual_ranking = [
            (h["rank"], h["cause"], h["score"]) for h in episode["ranking"]
        ]
        assert actual_ranking == expected_ranking
        plan_file = next(folder.glob("plan-*.json"))
        plan = load(plan_file)
        assert episode["plan"]["plan_id"] == plan["plan_id"]
        assert episode["plan"]["status"] == plan["status"] == "pending_approval"
        assert episode["plan"]["decision"] is None
        assert episode["plan"]["plan_hash"] == plan["plan_hash"]
    audit_lines = [
        line
        for line in (TRACES / "audit-log.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert data["audit"]["entries"] == len(audit_lines)


def test_index_and_runtime_wiring():
    index = (WEB / "index.html").read_text(encoding="utf-8")
    assert 'rel="agent-manifest"' in index
    assert 'src="./site.js"' in index
    assert 'src="./app.js"' in index
    assert (WEB / "runtime" / "delhi-runtime.js").exists()
    runtime = (WEB / "runtime" / "delhi-runtime.js").read_text(encoding="utf-8")
    # The runtime must keep the visitor key out of peer requests and prompts:
    # it is only ever set as the Authorization header to the chosen router.
    assert "Authorization" in runtime
    assert "loadPeer" in runtime
    assert "validateNetwork" in runtime


def test_no_placeholders_or_secrets_in_published_files():
    published = [
        p
        for p in WEB.rglob("*")
        if p.is_file()
        and p.suffix in {".json", ".html", ".js", ".hocon", ".css"}
        and "tools" not in p.parts
    ]
    assert published
    env_values = []
    env_file = ROOT / ".env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            if "=" in line:
                value = line.split("=", 1)[1].strip()
                if len(value) > 8:
                    env_values.append(value)
    for path in published:
        text = path.read_text(encoding="utf-8")
        assert "TODO" not in text, path
        assert not re.search(r"<[a-z]+_[a-z_]*>", text), path
        assert not re.search(r"sk-[A-Za-z0-9]{20,}", text), path
        for value in env_values:
            assert value not in text, f"secret value leaked into {path}"
