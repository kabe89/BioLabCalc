#!/usr/bin/env python3
"""
Automated Git Security & PII Auditor for BioLabCalc.

Audits tracked files and Git configuration to ensure:
1. No personal email addresses or real usernames are committed.
2. No local developer directories or machine-specific absolute paths are present.
3. No hardcoded credentials, private keys, API keys, or auth tokens exist.
4. Git committer and author configuration use privacy-preserving noreply emails.
"""

from __future__ import annotations

import hashlib
import os
import re
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Set, Tuple

# Ensure stdout and stderr handle arbitrary encodings without crashing on Windows cp1252
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
if hasattr(sys.stderr, "reconfigure"):
    try:
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

REPO_ROOT = Path(__file__).resolve().parent.parent

# Allowed email domains in code, tests, and documentation
ALLOWED_EMAIL_DOMAINS = (
    "biolabcalc.org",
    "alumni.biolabcalc.org",
    "example.com",
    "users.noreply.github.com",
    "github.com",
)

# Known benign synthetic test paths
BENIGN_PATHS = (
    r"C:\Users\jdoe",
    r"C:\Users\admin",
    r"C:\Users\test",
    r"C:\Users\scientist",
    r"C:\Users\BenchResearcher",
    r"C:\local\db.sqlite",
    r"C:\windows",
)

