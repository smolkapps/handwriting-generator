#!/usr/bin/env python3
"""Check the packaged Studio and public site catalogs without dependencies."""
import hashlib
import json
from pathlib import Path
import re
from collections import Counter

STATIC = Path(__file__).resolve().parents[1] / "handwriting_generator/studio/static"
CATALOGS = STATIC / "locales"
EXPECTED = set("en-US es-ES es-MX pt-BR fr-FR de-DE it ja ko zh-Hans zh-Hant ru nl-NL ar he sv da fi pl tr hi th my".split())
RTL = {"ar", "he"}
SLOTS = re.compile(r"\{[a-zA-Z][a-zA-Z0-9_]*\}")
BIDI = re.compile(r"[\u202a-\u202e\u2066-\u2069]")  # supplied by the formatter, never embedded in translations
JS_LITERAL = re.compile(r'\bt\(\s*("(?:[^"\\]|\\.)*")')
SCRIPT_SAMPLE = {"ar": "\u0600-\u06ff", "he": "\u0590-\u05ff", "my": "\u1000-\u109f", "hi": "\u0900-\u097f",
                 "th": "\u0e00-\u0e7f", "ja": "\u3040-\u30ff", "ko": "\uac00-\ud7af",
                 "zh-Hans": "\u4e00-\u9fff", "zh-Hant": "\u4e00-\u9fff", "ru": "\u0400-\u04ff"}


def load(file):
    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError(f"Duplicate key in {file}")
        return result

    return json.loads(file.read_text(encoding="utf-8"), object_pairs_hook=unique)


def compare(expected, actual, prefix, issues):
    if isinstance(expected, dict) and isinstance(actual, dict):
        for key in sorted(expected.keys() - actual.keys()):
            issues.append(f"{prefix} missing {key!r}")
        for key in sorted(actual.keys() - expected.keys()):
            issues.append(f"{prefix} unexpected {key!r}")
        for key in expected.keys() & actual.keys():
            compare(expected[key], actual[key], f"{prefix}/{key}", issues)
    elif isinstance(expected, list) and isinstance(actual, list) and len(expected) == len(actual):
        for i, (original, translation) in enumerate(zip(expected, actual)):
            compare(original, translation, f"{prefix}/{i}", issues)
    elif isinstance(expected, str) and isinstance(actual, str) and actual.strip():
        if Counter(SLOTS.findall(expected)) != Counter(SLOTS.findall(actual)):
            issues.append(f"{prefix} placeholders differ")
        if BIDI.search(actual):
            issues.append(f"{prefix} includes a bidi override or isolate")
        if prefix.endswith("policy_revision") and expected != actual:
            issues.append(f"{prefix} has stale privacy copy")
    else:
        issues.append(f"{prefix} type, length, or text differs from required shape")


def policy_revision(source):
    kept = (STATIC / "js/kept.js").read_text(encoding="utf-8")
    policy = {"site": source["site"]["privacy"], "studio": [json.loads(raw) for raw in JS_LITERAL.findall(kept)]}
    encoded = json.dumps(policy, ensure_ascii=False, sort_keys=True).encode()
    return hashlib.sha256(encoded).hexdigest()


def verify():
    registry = load(CATALOGS / "index.json")
    languages = registry["languages"]
    source = load(CATALOGS / "en-US.json")
    issues = []
    if set(languages) != EXPECTED or registry["default"] != "en-US":
        issues.append("Locale registry differs from required locale set")
    if {path.stem for path in CATALOGS.glob("*.json")} != set(languages) | {"index"}:
        issues.append("Catalog files and registered locales differ")
    for code, data in languages.items():
        if data["dir"] != ("rtl" if code in RTL else "ltr") or not data["name"].strip():
            issues.append(f"{code} has invalid direction or language name")
        path = CATALOGS / f"{code}.json"
        if not path.is_file():
            continue
        catalog = load(path)
        compare(source, catalog, code, issues)
        if code != "en-US":
            for page in ("landing", "support", "privacy"):
                text = catalog.get("site", {}).get(page, {}).get("paragraphs", [])
                if any(a == b for a, b in zip(text, source["site"][page]["paragraphs"])):
                    issues.append(f"{code}/{page} contains English source paragraphs")
                if code in SCRIPT_SAMPLE and not all(re.search(f"[{SCRIPT_SAMPLE[code]}]", p) for p in text):
                    issues.append(f"{code}/{page} is missing expected script")
    revision = policy_revision(source)
    if source["policy_revision"] != revision:
        issues.append("English privacy revision does not match its content")
    for path in (STATIC / "js").rglob("*.js"):
        text = path.read_text(encoding="utf-8")
        for raw in JS_LITERAL.findall(text):
            key = json.loads(raw)
            if key not in source["messages"]:
                issues.append(f"{path.name}: missing English key {key!r}")
    if any(key != value for key, value in source["messages"].items()):
        issues.append("English Studio keys must match their source strings")
    return issues


if __name__ == "__main__":
    failures = verify()
    if failures:
        raise SystemExit("\n".join(failures))
    print(f"Verified {len(EXPECTED)} Studio catalogs and {3 * len(EXPECTED)} localized public pages.")
