#!/usr/bin/env python3
"""OMP conformance kit runner, editors' draft v0.6.

Validates memory objects against the kit's schemas plus the checks a schema cannot
express (calendar dates, identifier uniqueness within an export, credential-like content).
Passing makes no conformance claim: the draft is not adopted.

Usage:
  python run.py check PATH [--profile minimal|audit] [--proposals I-4,U-2,...] [--json]
  python run.py roundtrip IN_DIR OUT_DIR [--json]
  python run.py golden MD_FILE JSON_FILE
  python run.py selftest

PATH is a .json file (one memory, a list of memories, or an export envelope with a
"memories" list), a .md file with YAML front matter, or a directory of either.
Requires: jsonschema>=4.18. Optional: PyYAML, for .md files and golden pairs.
Exit status: 0 when nothing FAILs, 1 otherwise.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import re
import sys
import unicodedata
from pathlib import Path

try:
    from jsonschema import Draft202012Validator
    from referencing import Registry, Resource
except ImportError:  # pragma: no cover
    sys.exit("run.py needs jsonschema>=4.18 (pip install jsonschema)")

HERE = Path(__file__).resolve().parent
SCHEMAS = HERE / "schema"
FIXTURES = HERE / "fixtures"
TIMESTAMP_FIELDS = ("created_at", "valid_from", "valid_until", "updated_at")
DT_RE = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})[Tt ](\d{2}):(\d{2})(?::(\d{2})(?:\.\d+)?)?([Zz]|[+-]\d{2}(?::?\d{2})?)?$"
)

# Credential patterns adapted from omp-cloudflare's portable credential check (Apache-2.0).
# Heuristic, not a classifier: findings are WARN unless --strict-credentials (issue #34).
CRED_KEY = re.compile(
    r"^(?:password|passwd|api[_-]?key|access[_-]?token|refresh[_-]?token|auth(?:orization)?[_-]?token"
    r"|client[_-]?secret|private[_-]?key|secret[_-]?key)$", re.I)
CRED_ASSIGN = re.compile(
    r"\b(?:password|passwd|api[_ -]?key|access[_ -]?token|refresh[_ -]?token|client[_ -]?secret"
    r"|private[_ -]?key|secret[_ -]?key)[\"']?[ \t]*[:=][ \t]*[\"']?[^\s\"',;}]+", re.I)
CRED_KNOWN = re.compile(
    r"-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----|\bBearer\s+[a-z0-9._~+/-]{12,}={0,2}"
    r"|\b(?:gh[pousr]_[a-z0-9]{20,}|github_pat_[a-z0-9_]{20,}|sk-[a-z0-9_-]{20,}|AKIA[0-9A-Z]{16})", re.I)
CRED_URL = re.compile(r"https?://[^\s/:@]+:[^\s/@]+@", re.I)


class Finding:
    def __init__(self, level, source, pointer, section, message):
        self.level, self.source, self.pointer = level, source, pointer
        self.section, self.message = section, message

    def as_dict(self):
        return dict(level=self.level, source=self.source, pointer=self.pointer,
                    section=self.section, message=self.message)

    def __str__(self):
        return f"{self.level:4} {self.source} :: {self.pointer} :: {self.section} :: {self.message}"


# ---------------------------------------------------------------- schemas

def _load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _registry():
    minimal = _load(SCHEMAS / "memory-object.v0.6.minimal.schema.json")
    return minimal, Registry().with_resource(minimal["$id"], Resource.from_contents(minimal))


def validators(profile: str, proposals: list[str]):
    minimal, reg = _registry()
    base = minimal if profile == "minimal" else _load(SCHEMAS / "memory-object.v0.6.audit.schema.json")
    out = [(base, Draft202012Validator(base, registry=reg))]
    if profile == "audit":
        out.insert(0, (minimal, None))  # sections lookup only
    for p in proposals:
        f = SCHEMAS / "proposals" / f"{p}.schema.json"
        if not f.exists():
            sys.exit(f"unknown proposal {p}; have: " + ", ".join(
                sorted(x.name.split(".")[0] for x in (SCHEMAS / "proposals").glob("*.json"))))
        s = _load(f)
        out.append((s, Draft202012Validator(s, registry=reg)))
    return [(s, v) for s, v in out if v is not None], minimal


def _section(schema, minimal, field):
    for s in (schema, minimal):
        sec = s.get("x-sections", {})
        if field in sec:
            return sec[field]
    return schema.get("x-sections", {}).get("(record)", minimal["x-sections"]["(record)"])


# ---------------------------------------------------------------- loading

def _yaml():
    try:
        import yaml
    except ImportError:
        return None

    class NoDates(yaml.SafeLoader):
        pass
    # Keep timestamps as the strings they were written as.
    NoDates.yaml_implicit_resolvers = {
        k: [(tag, rx) for tag, rx in v if tag != "tag:yaml.org,2002:timestamp"]
        for k, v in yaml.SafeLoader.yaml_implicit_resolvers.items()}
    return lambda text: yaml.load(text, Loader=NoDates)


def parse_markdown(path: Path):
    """Front matter between --- lines, then the body. Kit convention (not standardized):
    one blank line after the closing --- is dropped, and so is the final newline."""
    load = _yaml()
    if load is None:
        raise RuntimeError("PyYAML is needed to read .md files (pip install pyyaml)")
    text = path.read_text(encoding="utf-8")
    m = re.match(r"^---\n(.*?)\n---\n(.*)$", text, re.S)
    if not m:
        raise ValueError("no front matter")
    meta = load(m.group(1)) or {}
    body = m.group(2)
    if body.startswith("\n"):
        body = body[1:]
    meta["body"] = body[:-1] if body.endswith("\n") else body
    return meta


def load_records(path: Path):
    """Yield (label, record_or_None, error_or_None, is_json)."""
    files = sorted(p for p in path.rglob("*") if p.suffix in (".json", ".md")) if path.is_dir() else [path]
    for f in files:
        label = str(f.relative_to(path)) if path.is_dir() else f.name
        try:
            if f.suffix == ".md":
                yield label, parse_markdown(f), None, False
                continue
            data = _load(f)
        except Exception as e:  # noqa: BLE001
            yield label, None, f"cannot parse: {e}", f.suffix == ".json"
            continue
        if isinstance(data, list):
            for i, r in enumerate(data):
                yield f"{label}[{i}]", r, None, True
        elif isinstance(data, dict) and isinstance(data.get("memories"), list):
            for i, r in enumerate(data["memories"]):
                yield f"{label}#memories[{i}]", r, None, True
        else:
            yield label, data, None, True


# ---------------------------------------------------------------- checks

def _ptr(path):
    return "/".join(str(p) for p in path) or "(record)"


def _check_timestamp(value):
    m = DT_RE.match(value) if isinstance(value, str) else None
    if not m:
        return None, None
    y, mo, d, h, mi, s, off = m.groups()
    try:
        _dt.datetime(int(y), int(mo), int(d), int(h), int(mi), int(s or 0))
    except ValueError as e:
        return f"not a real date/time: {e}", None
    return None, (None if off else "no Z or offset: ambiguous across systems")


def _strings(value, path=()):
    if isinstance(value, str):
        yield path, None, value
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from _strings(v, path + (i,))
    elif isinstance(value, dict):
        for k, v in value.items():
            if isinstance(v, str):
                yield path + (k,), k, v
            else:
                yield from _strings(v, path + (k,))


def check_record(label, rec, vals, minimal, profile, proposals, strict_creds):
    out = []
    if not isinstance(rec, dict):
        return [Finding("FAIL", label, "(record)", "1.1", "a memory is a JSON object")]
    for schema, v in vals:
        for e in v.iter_errors(rec):
            path = list(e.absolute_path)
            field = str(path[0]) if path else "(record)"
            out.append(Finding("FAIL", label, _ptr(path), _section(schema, minimal, field), e.message[:200]))
    # timestamps: calendar validity (FAIL) and missing offset (WARN)
    stamps = [((f,), rec.get(f)) for f in TIMESTAMP_FIELDS if f in rec]
    for i, c in enumerate(rec.get("provenance") or []):
        if isinstance(c, dict) and "at" in c:
            stamps.append((("provenance", i, "at"), c["at"]))
    for p, val in stamps:
        bad, warn = _check_timestamp(val)
        if bad:
            out.append(Finding("FAIL", label, _ptr(p), "1.3", bad))
        elif warn:
            out.append(Finding("WARN", label, _ptr(p), "1.3", warn))
    # identifier hygiene (#30)
    ident = rec.get("identifier")
    if isinstance(ident, str) and ident and unicodedata.normalize("NFC", ident) != ident:
        out.append(Finding("WARN", label, "identifier", "1.3 (#30)", "identifier is not in NFC"))
    # credentials (3.5.6, #34)
    for p, key, s in _strings(rec):
        if (key and CRED_KEY.match(key) and s.strip()) or CRED_ASSIGN.search(s) or CRED_KNOWN.search(s) or CRED_URL.search(s):
            out.append(Finding("FAIL" if strict_creds else "WARN", label, _ptr(p), "3.5.6 (#34)",
                               "content looks like a credential (heuristic)"))
    # I-3b audit rule
    if "I-3b" in proposals and profile == "audit":
        humans = [c for c in rec.get("provenance") or [] if isinstance(c, dict) and c.get("kind") == "human"]
        if len(humans) > 1 and not any(c.get("accountable") is True for c in humans):
            out.append(Finding("FAIL", label, "provenance", "3.1.3 Proposed (I-3b)",
                               "more than one human entry and none marked accountable: true"))
    return out


def check_export(records):
    out, seen, folded = [], {}, {}
    for label, rec in records:
        if not isinstance(rec, dict) or not isinstance(rec.get("identifier"), str):
            continue
        ident = rec["identifier"]
        key = (ident, json.dumps(rec.get("version"), sort_keys=True)) if rec.get("tombstone") else ident
        if key in seen:
            out.append(Finding("FAIL", label, "(export)", "1.3",
                               f"identifier {ident!r} already used by {seen[key]} (MUST be unique in one export)"))
        seen.setdefault(key, label)
        f = unicodedata.normalize("NFC", ident).casefold()
        if f in folded and folded[f][1] != ident:
            out.append(Finding("WARN", label, "(export)", "1.3 (#30)",
                               f"{ident!r} and {folded[f][1]!r} differ only by case or normalization; "
                               "exact comparison keeps them as two memories, other systems may merge them"))
        folded.setdefault(f, (label, ident))
    return out


def run_check(path: Path, profile="minimal", proposals=(), strict_creds=False):
    proposals = list(proposals)
    vals, minimal = validators(profile, proposals)
    findings, recs, count = [], [], 0
    for label, rec, err, is_json in load_records(path):
        count += 1
        if err:
            findings.append(Finding("FAIL", label, "(record)", "-", err))
            continue
        if not is_json:
            findings.append(Finding("WARN", label, "(record)", "(#33)",
                                    "markdown read through the kit's front-matter mapping; interchange is proposed to be JSON"))
        findings += check_record(label, rec, vals, minimal, profile, proposals, strict_creds)
        recs.append((label, rec))
    findings += check_export(recs)
    return count, findings


# ---------------------------------------------------------------- roundtrip

def run_roundtrip(src: Path, dst: Path):
    """What went in must come out: unknown fields, dangling references, absent provenance, identifier."""
    def by_id(p):
        return {r.get("identifier"): (l, r) for l, r, e, _ in load_records(p) if isinstance(r, dict)}
    a, b = by_id(src), by_id(dst)
    out = []
    for ident, (label, rin) in a.items():
        if ident not in b:
            out.append(Finding("FAIL", label, "identifier", "3.5.2 / Proposed I-8",
                               f"memory {ident!r} not found in output by identifier"))
            continue
        rout = b[ident][1]
        for k, v in rin.items():
            if k in ("links", "evidence", "provenance"):
                continue
            if k not in rout:
                out.append(Finding("FAIL", label, k, "1.3", "field lost on round trip (unknown fields MUST be preserved)"))
            elif rout[k] != v:
                out.append(Finding("FAIL", label, k, "1.3", "value changed on round trip"))
        for k in ("links", "evidence"):
            for i, e in enumerate(rin.get(k) or []):
                if isinstance(e, dict) and e.get("dangling") and e not in (rout.get(k) or []):
                    out.append(Finding("FAIL", label, f"{k}/{i}", "3.5.5", "dangling reference dropped (MUST keep and mark)"))
        pin = rin.get("provenance")
        if pin is None:
            humans = [c for c in rout.get("provenance") or [] if isinstance(c, dict) and c.get("kind") == "human"
                      and c.get("contribution", "authored") in ("authored", "instructed")]
            if humans:
                out.append(Finding("FAIL", label, "provenance", "3.1.5",
                                   "unknown author was given a human author (MUST NOT read it as the user's words)"))
        else:
            for i, c in enumerate(pin):
                if c not in (rout.get("provenance") or []):
                    out.append(Finding("FAIL", label, f"provenance/{i}", "1.3 / 3.1.1",
                                       "contributor entry lost or changed (including unknown keys)"))
    return len(a), out


# ---------------------------------------------------------------- golden

def run_golden(md: Path, js: Path):
    a, b = parse_markdown(md), _load(js)
    if a == b:
        return []
    keys = sorted(set(a) | set(b))
    return [Finding("FAIL", md.name, k, "(#33)", f"markdown {a.get(k)!r} != json {b.get(k)!r}")
            for k in keys if a.get(k) != b.get(k)]


# ---------------------------------------------------------------- selftest

def selftest():
    exp = _load(FIXTURES / "expected.json")
    bad = 0
    for f in exp["fixtures"]:
        _, fs = run_check(FIXTURES / f["file"], f.get("profile", "minimal"), f.get("proposals", []))
        fails = [x for x in fs if x.level == "FAIL"]
        warns = [x for x in fs if x.level == "WARN"]
        want = f["expect"]
        got = "fail" if fails else ("warn" if warns else "pass")
        ok = got == want
        if ok and "pointer" in f:
            ok = any(x.pointer == f["pointer"] for x in (fails if want == "fail" else warns))
        bad += not ok
        print(f"{'ok ' if ok else 'BAD'} {want:4} {f['file']}" + ("" if ok else f"  (got {got}: {[str(x) for x in fs]})"))
    for r in exp["roundtrip"]:
        _, fs = run_roundtrip(FIXTURES / r["in"], FIXTURES / r["out"])
        got = "fail" if fs else "pass"
        ok = got == r["expect"] and ("findings" not in r or len(fs) == r["findings"])
        bad += not ok
        print(f"{'ok ' if ok else 'BAD'} {r['expect']:4} roundtrip {r['out']}" + ("" if ok else f"  (got {[str(x) for x in fs]})"))
    if _yaml() is None:
        print("skip golden pairs: PyYAML not installed")
    else:
        for g in exp["golden"]:
            fs = run_golden(FIXTURES / g["md"], FIXTURES / g["json"])
            bad += bool(fs)
            print(f"{'ok ' if not fs else 'BAD'} pass golden {g['md']}" + ("" if not fs else f"  {[str(x) for x in fs]}"))
    total = len(exp["fixtures"]) + len(exp["roundtrip"]) + len(exp["golden"])
    print(f"\n{total - bad}/{total} fixtures behave as expected")
    return 1 if bad else 0


def _report(count, findings, as_json):
    if as_json:
        print(json.dumps({"records": count, "findings": [f.as_dict() for f in findings]}, indent=2))
    else:
        for f in findings:
            print(f)
        n = sum(f.level == "FAIL" for f in findings)
        w = sum(f.level == "WARN" for f in findings)
        print(f"\n{count} record(s), {n} FAIL, {w} WARN. Draft v0.6 is not adopted; passing is not a conformance claim.")
    return 1 if any(f.level == "FAIL" for f in findings) else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("path", type=Path)
    c.add_argument("--profile", choices=["minimal", "audit"], default="minimal")
    c.add_argument("--proposals", default="", help="comma-separated proposal ids, e.g. I-4,U-2")
    c.add_argument("--strict-credentials", action="store_true")
    c.add_argument("--json", action="store_true")
    r = sub.add_parser("roundtrip")
    r.add_argument("src", type=Path)
    r.add_argument("dst", type=Path)
    r.add_argument("--json", action="store_true")
    g = sub.add_parser("golden")
    g.add_argument("md", type=Path)
    g.add_argument("json_file", type=Path)
    sub.add_parser("selftest")
    a = ap.parse_args(argv)
    if a.cmd == "check":
        props = [p.strip() for p in a.proposals.split(",") if p.strip()]
        return _report(*run_check(a.path, a.profile, props, a.strict_credentials), a.json)
    if a.cmd == "roundtrip":
        return _report(*run_roundtrip(a.src, a.dst), a.json)
    if a.cmd == "golden":
        return _report(1, run_golden(a.md, a.json_file), False)
    return selftest()


if __name__ == "__main__":
    sys.exit(main())
