"""Bounded, passive inspection of committed regular blobs. Never run project code."""
from __future__ import annotations

import ast
import json
import re
from collections import Counter
from pathlib import PurePosixPath

from .repository import GitError, valid_oid

STATIC_SECTIONS = ("architecture", "technology", "dependencies", "documentation",
                   "testing", "infrastructure", "code_quality", "security")
MAX_TREE_ENTRIES = 20000
MAX_BLOBS = 80
MAX_BLOB_BYTES = 65536
MAX_TOTAL_BYTES = 1024 * 1024
MAX_ROWS = 100
LANGUAGES = {".py": "Python", ".js": "JavaScript", ".jsx": "JavaScript",
             ".mjs": "JavaScript", ".cjs": "JavaScript", ".ts": "TypeScript",
             ".tsx": "TypeScript", ".go": "Go", ".rs": "Rust", ".java": "Java",
             ".kt": "Kotlin", ".cs": "C#", ".php": "PHP", ".rb": "Ruby",
             ".c": "C", ".h": "C/C++", ".cpp": "C++", ".swift": "Swift",
             ".vue": "Vue", ".svelte": "Svelte", ".sh": "Shell", ".sql": "SQL",
             ".html": "HTML", ".css": "CSS", ".dart": "Dart"}
MANIFESTS = {"package.json": "npm", "requirements.txt": "PyPI",
             "pyproject.toml": "PyPI", "go.mod": "Go", "cargo.toml": "crates.io",
             "gemfile": "RubyGems", "composer.json": "Packagist", "pom.xml": "Maven"}
LOCKFILES = {"package-lock.json", "pnpm-lock.yaml", "yarn.lock", "bun.lock", "bun.lockb",
             "uv.lock", "poetry.lock", "pipfile.lock", "cargo.lock", "go.sum",
             "gemfile.lock", "composer.lock"}
FRAMEWORKS = {"react": "React", "next": "Next.js", "vue": "Vue", "nuxt": "Nuxt",
              "svelte": "Svelte", "@sveltejs/kit": "SvelteKit", "express": "Express",
              "fastify": "Fastify", "hono": "Hono", "vite": "Vite", "django": "Django",
              "flask": "Flask", "fastapi": "FastAPI", "pytest": "pytest",
              "vitest": "Vitest", "jest": "Jest", "playwright": "Playwright",
              "typescript": "TypeScript", "wrangler": "Cloudflare Wrangler"}
SKIP_DIRS = {"node_modules", "vendor", ".venv", "venv", "dist", "build", "target",
             "__pycache__", ".git", "coverage"}
