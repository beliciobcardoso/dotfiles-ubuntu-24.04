#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = ["mcp>=1.2,<2"]
# ///
"""Índice local do repositório: mapa compacto e busca de arquivos relevantes, sem LLM.

CLI (sem dependências):  index.py map [dir] | find "consulta" [-k 10] [dir] | symbols arquivo
Servidor MCP:            uv run --script index.py serve
"""
import math
import os
import re
import subprocess
import sys
import unicodedata
from collections import Counter, defaultdict

CODE_EXT = {".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".c", ".h", ".cpp", ".hpp", ".cc", ".go", ".rs",
            ".java", ".kt", ".sh", ".bash", ".zsh", ".sql", ".md", ".mdx", ".yml", ".yaml", ".json", ".toml", ".ini",
            ".cfg", ".txt", ".html", ".css", ".scss", ".vue", ".svelte", ".tf", ".rb", ".php", ".cs", ".csv"}
SKIP_NAMES = {"package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock", "uv.lock", "Cargo.lock", "dependencies.lock"}
SKIP_DIRS = {"node_modules", ".git", "dist", "build", ".pio", "managed_components", "__pycache__", ".venv", "venv", "vendor", ".next"}
KEY_FILES = ("README.md", "AGENTS.md", "CLAUDE.md", "package.json", "pyproject.toml", "platformio.ini", "CMakeLists.txt",
             "Makefile", "docker-compose.yml", "docker-compose.yaml", "Dockerfile", "go.mod", "Cargo.toml")
STOP = set("""a o as os um uma de da do das dos em no na nos nas para por com sem que e ou se ao aos ja la mais mas
the an of to in on for with and or is are be it this that as at by from do does please pode podemos vamos quero
faz faca fazer fazendo use usar me meu minha esta este isso aqui agora entao tem ter""".split())

SYM = {
    ".py": [r"^\s*(?:async\s+)?(?:def|class)\s+(\w+)"],
    ".js": [r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?(?:function\*?|class)\s+(\w+)",
            r"^\s*(?:export\s+)?const\s+(\w+)\s*=\s*(?:async\s*)?(?:\([^)]*\)|\w+)\s*=>"],
    ".ts": [r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?(?:function\*?|class|interface|type|enum)\s+(\w+)",
            r"^\s*(?:export\s+)?const\s+(\w+)\s*=\s*(?:async\s*)?(?:\([^)]*\)|\w+)\s*=>"],
    ".c": [r"^\s*(?:class|struct|enum|namespace)\s+(\w+)", r"^#define\s+(\w+)",
           r"^\w[\w\s\*&:<>,]*?\b(\w+)\s*\([^;{]*\)\s*(?:const)?\s*\{?\s*$"],
    ".go": [r"^func\s+(?:\([^)]*\)\s*)?(\w+)", r"^type\s+(\w+)"],
    ".rs": [r"^\s*(?:pub\s+)?(?:fn|struct|enum|trait|mod)\s+(\w+)"],
    ".sh": [r"^(?:function\s+)?(\w+)\s*\(\)\s*\{?", r"^function\s+(\w+)"],
    ".md": [r"^#{1,4}\s+(.+?)\s*$"],
    ".sql": [r"(?i)^\s*create\s+(?:or\s+replace\s+)?(?:table|view|function|procedure)\s+(?:if\s+not\s+exists\s+)?([\w.\"]+)"],
}
ALIAS = {".jsx": ".js", ".mjs": ".js", ".cjs": ".js", ".tsx": ".ts", ".h": ".c", ".cpp": ".c", ".hpp": ".c", ".cc": ".c",
         ".java": ".ts", ".kt": ".ts", ".bash": ".sh", ".zsh": ".sh", ".mdx": ".md"}


def strip_accents(s):
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def tokens(text):
    text = strip_accents(text)
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", text)
    return [t for t in re.findall(r"[a-z0-9]+", text.lower()) if t not in STOP and len(t) > 1]


def list_files(root):
    try:
        out = subprocess.run(["git", "ls-files", "-co", "--exclude-standard"], cwd=root, capture_output=True, text=True, timeout=20)
        if out.returncode == 0:
            files = out.stdout.splitlines()
        else:
            raise RuntimeError
    except Exception:
        files = [os.path.relpath(os.path.join(d, f), root) for d, ds, fs in os.walk(root)
                 if not set(d.split(os.sep)) & SKIP_DIRS for f in fs]
    res = []
    for f in files:
        if set(f.split("/")) & SKIP_DIRS or os.path.basename(f) in SKIP_NAMES or ".min." in f:
            continue
        ext = os.path.splitext(f)[1].lower()
        full = os.path.join(root, f)
        if ext in CODE_EXT and os.path.isfile(full) and os.path.getsize(full) <= 400_000:
            res.append(f)
    return res


