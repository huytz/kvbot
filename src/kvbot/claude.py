"""Calls to the local claude CLI with a JSON schema."""

import json
import shutil
import subprocess
import tempfile


def ask_claude(cfg, prompt, system, schema, tools=""):
    """One headless call to the local Claude Code CLI; returns the structured answer."""
    exe = shutil.which(cfg["claude_bin"])
    if not exe:
        raise RuntimeError(f"command '{cfg['claude_bin']}' not found")
    cmd = [exe, "-p", "--model", cfg["claude_model"], "--output-format", "json",
           "--json-schema", json.dumps(schema), "--tools", tools, "--strict-mcp-config",
           "--no-session-persistence", "--system-prompt", system]
    if tools:
        cmd += ["--allowedTools", tools]                     # no prompt in headless mode
    with tempfile.TemporaryDirectory() as tmp:              # no project files or memory
        r = subprocess.run(cmd, input=prompt, capture_output=True, text=True,
                           timeout=cfg["claude_timeout"], cwd=tmp)
    try:
        data = json.loads(r.stdout[r.stdout.index("{"):r.stdout.rindex("}") + 1])
    except ValueError:
        raise RuntimeError(f"CLI output is not JSON (exit {r.returncode})") from None
    if r.returncode or data.get("is_error"):
        raise RuntimeError(str(data.get("result", ""))[:120] or f"exit code {r.returncode}")
    ans = data.get("structured_output")
    return ans if isinstance(ans, dict) else json.loads(data["result"])