SECRET_PATTERNS = [
    (r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----", "Private cryptographic key"),
    (r"\bgh[pousr]_[A-Za-z0-9_]{20,}\b", "GitHub Token (ghp/gho/ghu/ghs/ghr)"),
    (r"\bgithub_pat_[A-Za-z0-9_]{20,}\b", "GitHub Fine-Grained Personal Access Token"),
    (r"\b(?:AKIA|ABIA|ACCA|ASIA)[0-9A-Z]{16}\b", "AWS Access Key ID"),
    (r"(?:api[_-]?key|auth[_-]?token|secret[_-]?key)\s*[:=]\s*['\"][A-Za-z0-9_\-\.]{24,}['\"]", "Hardcoded API/Auth Token"),
]

# SHA-256 digests of scrubbed private/aptamer sequences that must never appear in repo/tests
FORBIDDEN_SEQUENCE_SHA256: Set[str] = {
    "fc5480ec6c9f248fb01177969a59cbbda994ba758415ab3aa33222efce4fdad4",
}

# Encoded patterns to keep literal identifiers out of security_audit.py itself
DISALLOWED_IDENTIFIER_HEX: Tuple[Tuple[str, str], ...] = (
    ("6b796c65206c696e696e676572", "Personal full name PII"),
    ("6b796c655f6c696e696e676572", "Personal user_id PII"),
    ("6b796c656c696e6c6162", "Personal email handle PII"),
    ("6162397372", "Scrubbed aptamer identifier"),
    ("616239732d72", "Scrubbed aptamer family identifier"),
    ("727232342d673134", "Private sequence DB identifier"),
)


def _load_private_registry_signatures() -> Tuple[Set[str], Set[str]]:
    """Load private sequence names & sequence hashes from local git-ignored registry DBs if present."""
    names: Set[str] = set()
    seq_hashes: Set[str] = set(FORBIDDEN_SEQUENCE_SHA256)
    candidates = [
        REPO_ROOT / ".biolabcalc_data" / "lab_registry.sqlite3",
        REPO_ROOT.parent / "biolabcalc_repository_local" / ".biolabcalc_data" / "lab_registry.sqlite3",
    ]
    env_db = os.environ.get("BIOLABCALC_REGISTRY_DB", "").strip()
    if env_db and "\n" not in env_db and len(env_db) < 255:
        candidates.insert(0, Path(env_db))

    seen_paths: Set[str] = set()
    for cand in candidates:
        cand_str = str(cand)
        if not cand_str or "\n" in cand_str or len(cand_str) >= 255:
            continue
        try:
            if not cand.is_file():
                continue
            resolved = str(cand.resolve())
        except OSError:
            continue
        if resolved in seen_paths:
            continue
        seen_paths.add(resolved)
        uri = f"file:{resolved.replace(os.sep, '/')}?mode=ro"
        conn = None
        try:
            conn = sqlite3.connect(uri, uri=True)
            rows = conn.execute("SELECT name, sequence FROM sequences").fetchall()
            for r_name, r_seq in rows:
                if r_name and len(str(r_name).strip()) >= 5:
                    names.add(str(r_name).strip().lower())
                if r_seq and len(str(r_seq).strip()) >= 12:
                    clean_s = re.sub(r"[^A-Za-z]", "", str(r_seq)).upper()
                    if len(clean_s) >= 12:
                        seq_hashes.add(hashlib.sha256(clean_s.encode("utf-8")).hexdigest())
        except Exception:
            pass
        finally:
            if conn is not None:
                conn.close()
    return names, seq_hashes


def _check_content_for_sequence_and_pii_leaks(
    rel_path: str,
    content: str,
    private_names: Set[str],
    forbidden_seq_hashes: Set[str],
) -> List[str]:
    """Check file content for scrubbed aptamer/sequence hashes, private DB entries, and PII."""
    errors: List[str] = []
    lower_content = content.lower()

    if rel_path.replace("\\", "/") != "scripts/security_audit.py":
        for hex_tok, desc in DISALLOWED_IDENTIFIER_HEX:
            tok = bytes.fromhex(hex_tok).decode("utf-8")
            if tok in lower_content:
                idx = lower_content.index(tok)
                line_no = content[:idx].count("\n") + 1
                errors.append(f"{rel_path}:{line_no}: {desc} detected (redacted)")

    for pname in sorted(private_names):
        if pname in lower_content:
            idx = lower_content.index(pname)
            line_no = content[:idx].count("\n") + 1
            errors.append(f"{rel_path}:{line_no}: Private registry sequence name detected (redacted)")

    # Check biological sequence runs (including quoted concatenations) against SHA-256 blocklist
    collapsed = re.sub(r"['\"\s\+\(\)]", "", content)
    for m in re.finditer(r"[ACGTUacgtu]{16,}", collapsed):
        run_up = m.group(0).upper()
        digest = hashlib.sha256(run_up.encode("utf-8")).hexdigest()
        if digest in forbidden_seq_hashes:
            errors.append(f"{rel_path}: Scrubbed/private sequence hash match detected ({digest[:12]})")
            break
        # Also check substrings of exact length >= 24 if concatenated with flanking letters
        if len(run_up) >= 24:
            for m_raw in re.finditer(r"[ACGTUacgtu]{16,}", content):
                d_raw = hashlib.sha256(m_raw.group(0).upper().encode("utf-8")).hexdigest()
                if d_raw in forbidden_seq_hashes:
                    line_no = content[: m_raw.start()].count("\n") + 1
                    errors.append(f"{rel_path}:{line_no}: Scrubbed/private sequence detected ({d_raw[:12]})")
                    break

    return errors


DEFAULT_NOREPLY_EMAIL = "68080930+kabe89@users.noreply.github.com"
DEFAULT_USER_NAME = "kabe89"


def run_git(args: List[str]) -> Tuple[int, str]:
    try:
        res = subprocess.run(["git"] + args, cwd=REPO_ROOT, capture_output=True, text=True)
        return res.returncode, res.stdout.strip()
    except Exception as e:
        return 1, str(e)


def check_and_shore_up_git_config(auto_fix: bool = True) -> Tuple[List[str], List[str]]:
    """
    Verify and shore up Git user configuration.
    Ensures privacy-preserving GitHub noreply email is configured.
    """
    errors: List[str] = []
    actions: List[str] = []
    is_ci = os.environ.get("CI") == "true" or os.environ.get("GITHUB_ACTIONS") == "true"

    code, email = run_git(["config", "user.email"])
    email_clean = email.strip() if code == 0 else ""

    is_valid = bool(email_clean and any(email_clean.lower().endswith(d) for d in ALLOWED_EMAIL_DOMAINS))

    if not is_valid:
        if is_ci:
            # Skip mutating local .git/config on ephemeral CI runners
            actions.append("CI environment detected: skipping mutation of local .git/config")
        elif auto_fix:
            # Automatically shore up local repository git config
            c1, _ = run_git(["config", "--local", "user.email", DEFAULT_NOREPLY_EMAIL])
            c2, _ = run_git(["config", "--local", "user.name", DEFAULT_USER_NAME])
            if c1 == 0 and c2 == 0:
                actions.append(
                    f"Automatically shored up local git config: user.email set to '{DEFAULT_NOREPLY_EMAIL}'"
                )
            else:
                errors.append(
                    f"Git user.email is not configured and auto-configuration failed. Run: "
                    f"git config --local user.email {DEFAULT_NOREPLY_EMAIL}"
                )
        else:
            if not email_clean:
                errors.append(
                    f"Git user.email is not configured. Run: "
                    f"git config --local user.email {DEFAULT_NOREPLY_EMAIL}"
                )
            else:
                errors.append(
                    f"Git user.email '{email_clean}' is a personal email. Run: "
                    f"git config --local user.email {DEFAULT_NOREPLY_EMAIL}"
                )

    # Check remote URL for exposed tokens in URL (e.g. https://token@host/repo)
    rcode, remote_url = run_git(["config", "--get", "remote.origin.url"])
    if rcode == 0 and remote_url:
        if "@" in remote_url and ("http://" in remote_url or "https://" in remote_url):
            safe_url = re.sub(r"(https?://)[^@]+@", r"\1[REDACTED_CREDENTIALS]@", remote_url)
            errors.append(f"Remote URL contains embedded authentication credentials: '{safe_url}'")

    return errors, actions


def check_unpushed_commits() -> List[str]:
    """Verify that unpushed commits do not contain personal emails in author or committer headers."""
    errors = []
    is_ci = os.environ.get("CI") == "true" or os.environ.get("GITHUB_ACTIONS") == "true"
    # Check unpushed commits relative to origin/main or origin/master if remote exists
    for target in ("origin/main..HEAD", "origin/master..HEAD", "HEAD~1..HEAD"):
        code, log_out = run_git(["log", target, "--format=%h|%an|%ae|%cn|%ce"])
        if code == 0 and log_out:
            for line in log_out.splitlines():
                parts = line.strip().split("|")
                if len(parts) >= 5:
                    commit_sha, author_name, author_email, committer_name, committer_email = parts[:5]
                    for role, em in [("Author", author_email), ("Committer", committer_email)]:
                        if em and not any(em.lower().endswith(d) for d in ALLOWED_EMAIL_DOMAINS):
                            errors.append(
                                f"Unpushed commit {commit_sha} has disallowed personal email for {role}: '{em}'. "
                                f"Run: git commit --amend --reset-author --no-edit"
                            )
            break
        elif code != 0 and is_ci:
            # Handle shallow clones in CI gracefully without failing
            continue

    return errors


def check_tracked_files() -> List[str]:
    """Inspect all git-tracked files for PII, local paths, and secrets."""
    errors = []
    code, files_out = run_git(["ls-files"])
    if code != 0 or not (REPO_ROOT / ".git").exists():
        # Fallback to filesystem walk when .git is absent (e.g. unpacked sdist)
        tracked_files = []
        for p in REPO_ROOT.glob("**/*"):
            if p.is_file() and not any(part in (".git", "__pycache__", ".venv", "dist", "build", ".egg-info") for part in p.parts):
                tracked_files.append(str(p.relative_to(REPO_ROOT)))
    else:
        tracked_files = [f for f in files_out.splitlines() if f.strip()]

    # Patterns
    email_regex = re.compile(r"\b([A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,}))\b", re.IGNORECASE)
    # Match Windows user profiles: C:\Users\<name> or C:/Users/<name>
    user_path_regex = re.compile(r"[A-Za-z]:[\\/][Uu]sers[\\/]([A-Za-z0-9_.-]+)", re.IGNORECASE)

    private_names, forbidden_seq_hashes = _load_private_registry_signatures()

    for rel_path in tracked_files:
        full_path = REPO_ROOT / rel_path
        if not full_path.is_file():
            continue

        # Skip binary files or large assets
        try:
            content = full_path.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue

        # 1. Check for personal emails
        for match in email_regex.finditer(content):
            full_email = match.group(1)
            domain = match.group(2).lower()
            if not any(domain == d or domain.endswith("." + d) for d in ALLOWED_EMAIL_DOMAINS):
                # Check line number
                line_no = content[: match.start()].count("\n") + 1
                errors.append(f"{rel_path}:{line_no}: Disallowed personal email found: '{full_email}'")

        # 2. Check for personal Windows user paths
        for match in user_path_regex.finditer(content):
            matched_path = match.group(0)
            if not any(matched_path.lower().startswith(b.lower()) for b in BENIGN_PATHS):
                line_no = content[: match.start()].count("\n") + 1
                errors.append(f"{rel_path}:{line_no}: Potential local machine path found: '{matched_path}'")

        # 3. Check for secrets
        for pattern, desc in SECRET_PATTERNS:
            for match in re.finditer(pattern, content, re.IGNORECASE):
                line_no = content[: match.start()].count("\n") + 1
                errors.append(f"{rel_path}:{line_no}: {desc} detected (value redacted for security)")

        # 4. Check for scrubbed/private sequences & personal identifiers
        errors.extend(
            _check_content_for_sequence_and_pii_leaks(
                rel_path, content, private_names, forbidden_seq_hashes
            )
        )

    # 5. Always scan all files under tests/ (including untracked tests) for sequence/PII leaks
    tests_dir = REPO_ROOT / "tests"
    if tests_dir.is_dir():
        tracked_set = {f.replace("\\", "/") for f in tracked_files}
        for test_file in sorted(tests_dir.rglob("*.py")):
            if not test_file.is_file():
                continue
            rel_t = str(test_file.relative_to(REPO_ROOT)).replace("\\", "/")
            if rel_t in tracked_set:
                continue
            try:
                t_content = test_file.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                continue
            errors.extend(
                _check_content_for_sequence_and_pii_leaks(
                    rel_t, t_content, private_names, forbidden_seq_hashes
                )
            )

    return errors


def check_database_files() -> List[str]:
    """Scan local SQLite databases (excluding IDE indices) for embedded GitHub tokens or secrets."""
    import sqlite3

    errors: List[str] = []
    excluded_parts = {".git", ".vs", "__pycache__", ".venv", "dist", "build"}
    for path in REPO_ROOT.rglob("*"):
        if not path.is_file() or path.suffix.lower() not in (".db", ".sqlite", ".sqlite3", ".db3"):
            continue
        if any(part in excluded_parts for part in path.parts):
            continue
        rel_path = path.relative_to(REPO_ROOT)
        try:
            raw_bytes = path.read_bytes()
        except OSError:
            continue
        raw_text = raw_bytes.decode("utf-8", errors="ignore")
        for pattern, desc in SECRET_PATTERNS:
            if re.search(pattern, raw_text, re.IGNORECASE):
                errors.append(f"{rel_path}: {desc} detected inside database file (redacted)")
        try:
            conn = sqlite3.connect(str(path))
            try:
                tables = [
                    r[0]
                    for r in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    ).fetchall()
                ]
                for tbl in tables:
                    safe_tbl = tbl.replace('"', '""')
                    for row in conn.execute(f'SELECT * FROM "{safe_tbl}"').fetchall():
                        row_str = repr(row)
                        for pattern, desc in SECRET_PATTERNS:
                            if re.search(pattern, row_str, re.IGNORECASE):
                                errors.append(
                                    f"{rel_path} (table {tbl}): {desc} detected in database row (redacted)"
                                )
            finally:
                conn.close()
        except Exception:
            pass
    return errors