def read_symbols(path, ext):
    pats = [re.compile(p) for p in SYM.get(ALIAS.get(ext, ext), [])]
    syms, head = [], []
    try:
        with open(path, encoding="utf-8", errors="ignore") as fh:
            for i, line in enumerate(fh, 1):
                if i <= 40:
                    head.append(line)
                for p in pats:
                    m = p.match(line)
                    if m:
                        syms.append((m.group(1), i))
                        break
    except OSError:
        pass
    return syms, "".join(head)


def build(root):
    docs = {}
    for f in list_files(root):
        ext = os.path.splitext(f)[1].lower()
        syms, head = read_symbols(os.path.join(root, f), ext)
        tf = Counter()
        for t in tokens(f.replace("/", " ").replace("_", " ").replace("-", " ").replace(".", " ")):
            tf[t] += 4
        for name, _ in syms:
            for t in tokens(name):
                tf[t] += 2
        for t in tokens(head):
            tf[t] += 1
        docs[f] = {"tf": tf, "syms": syms, "len": sum(tf.values()) or 1}
    return docs


def find(root, query, k=10):
    docs = build(root)
    q = tokens(query)
    if not docs or not q:
        return []
    n = len(docs)
    df = Counter(t for d in docs.values() for t in d["tf"])
    avg = sum(d["len"] for d in docs.values()) / n
    scored = []
    for f, d in docs.items():
        s = 0.0
        for t in set(q):
            tf = d["tf"].get(t, 0)
            if tf:
                idf = math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5))
                s += idf * tf * 2.2 / (tf + 1.2 * (0.25 + 0.75 * d["len"] / avg))
        if s > 0:
            scored.append((s, f))
    scored.sort(reverse=True)
    qs = set(q)
    out = []
    for s, f in scored[:k]:
        hits = [(nm, ln) for nm, ln in docs[f]["syms"] if qs & set(tokens(nm))][:4]
        out.append((f, round(s, 2), hits))
    return out


def fmt_find(res):
    if not res:
        return "Nenhum arquivo relevante encontrado."
    lines = []
    for f, s, hits in res:
        extra = "  " + ", ".join(f"{n}:{ln}" for n, ln in hits) if hits else ""
        lines.append(f"{f}  ({s}){extra}")
    return "\n".join(lines)


def repo_map(root, max_dirs=25):
    files = list_files(root)
    if not files:
        return "Nenhum arquivo de código encontrado."
    exts = Counter(os.path.splitext(f)[1].lower() or "(sem ext)" for f in files)
    dirs = Counter("/".join(f.split("/")[:2]) if f.count("/") >= 2 else (f.split("/")[0] if "/" in f else ".") for f in files)
    present = [k for k in KEY_FILES if k in files] + sorted(f for f in files if f.startswith(".github/workflows/"))[:5]
    out = [f"{len(files)} arquivos | " + ", ".join(f"{e} {c}" for e, c in exts.most_common(6)),
           "Arquivos-chave: " + (", ".join(present) or "nenhum"), "Diretórios (arquivos):"]
    out += [f"  {d}/ {c}" if d != "." else f"  (raiz) {c}" for d, c in dirs.most_common(max_dirs)]
    return "\n".join(out)


def file_symbols(root, path):
    ext = os.path.splitext(path)[1].lower()
    syms, _ = read_symbols(os.path.join(root, path), ext)
    return "\n".join(f"{ln}: {nm}" for nm, ln in syms[:200]) or "Nenhum símbolo reconhecido."


def serve():
    from mcp.server.fastmcp import FastMCP
    mcp = FastMCP("repo-index")

    @mcp.tool(name="repo_map")
    def repo_map_tool(path: str = ".") -> str:
        """Visão geral compacta do repositório: tamanho, linguagens, arquivos-chave e diretórios principais."""
        return repo_map(os.path.abspath(path))

    @mcp.tool()
    def find_relevant(query: str, k: int = 10, path: str = ".") -> str:
        """Ranqueia os arquivos do repositório mais relevantes para uma descrição de tarefa (busca léxica em caminhos,
        símbolos e cabeçalhos). Use antes de ler arquivos, para não varrer o repositório inteiro."""
        return fmt_find(find(os.path.abspath(path), query, max(1, min(k, 30))))

    @mcp.tool()
    def symbols(file: str, path: str = ".") -> str:
        """Lista funções, classes e títulos de um arquivo, com número da linha."""
        return file_symbols(os.path.abspath(path), file)

    mcp.run()


def main(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return
    cmd, rest = argv[0], argv[1:]
    if cmd == "serve":
        serve()
    elif cmd == "map":
        print(repo_map(os.path.abspath(rest[0] if rest else ".")))
    elif cmd == "find":
        k = 10
        if "-k" in rest:
            i = rest.index("-k"); k = int(rest[i + 1]); rest = rest[:i] + rest[i + 2:]
        print(fmt_find(find(os.path.abspath(rest[1] if len(rest) > 1 else "."), rest[0], k)))
    elif cmd == "symbols":
        print(file_symbols(os.getcwd(), rest[0]))
    else:
        print(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
