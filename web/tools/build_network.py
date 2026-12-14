#!/usr/bin/env python3
"""Build + validate the published agentic-web files for the Delhi Loop site.

This is this project's own small builder for the Open Agentic Web MVP
Profile 0.3 public artifacts. It mirrors what the spec requires of a
published bundle (spec sections 2.1-2.2, 3.2-3.3):

- delhi_loop.hocon is the authoring source (JSON syntax, which is a valid
  HOCON serialization; no includes, no environment substitutions).
- The builder expands commondefs replacement strings into instructions
  (single pass), validates the network, and writes the resolved
  delhi_loop.network.json.
- It also writes the discovery files derived from agent-manifest.json:
  agent-mcp.json, .well-known/nsdeploy.json (the manifest's linking
  block) and .well-known/nsdeploy-agent.json (the agent_mcp block).

Usage:  python3 web/tools/build_network.py [--check]
--check validates and compares without writing; exit 1 on any error.
"""
import json
import re
import sys
from pathlib import Path

WEB = Path(__file__).resolve().parent.parent
NETWORK = "delhi_loop"


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def expand(network):
    """Expand {placeholder} instructions from commondefs, one pass."""
    replacements = (
        network.get("commondefs", {}).get("replacement_strings", {})
    )
    out = json.loads(json.dumps(network))
    for agent in out.get("tools", []):
        text = agent.get("instructions")
        if text:
            for key, value in replacements.items():
                text = text.replace("{" + key + "}", value)
            agent["instructions"] = text
    return out


def validate(network, manifest):
    errors = []
    tools = network.get("tools", [])
    names = [t.get("name") for t in tools]
    if len(names) != len(set(names)):
        errors.append("duplicate agent/tool names in network")
    name_set = set(names)

    net_entries = manifest.get("networks", [])
    if len(net_entries) != 1:
        errors.append("manifest must list exactly one network")
        return errors
    entry = net_entries[0]
    if entry.get("name") != NETWORK:
        errors.append(f"manifest network name is {entry.get('name')!r}, expected {NETWORK!r}")
    front = entry.get("front_man")
    if front not in name_set:
        errors.append(f"front_man {front!r} is not an agent in the network")

    agent_tools = set(manifest.get("actions", {}).get("agentTools", []))
    website_names = {f"website_{a}" for a in agent_tools}

    for agent in tools:
        if "toolbox" in agent:
            if agent["name"] not in website_names:
                errors.append(f"toolbox stub {agent['name']!r} is not in manifest actions.agentTools")
            continue
        fn = agent.get("function", {})
        if not fn.get("description"):
            errors.append(f"agent {agent['name']!r} has no function.description")
        params = fn.get("parameters", {})
        if params.get("type") != "object" or "request" not in params.get("properties", {}):
            errors.append(f"agent {agent['name']!r} must accept a 'request' string parameter")
        if not agent.get("instructions"):
            errors.append(f"agent {agent['name']!r} has no instructions")
        for ref in agent.get("tools", []):
            if isinstance(ref, str) and (
                ref in name_set or ref.startswith("http://") or ref.startswith("https://")
            ):
                continue
            errors.append(f"agent {agent['name']!r} references unknown tool {ref!r}")

    # Reachability: every non-front agent must be callable from the front agent.
    front_agent = next(t for t in tools if t.get("name") == front)
    reachable = set(front_agent.get("tools", []))
    for agent in tools:
        if "toolbox" in agent or agent.get("name") == front:
            continue
        if agent["name"] not in reachable:
            errors.append(f"agent {agent['name']!r} is not reachable from the front agent")

    # Manifest/network agreement.
    meta = network.get("metadata", {})
    if entry.get("description") != meta.get("description"):
        errors.append("manifest description != network metadata.description")
    if entry.get("sample_queries") != meta.get("sample_queries"):
        errors.append("manifest sample_queries != network metadata.sample_queries")
    if entry.get("hocon") != f"./{NETWORK}.network.json":
        errors.append("manifest hocon must point at ./delhi_loop.network.json")

    # No placeholders or TODOs in published content.
    blob = json.dumps(network) + json.dumps(manifest)
    if "TODO" in blob or re.search(r"<[a-z_]+>", blob):
        errors.append("placeholder or TODO left in published files")

    # Private context: deny by default; this network declares no sly_data allowances.
    if "sly_data" in json.dumps([t.get("allow", {}) for t in tools]):
        errors.append("unexpected sly_data allowance declared")

    return errors


def outputs(network, manifest):
    resolved = expand(network)
    return {
        WEB / f"{NETWORK}.network.json": json.dumps(resolved, indent=2, ensure_ascii=False) + "\n",
        WEB / "agent-mcp.json": json.dumps(manifest["agent_mcp"], indent=2) + "\n",
        WEB / ".well-known" / "nsdeploy.json": json.dumps(manifest["linking"], indent=2) + "\n",
        WEB / ".well-known" / "nsdeploy-agent.json": json.dumps(manifest["agent_mcp"], indent=2) + "\n",
    }


def main():
    check = "--check" in sys.argv
    network = load_json(WEB / f"{NETWORK}.hocon")
    manifest = load_json(WEB / "agent-manifest.json")
    errors = validate(network, manifest)
    if errors:
        for e in errors:
            print(f"ERROR: {e}")
        return 1
    stale = []
    for path, content in outputs(network, manifest).items():
        if check:
            if not path.exists() or path.read_text(encoding="utf-8") != content:
                stale.append(str(path.relative_to(WEB)))
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
            print(f"wrote {path.relative_to(WEB)}")
    if check:
        if stale:
            print("STALE: " + ", ".join(stale))
            return 1
        print("OK: published files are up to date and valid")
    return 0


if __name__ == "__main__":
    sys.exit(main())