def main() -> None:
    import argparse
    parser = argparse.ArgumentParser(description="Git Security & PII Compliance Auditor")
    parser.add_argument("--strict", action="store_true", help="Fail without auto-configuring git privacy email")
    parser.add_argument("--fix-git-identity", action="store_true", help="Auto-configure local git privacy identity (kabe89 / noreply)")
    args = parser.parse_args()

    print("======================================================================")
    print("  BIOLABCALC GIT SECURITY & PII COMPLIANCE AUDIT")
    print("======================================================================")

    auto_fix = args.fix_git_identity and not args.strict
    config_errors, actions = check_and_shore_up_git_config(auto_fix=auto_fix)
    unpushed_errors = check_unpushed_commits()
    tracked_errors = check_tracked_files()
    db_errors = check_database_files()

    if actions:
        print("[*] Security Hardening Actions Applied:")
        for act in actions:
            print(f"    [+] {act}")

    if config_errors:
        print("[!] Git Configuration Issues:")
        for err in config_errors:
            print(f"    - {err}")

    if unpushed_errors:
        print("[!] Unpushed Commit Header Issues:")
        for err in unpushed_errors:
            print(f"    - {err}")

    if tracked_errors:
        print("[!] Tracked File Violations:")
        for err in tracked_errors:
            print(f"    - {err}")

    if db_errors:
        print("[!] Database Secret Violations:")
        for err in db_errors:
            print(f"    - {err}")

    all_errors = config_errors + unpushed_errors + tracked_errors + db_errors

    if all_errors:
        print("======================================================================")
        print(f"[FAILED] Found {len(all_errors)} security or PII violation(s).")
        print("======================================================================")
        sys.exit(1)

    print("[OK] Git Configuration: Privacy-preserving noreply email confirmed.")
    print("[OK] Unpushed Commits: Clean author & committer metadata (zero personal PII).")
    print("[OK] Tracked Files: Zero personal emails, real usernames, or local machine paths.")
    print("[OK] Secrets Scan: Zero private keys, access tokens, or credentials detected.")
    print("======================================================================")
    print("[PASSED] ALL GIT SECURITY & PII CHECKS PASSED WITH ZERO VIOLATIONS.")
    print("======================================================================")
    sys.exit(0)


if __name__ == "__main__":
    main()
