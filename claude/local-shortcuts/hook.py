#!/usr/bin/env python3
"""Hook UserPromptSubmit: roda atalhos locais sem chamar o LLM.

Só age se o prompt INTEIRO casar com uma frase cadastrada em shortcuts.json.
Qualquer erro deixa o prompt seguir normalmente (nunca bloqueia por falha).
"""
import json
import os
import re
import subprocess
import sys
import time
import unicodedata

HERE = os.path.dirname(os.path.realpath(__file__))
STATE = os.path.join(os.environ.get("XDG_STATE_HOME", os.path.expanduser("~/.local/state")), "claude-local-shortcuts")
MAX_OUT = 3000
TIMEOUT = 20


def norm(s):
    s = unicodedata.normalize("NFKD", s.lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return " ".join(s.strip().rstrip("?!.").split())


def log(entry):
    try:
        os.makedirs(STATE, exist_ok=True)
        with open(os.path.join(STATE, "log.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": int(time.time()), **entry}, ensure_ascii=False) + "\n")
    except Exception:
        pass


def build_table(cfg, cwd):
    table = {}
    scopes = [cfg.get("global", {})]
    for path, shortcuts in cfg.get("projects", {}).items():
        p = os.path.expanduser(path).rstrip("/")
        if cwd == p or cwd.startswith(p + "/"):
            scopes.append(shortcuts)
    for scope in scopes:
        for name, spec in scope.items():
            for phrase in [name] + spec.get("aliases", []):
                table[norm(phrase)] = (name, spec)
    return table


def block(reason):
    print(json.dumps({"decision": "block", "reason": reason}, ensure_ascii=False))


def main():
    data = json.load(sys.stdin)
    if data.get("hook_event_name") != "UserPromptSubmit":
        return
    prompt = data.get("prompt", "")
    if not prompt or len(prompt) > 100:
        return
    cwd = os.path.realpath(data.get("cwd") or os.getcwd())
    cfg = json.load(open(os.path.join(HERE, "shortcuts.json"), encoding="utf-8"))
    table = build_table(cfg, cwd)
    key = norm(prompt)

    if key == "atalhos":
        lines = sorted({f"- {n}{' [ação]' if s.get('action') else ''}: {s['cmd']}" for n, s in table.values()})
        block("Atalhos locais (sem LLM). Digite o nome exato:\n" + "\n".join(lines))
        log({"shortcut": "atalhos", "cwd": cwd})
        return

    hit = table.get(key)
    if not hit:
        return
    name, spec = hit
    limit = spec.get("timeout", TIMEOUT)
    t0 = time.time()
    try:
        r = subprocess.run(spec["cmd"], shell=True, executable="/bin/bash", cwd=cwd, capture_output=True,
                           text=True, timeout=limit, stdin=subprocess.DEVNULL)
        out = (r.stdout + r.stderr).strip() or "(sem saída)"
        rc = r.returncode
    except subprocess.TimeoutExpired:
        out, rc = f"(interrompido após {limit}s)", 124
    if len(out) > MAX_OUT:
        out = out[:MAX_OUT] + f"\n... (truncado, {len(out)} caracteres)"
    head = f"Atalho local, sem LLM: {name}\n$ {spec['cmd']}\n\n"
    block(head + out + (f"\n\n[código de saída {rc}]" if rc else ""))
    log({"shortcut": name, "cwd": cwd, "rc": rc, "ms": int((time.time() - t0) * 1000)})


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        log({"error": repr(e)})
    sys.exit(0)