SAFE_PATH = re.compile(r"^[A-Za-z0-9_@.+ /()-]{1,256}$")
PACKAGE = re.compile(r"^[A-Za-z0-9_@./+-]{1,160}$")
VERSION = re.compile(r"^[A-Za-z0-9.*^~<>=!, +_|-]{1,100}$")
EXACT_VERSION = re.compile(r"^v?\d+(?:\.\d+){0,3}(?:[-+][A-Za-z0-9.-]+)?$")
SECRET_PATTERNS = (
    ("private_key_block", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----[ \t]*\r?\n(?:[A-Za-z0-9+/=]{16,76}[ \t]*\r?\n){2,}-----END (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----")),
    ("github_token_pattern", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{50,})\b")),
    ("aws_access_key_pattern", re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b")),
    ("credential_assignment", re.compile(r"""(?i)\b(?:api[_-]?key|client[_-]?secret|password|access[_-]?token)\s*[:=]\s*["'][^"'\r\n]{16,}["']""")),
)


def safe_path(path):
    return (bool(SAFE_PATH.fullmatch(path)) and not path.startswith("/")
            and not any(p in ("", ".", "..") for p in path.split("/"))
            and not any(p in SKIP_DIRS for p in path.lower().split("/")))


def sensitive(path):
    name = PurePosixPath(path).name.lower()
    return (name.startswith(".env") or name in {"credentials", "credentials.json", ".npmrc",
            ".pypirc", "id_rsa", "id_ed25519", "secrets.json", "secrets.yaml", "secrets.yml"}
            or name.endswith((".pem", ".key", ".p12", ".pfx", ".kdbx"))
            or any(p in {"secrets", "credentials", ".ssh"} for p in path.lower().split("/")))


def read_tree(repo, snapshot):
    raw = repo.run("ls-tree", "-r", "-l", "-z", "--full-tree", snapshot, "--")
    entries = []
    skipped = 0
    total = 0
    for record in raw.split(b"\0"):
        if not record:
            continue
        total += 1
        try:
            head, path = record.split(b"\t", 1)
            mode, kind, oid, size = head.split()
            name = path.decode("utf-8")
            oid = oid.decode("ascii")
            if not valid_oid(oid):
                raise ValueError
            if (not safe_path(name) or len(entries) >= MAX_TREE_ENTRIES
                    or kind != b"blob" or mode not in (b"100644", b"100755")):
                skipped += 1
                continue
            entries.append((name, oid, int(size)))
        except (ValueError, UnicodeError):
            skipped += 1
    return entries, total, skipped


def read_blob(repo, oid, size):
    if not valid_oid(oid) or not 0 <= size <= MAX_BLOB_BYTES:
        return None
    raw = repo.run("cat-file", "blob", oid)
    if len(raw) != size or b"\0" in raw:
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeError:
        return None


def dependency(name, version, ecosystem, manifest, scope):
    if not isinstance(name, str) or not PACKAGE.fullmatch(name):
        return None
    if not isinstance(version, str):
        version = None
    if version and not VERSION.fullmatch(version):
        version = None
    # Never retain URLs, credentials, Git references or arbitrary manifest text.
    exact = version.lstrip("=") if version and EXACT_VERSION.fullmatch(version.lstrip("=")) else None
    return {"name": name, "declared_version": version, "exact_declared_version": exact,
            "ecosystem": ecosystem, "manifest": manifest, "scope": scope}


def parse_manifest(path, text):
    name = PurePosixPath(path).name.lower()
    rows = []
    parsed = False

    def add(pkg, version, scope):
        row = dependency(pkg, version, MANIFESTS[name], path, scope)
        if row:
            rows.append(row)

    if name in ("package.json", "composer.json"):
        try:
            obj = json.loads(text)
            if not isinstance(obj, dict):
                return [], False
            for key, scope in (("dependencies", "runtime"), ("devDependencies", "development"),
                               ("optionalDependencies", "optional"), ("peerDependencies", "peer"),
                               ("require", "runtime"), ("require-dev", "development")):
                values = obj.get(key, {})
                if isinstance(values, dict):
                    for pkg, version in values.items():
                        add(pkg, version, scope)
            parsed = True
        except (ValueError, RecursionError):
            pass
    elif name == "requirements.txt":
        parsed = True
        for line in text.splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            match = re.fullmatch(r"([A-Za-z0-9_.-]+)(?:\[[A-Za-z0-9_,.-]+\])?\s*((?:==|>=|<=|~=|!=|>|<)[A-Za-z0-9.*+!,<>=~ -]+)?", line)
            if match:
                add(match[1], match[2].removeprefix("==") if match[2] else None, "runtime")
            else:
                parsed = False
    elif name == "go.mod":
        parsed = True
        in_require = False
        for line in text.splitlines():
            line = line.split("//", 1)[0].strip()
            if line == "require (":
                in_require = True
            elif line == ")":
                in_require = False
            elif in_require or line.startswith("require "):
                match = re.fullmatch(r"([A-Za-z0-9_./-]+)\s+(v[A-Za-z0-9.+-]+)", line.removeprefix("require "))
                if match:
                    add(match[1], match[2], "runtime")
                else:
                    parsed = False
    elif name in ("pyproject.toml", "cargo.toml"):
        # Python 3.10 keeps its zero-dependency CLI; TOML manifests are flagged
        # as unparsed when the stdlib parser is unavailable.
        try:
            import tomllib
            obj = tomllib.loads(text)
            parsed = True
            if name == "pyproject.toml":
                project = obj.get("project", {})
                groups = [("runtime", project.get("dependencies", []))]
                groups.extend(("optional", values) for values in project.get("optional-dependencies", {}).values())
                for scope, values in groups:
                    for value in values:
                        match = re.fullmatch(r"([A-Za-z0-9_.-]+)(?:\[[A-Za-z0-9_,.-]+\])?\s*((?:==|>=|<=|~=|!=|>|<)[A-Za-z0-9.*+!,<>=~ -]+)?", value)
                        if match:
                            add(match[1], match[2].removeprefix("==") if match[2] else None, scope)
                        else:
                            parsed = False
                if obj.get("tool", {}).get("poetry", {}).get("dependencies"):
                    parsed = False
            else:
                for key, scope in (("dependencies", "runtime"), ("dev-dependencies", "development"), ("build-dependencies", "build")):
                    for pkg, version in obj.get(key, {}).items():
                        if isinstance(version, dict):
                            if any(k in version for k in ("git", "path", "workspace")):
                                parsed = False
                            version = version.get("version")
                        add(pkg, version, scope)
                if obj.get("target") or obj.get("workspace"):
                    parsed = False
        except (ImportError, ValueError, TypeError, AttributeError, RecursionError):
            parsed = False
    return rows, parsed


def collect_static(repo, snapshot):
    """Return status, reason and metrics per section, with no raw source output."""
    if snapshot is None:
        return {name: ("not_applicable", "empty_repository", None) for name in STATIC_SECTIONS}
    try:
        entries, total, skipped = read_tree(repo, snapshot)
    except GitError:
        return {name: ("unavailable", "tree_unavailable_or_budget_exceeded", None) for name in STATIC_SECTIONS}
    counts, directories, language_bytes = Counter(), Counter(), Counter()
    manifests, locks, docs, tests, infra, source = [], [], [], [], [], []
    credential_paths = 0
    credential_templates = 0
    for path, oid, size in entries:
        lower = path.lower()
        name = PurePosixPath(lower).name
        if sensitive(path):
            if name.endswith((".example", ".sample", ".template", ".dist")):
                credential_templates += 1
            else:
                credential_paths += 1
            continue
        directories[path.split("/")[0] if "/" in path else "(root)"] += 1
        lang = LANGUAGES.get(PurePosixPath(lower).suffix)
        if lang:
            counts[lang] += 1
            language_bytes[lang] += size
            source.append((path, oid, size))
        if name in MANIFESTS or name.startswith("requirements"):
            manifests.append((path, oid, size))
        if name in LOCKFILES:
            locks.append(path)
        if name.startswith(("readme", "license", "changelog", "contributing", "security.md")) or lower.startswith("docs/"):
            docs.append(path)
        if (any(p in ("tests", "test", "__tests__", "spec") for p in lower.split("/"))
                or name.startswith("test_") or any(x in name for x in (".test.", ".spec."))):
            tests.append(path)
        if (lower.startswith(".github/workflows/") or name.startswith(("dockerfile", "compose.", "docker-compose.", "wrangler."))
                or name in {"render.yaml", "render.yml", "vercel.json", "netlify.toml", "fly.toml",
                            ".gitlab-ci.yml", "jenkinsfile", "terraform.tf", "pulumi.yaml"}
                or lower.endswith(".tf")):
            infra.append(path)
    # Prioritize manifests, then sample ordinary source blobs in deterministic tree order.
    dependencies, findings, large_files, complex_functions = [], [], [], []
    inspected, used, manifest_reads, skipped_blobs = 0, 0, 0, 0
    unread_manifests = set(path for path, _, _ in manifests)
    candidates = list(dict.fromkeys(manifests + source))
    for path, oid, size in candidates:
        if inspected >= MAX_BLOBS or used + size > MAX_TOTAL_BYTES or size > MAX_BLOB_BYTES:
            skipped_blobs += 1
            continue
        inspected += 1
        used += size
        try:
            text = read_blob(repo, oid, size)
        except GitError:
            text = None
        if text is None:
            skipped_blobs += 1
            continue
        if path in unread_manifests:
            rows, parsed = parse_manifest(path, text)
            dependencies.extend(rows)
            if parsed:
                unread_manifests.discard(path)
                manifest_reads += 1
        lines = text.count("\n") + bool(text and not text.endswith("\n"))
        if lines >= 400:
            large_files.append({"path": path, "lines": lines})
        if path.lower().endswith(".py"):
            try:
                for node in ast.walk(ast.parse(text)):
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        branches = sum(isinstance(n, (ast.If, ast.For, ast.AsyncFor, ast.While, ast.Try, ast.Match, ast.IfExp))
                                       for n in ast.walk(node))
                        if branches >= 10 and len(complex_functions) < MAX_ROWS:
                            complex_functions.append({"path": path, "line": node.lineno, "branch_nodes": branches})
            except (SyntaxError, ValueError, RecursionError):
                pass
        for kind, regex in SECRET_PATTERNS:
            match = regex.search(text)
            if match and len(findings) < MAX_ROWS:
                # Only the category and location; no matched value or snippet.
                findings.append({"kind": kind, "path": path,
                                 "line": text.count("\n", 0, match.start()) + 1,
                                 "confidence": "heuristic",
                                 "context": "test_or_fixture" if path in tests or any(p in ("fixtures", "examples") for p in path.lower().split("/")) else "source_or_manifest"})
    dep_count = len(dependencies)
    frameworks = sorted({FRAMEWORKS[r["name"].lower()] for r in dependencies if r["name"].lower() in FRAMEWORKS})
    def bounded(items):
        return items[:MAX_ROWS]
    tree_status = "partial" if skipped or len(directories) > MAX_ROWS else "complete"
    tree_reason = "tree_entries_skipped_or_truncated" if tree_status == "partial" else None
    def inventory(items, metrics):
        partial = bool(skipped or len(items) > MAX_ROWS)
        return ("partial" if partial else "complete", "inventory_limited" if partial else None, metrics)
    dep_partial = bool(unread_manifests or skipped or dep_count > MAX_ROWS)
    return {
        "architecture": (tree_status, tree_reason, {"tree_entries": total, "skipped_entries": skipped,
            "regular_entries_inspected": len(entries), "directories": [{"path": p, "files": n} for p, n in directories.most_common(MAX_ROWS)],
            "entry_point_candidates": bounded([p for p, _, _ in source if PurePosixPath(p.lower()).stem in {"main", "index", "app", "server", "__main__", "manage"}])}),
        "technology": ("partial" if skipped or unread_manifests else "complete",
            "inventory_or_manifest_limited" if skipped or unread_manifests else None,
            {"language_estimates": [{"language": lang, "files": count, "bytes": language_bytes[lang]} for lang, count in counts.most_common()],
             "framework_signals": frameworks, "basis": "file_extensions_and_declared_dependencies"}),
        "dependencies": ("partial" if dep_partial else "complete", "manifest_or_row_limit" if dep_partial else None,
            {"declared_dependencies": bounded(dependencies), "total_declarations": dep_count,
             "manifests": bounded([p for p, _, _ in manifests]), "parsed_manifests": manifest_reads,
             "unparsed_manifests": bounded(sorted(unread_manifests)), "lockfiles": bounded(locks),
             "version_basis": "declared_not_resolved", "advisory_status": "not_checked"}),
        "documentation": inventory(docs, {"file_count": len(docs), "files": bounded(docs),
            "readme_present": any(PurePosixPath(p.lower()).name.startswith("readme") for p in docs),
            "basis": "file_presence_only"}),
        "testing": inventory(tests, {"test_file_candidates": len(tests), "files": bounded(tests),
            "test_execution": "not_run", "coverage": None}),
        "infrastructure": inventory(infra, {"configuration_files": bounded(infra), "file_count": len(infra),
            "workflow_files": sum(p.lower().startswith(".github/workflows/") for p in infra),
            "deployment_verified": False}),
        "code_quality": ("partial", "bounded_static_sample_not_full_lint",
            {"source_file_candidates": len(source), "blob_attempts": inspected, "bytes_budgeted": used,
             "skipped_blob_candidates": skipped_blobs, "large_files": bounded(sorted(large_files, key=lambda r: -r["lines"])),
             "python_branch_node_indicators": complex_functions, "basis": "heuristic_not_cyclomatic_complexity"}),
        "security": ("partial", "heuristic_sample_no_advisory_or_exploit_verification",
            {"potential_credential_files": credential_paths, "credential_template_files": credential_templates, "findings": findings, "blob_attempts": inspected,
             "advisory_status": "not_checked", "secret_values_retained": False,
             "basis": "pattern_matches_only_not_confirmed_exposure"}),
    }
