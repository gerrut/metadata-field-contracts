#!/usr/bin/env python3
"""Validate the field templates and build the ODCS contracts, the review site and the form editor.

    python tools/build.py            validate, then write contracts/ and build/docs/
    python tools/build.py --check    validate only (also checks the built contracts)

Sources (edit these):
    standards/<id>.yaml   one per metadata standard   (schema/standard.schema.json)
    fields/<id>.yaml      one per general field       (schema/field.schema.json)
    mkdocs.yml            repo_url, site_url and extra.cms_auth_url are read from here

Output (generated, not committed):
    contracts/<contractId>.odcs.yaml   one ODCS v3.1.0 data contract per standard
    build/docs/                        Markdown for MkDocs: overview, one page per field and standard,
                                       the contracts for download, and admin/ (the Decap CMS form editor,
                                       whose form is generated from the JSON schemas)
"""
from __future__ import annotations

import argparse
import html
import json
import re
import shutil
import sys
from pathlib import Path
from urllib.parse import quote, urlencode

import yaml
from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parent.parent
FIELDS, STANDARDS, SCHEMA = ROOT / "fields", ROOT / "standards", ROOT / "schema"
CONTRACTS, DOCS = ROOT / "contracts", ROOT / "build" / "docs"
OBLIGATION_LABEL = {"mandatory": "Mandatory", "mandatory-if-applicable": "Mandatory if applicable",
                    "recommended": "Recommended", "optional": "Optional"}


# ------------------------------------------------------------------ loading and validation
class Dumper(yaml.SafeDumper):
    """Readable YAML: block style, multi-line strings as | blocks, no aliases."""

    def ignore_aliases(self, data):
        return True


Dumper.add_representer(str, lambda d, s: d.represent_scalar(
    "tag:yaml.org,2002:str", s, style="|" if "\n" in s else None))


def dump(data) -> str:
    return yaml.dump(data, Dumper=Dumper, sort_keys=False, allow_unicode=True, width=100)


class Loader(yaml.SafeLoader):
    """YAML 1.2 core rules, as the form editor writes them: 2026-05-14 stays text (not a date) and
    only true/false are booleans (yes, no, on, off stay text)."""


Loader.yaml_implicit_resolvers = {
    first: [(tag, rx) for tag, rx in resolvers
            if tag not in ("tag:yaml.org,2002:timestamp", "tag:yaml.org,2002:bool")]
    for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()}
Loader.add_implicit_resolver("tag:yaml.org,2002:bool", re.compile(r"^(?:true|True|TRUE|false|False|FALSE)$"),
                             list("tTfF"))


def clean(v):
    """Drop empty values: the form editor writes empty strings, lists and objects for unused inputs."""
    if isinstance(v, dict):
        out = {k: clean(x) for k, x in v.items()}
        return {k: x for k, x in out.items() if x not in (None, "", [], {})}
    if isinstance(v, list):
        return [x for x in (clean(x) for x in v) if x not in (None, "", [], {})]
    return v.strip() if isinstance(v, str) else v


def load_dir(folder: Path, schema_file: str, errors: list[str]) -> dict[str, dict]:
    validator = Draft202012Validator(json.loads((SCHEMA / schema_file).read_text()))
    items = {}
    for path in sorted(folder.glob("*.yaml")):
        rel = path.relative_to(ROOT)
        try:
            data = clean(yaml.load(path.read_text(), Loader=Loader) or {})
        except yaml.YAMLError as e:
            errors.append(f"{rel}: not valid YAML: {e}")
            continue
        for err in sorted(validator.iter_errors(data), key=lambda e: list(e.path)):
            where = "/".join(str(p) for p in err.path) or "(top)"
            errors.append(f"{rel}: {where}: {err.message}")
        if data.get("id") != path.stem:
            errors.append(f"{rel}: id must equal the file name ({path.stem!r})")
        items[path.stem] = data
    return items


def load(errors: list[str]):
    standards = load_dir(STANDARDS, "standard.schema.json", errors)
    fields = load_dir(FIELDS, "field.schema.json", errors)
    contract_ids = [s.get("contractId") for s in standards.values()]
    for cid in {c for c in contract_ids if contract_ids.count(c) > 1}:
        errors.append(f"standards: contractId {cid!r} is used more than once")
    for fid, f in fields.items():
        for sid in f.get("standards", {}):
            if sid not in standards:
                errors.append(f"fields/{fid}.yaml: standards/{sid}: unknown standard "
                              f"(known: {', '.join(standards)})")
    return standards, fields


# ------------------------------------------------------------------ contracts
def location(field: dict, sid: str) -> dict | None:
    """The field as it is in one standard: general values with that standard's overrides."""
    loc = field.get("standards", {}).get(sid)
    if not loc or field["status"] == "deprecated":
        return None
    return {
        **loc,
        "obligation": loc.get("obligation", field["obligation"]),
        "cardinality": loc.get("cardinality", field.get("cardinality", "0..1")),
        "examples": loc.get("examples") or field.get("examples") or [],
    }


def cp(prop: str, value, description: str | None = None) -> dict:
    return {"property": prop, "value": value, **({"description": description} if description else {})}


def odcs_property(field: dict, loc: dict, std: dict) -> dict:
    value_type = {"logicalType": field["logicalType"]}
    if field.get("logicalTypeOptions"):
        value_type["logicalTypeOptions"] = field["logicalTypeOptions"]
    repeats = loc["cardinality"].endswith("n")

    prop = {"name": field["id"], "businessName": field["name"], "description": field["description"]}
    prop.update({"logicalType": "array", "items": value_type} if repeats else value_type)
    prop["physicalName"] = loc["physicalName"]
    prop["physicalType"] = loc["physicalType"]
    prop["required"] = loc["obligation"] == "mandatory"
    if field.get("unique"):
        prop["unique"] = True
    if loc.get("transform"):
        prop["transformDescription"] = loc["transform"]
    if loc["examples"]:
        prop["examples"] = [e["value"] for e in loc["examples"]]
    if field.get("tags"):
        prop["tags"] = field["tags"]
    defs = []
    if field.get("definition"):
        defs.append({"type": "businessDefinition", "url": field["definition"],
                     "description": "General definition of the concept."})
    if loc.get("definition"):
        defs.append({"type": "implementation", "url": loc["definition"],
                     "description": f"The element in the specification of {std['name']}."})
    if defs:
        prop["authoritativeDefinitions"] = defs
    custom = [cp("obligation", loc["obligation"]), cp("cardinality", loc["cardinality"]),
              cp("reviewStatus", field["status"], "Review status of the field template.")]
    if loc.get("notes"):
        custom.append(cp("notes", loc["notes"]))
    prop["customProperties"] = custom
    return prop


def build_contract(std: dict, fields: dict) -> dict:
    props = [odcs_property(f, loc, std) for f in fields.values() if (loc := location(f, std["id"]))]
    description = {
        "purpose": f"Describes {std['name']} records: where each general field is found and what it must contain."
                   + (f" {std['description']}" if std.get("description") else ""),
        "limitations": "Generated from the field templates in fields/; lists only the fields described there.",
    }
    if std.get("specification"):
        description["authoritativeDefinitions"] = [
            {"type": "implementation", "url": std["specification"], "description": "Specification of the standard."}]
    contract = {
        "apiVersion": "v3.1.0",
        "kind": "DataContract",
        "id": std["contractId"],
        "name": std["name"],
        "version": std["version"],
        "status": std["status"],
    }
    if std.get("domain"):
        contract["domain"] = std["domain"]
    if std.get("tags"):
        contract["tags"] = std["tags"]
    contract["description"] = description
    custom = [cp("recordContext", std["recordContext"],
                 "XPath from oai:record to the element the physicalNames are relative to.")]
    if std.get("metadataPrefix"):
        custom.insert(0, cp("metadataPrefix", std["metadataPrefix"]))
    if std.get("namespaces"):
        custom.append(cp("namespaces", {n["prefix"]: n["uri"] for n in std["namespaces"]}, "XML namespace prefixes used in the XPaths."))
    contract["customProperties"] = custom
    contract["schema"] = [{
        "name": std["recordName"],
        "physicalName": std["recordContext"],
        "physicalType": "xml-element",
        "logicalType": "object",
        "description": f"One {std['recordName']} record.",
        "properties": props,
    }]
    return contract


def contract_text(std: dict, fields: dict) -> str:
    return ("# Generated by tools/build.py from fields/ and standards/. Do not edit: change those files.\n"
            + dump(build_contract(std, fields)))


def check_contracts(standards: dict, fields: dict, errors: list[str]):
    validator = Draft202012Validator(json.loads((SCHEMA / "odcs-json-schema-v3.1.0.json").read_text()))
    for std in standards.values():
        for err in validator.iter_errors(build_contract(std, fields)):
            where = "/".join(str(p) for p in err.path) or "(top)"
            errors.append(f"contract {std['contractId']}: {where}: {err.message}")


# ------------------------------------------------------------------ review site
def site_settings() -> dict:
    class Loader(yaml.SafeLoader):  # mkdocs.yml has !!python/name tags; they are not needed here
        pass
    Loader.add_multi_constructor("", lambda loader, tag, node: None)
    cfg = yaml.load((ROOT / "mkdocs.yml").read_text(), Loader=Loader)
    repo = cfg.get("repo_url", "").rstrip("/")
    return {"repo_url": repo, "repo": repo.removeprefix("https://github.com/"),
            "site_url": cfg.get("site_url", "").rstrip("/") + "/",
            "auth_url": (cfg.get("extra") or {}).get("cms_auth_url", "")}


def esc(s) -> str:
    return html.escape(str(s), quote=True)


def links(fid: str, s: dict) -> dict:
    title = f"[{fid}] "
    return {
        "form": f"{s['site_url']}admin/#/collections/fields/entries/{fid}",
        "github": f"{s['repo_url']}/edit/main/fields/{fid}.yaml",
        "yaml": f"{s['repo_url']}/blob/main/fields/{fid}.yaml",
        "review": f"{s['repo_url']}/issues/new?" + urlencode(
            {"template": "field-review.yml", "title": title + "review", "field": fid}),
        "issues": f"{s['repo_url']}/issues?q=" + quote(f'is:issue "{title.strip()}" in:title'),
        "prs": f"{s['repo_url']}/pulls?q=" + quote(f"is:pr is:open {fid}"),
    }


def status_badge(status: str) -> str:
    return f'<span class="status status-{esc(status)}">{esc(status)}</span>'


def code(s) -> str:
    return f"<code>{esc(s)}</code>"


def field_page(f: dict, standards: dict, s: dict) -> str:
    L = links(f["id"], s)
    out = [f"# {f['name']}\n",
           f"{status_badge(f['status'])} &nbsp; `{f['id']}`\n",
           f"{f['description']}\n",
           f"[:material-form-select: Edit in form]({L['form']}){{ .md-button .md-button--primary }} "
           f"[:material-comment-check-outline: Review or comment]({L['review']}){{ .md-button }} "
           f"[:material-github: Edit YAML]({L['github']}){{ .md-button }}\n",
           f"Discussion: [issues about this field]({L['issues']}) · [open pull requests]({L['prs']}) · "
           f"[source file]({L['yaml']})\n",
           "## General definition\n",
           '<table class="spec"><tbody>']
    opts = f.get("logicalTypeOptions") or {}
    rows = [("Logical type", code(f["logicalType"])),
            ("Type options", "<br>".join(f"{esc(k)}: {code(v)}" for k, v in opts.items()) or "–"),
            ("Obligation", esc(OBLIGATION_LABEL[f["obligation"]])),
            ("Cardinality", code(f.get("cardinality", "0..1"))),
            ("Unique", "yes" if f.get("unique") else "no"),
            ("Tags", esc(", ".join(f.get("tags", []))) or "–"),
            ("Definition", f'<a href="{esc(f["definition"])}">{esc(f["definition"])}</a>' if f.get("definition") else "–")]
    out += [f"<tr><th>{k}</th><td>{v}</td></tr>" for k, v in rows]
    out.append("</tbody></table>\n")

    out.append("## Per standard\n")
    sids = list(standards)
    out.append('<div class="compare" markdown="0"><table><thead><tr><th></th>'
               + "".join(f'<th><a href="../../standards/{sid}/">{esc(standards[sid]["name"])}</a></th>' for sid in sids)
               + "</tr></thead><tbody>")
    locs = {sid: f.get("standards", {}).get(sid) for sid in sids}

    def cell(sid, key, fmt=esc):
        loc = locs[sid]
        if not loc:
            return '<td class="absent">not in this standard</td>'
        if key in ("obligation", "cardinality"):
            own = loc.get(key)
            val = own or f.get(key, "0..1")
            text = OBLIGATION_LABEL[val] if key == "obligation" else code(val)
            return f'<td class="{"override" if own and own != f.get(key) else "inherited"}">{text}</td>'
        v = loc.get(key)
        return f"<td>{fmt(v) if v else '–'}</td>"

    for label, key, fmt in [("Location", "physicalName", code), ("Location type", "physicalType", code),
                            ("Obligation", "obligation", esc), ("Cardinality", "cardinality", esc),
                            ("Transform", "transform", esc), ("Notes", "notes", esc),
                            ("Specification", "definition", lambda u: f'<a href="{esc(u)}">link</a>')]:
        out.append(f"<tr><th>{label}</th>" + "".join(cell(sid, key, fmt) for sid in sids) + "</tr>")
    out.append("</tbody></table></div>\n")
    out.append('<p class="legend">Highlighted: differs from the general definition.</p>\n')

    out.append("## Examples\n")
    if f.get("examples"):
        out.append("**General values**\n")
        out.append("| Value | Description |\n|---|---|")
        out += [f"| `{e['value']}` | {e.get('description', '')} |" for e in f["examples"]]
        out.append("")
    for sid in sids:
        ex = (locs[sid] or {}).get("examples")
        if not ex:
            continue
        out.append(f'=== "{standards[sid]["name"]}"\n')
        for e in ex:
            if e.get("description"):
                out.append(f"    {e['description']}\n")
            out.append("    ```xml\n" + "\n".join("    " + line for line in e["value"].splitlines()) + "\n    ```\n")
    return "\n".join(out) + "\n"


def standard_page(std: dict, fields: dict, s: dict) -> str:
    cid = std["contractId"]
    out = [f"# {std['name']}\n", f"{std.get('description', '')}\n",
           f"[:material-download: Download contract `{cid}.odcs.yaml`](../contracts/{cid}.odcs.yaml){{ .md-button .md-button--primary }}"
           + (f" [:material-book-open-variant: Specification]({std['specification']}){{ .md-button }}" if std.get("specification") else "")
           + "\n",
           f"Record context: `{std['recordContext']}` · contract version {std['version']} ({std['status']})\n",
           "## Fields\n", "| Field | Location | Obligation | Cardinality | Status |", "|---|---|---|---|---|"]
    for f in fields.values():
        loc = location(f, std["id"])
        if loc:
            out.append(f"| [{f['name']}](../fields/{f['id']}.md) | `{loc['physicalName'].replace('|', '&#124;')}` | "
                       f"{OBLIGATION_LABEL[loc['obligation']]} | {loc['cardinality']} | {status_badge(f['status'])} |")
    out += ["", "## Contract\n", "```yaml", contract_text(std, fields).rstrip(), "```", ""]
    return "\n".join(out)


def index_page(standards: dict, fields: dict, s: dict) -> str:
    out = ["# Metadata field contracts\n",
           "One general definition per field, and where that field sits in each metadata standard. "
           "The ODCS v3.1.0 data contracts per standard are generated from these definitions.\n",
           "**To review a field**, open it and use *Review or comment*, or *Edit in form* to propose a change: "
           "every change becomes a pull request that is reviewed on GitHub. "
           f"[How to contribute]({s['repo_url']}#how-to-contribute)\n",
           f"[:material-plus: Propose a new field]({s['repo_url']}/issues/new?template=new-field.yml){{ .md-button }} "
           f"[:material-form-select: Open the form editor]({s['site_url']}admin/){{ .md-button }}\n",
           "## Fields\n",
           '<div class="compare" markdown="0"><table><thead><tr><th>Field</th><th>Status</th><th>Type</th>'
           + "".join(f'<th><a href="standards/{sid}/">{esc(st["name"])}</a></th>' for sid, st in standards.items())
           + "</tr></thead><tbody>"]
    for f in fields.values():
        row = (f'<tr><td><a href="fields/{f["id"]}/">{esc(f["name"])}</a><br><code>{esc(f["id"])}</code></td>'
               f"<td>{status_badge(f['status'])}</td><td>{code(f['logicalType'])}</td>")
        for sid in standards:
            loc = location(f, sid)
            row += (f"<td>{code(loc['physicalName'])}<br><small>{esc(OBLIGATION_LABEL[loc['obligation']])}, "
                    f"{esc(loc['cardinality'])}</small></td>") if loc else '<td class="absent">–</td>'
        out.append(row + "</tr>")
    out.append("</tbody></table></div>\n")
    out.append("## Contracts\n")
    out += [f"- [{st['name']}](standards/{sid}.md): [`{st['contractId']}.odcs.yaml`](contracts/{st['contractId']}.odcs.yaml)"
            for sid, st in standards.items()]
    return "\n".join(out) + "\n"


# ------------------------------------------------------------------ form editor (Decap CMS)
def widget(name: str, spec: dict, defs: dict, required: bool) -> dict:
    """Decap CMS widget for one JSON-schema property, with the schema description as hint."""
    if "$ref" in spec:
        spec = {**defs[spec["$ref"].split("/")[-1]], **{k: v for k, v in spec.items() if k != "$ref"}}
    w = {"label": name, "name": name, "required": required}
    if spec.get("description"):
        w["hint"] = spec["description"]
    t = spec.get("type")
    if "enum" in spec:
        w.update(widget="select", options=spec["enum"])
    elif t == "boolean":
        w.update(widget="boolean", default=False)
    elif t == "integer":
        w.update(widget="number", value_type="int")
    elif t == "array" and spec["items"].get("type") == "string":
        w.update(widget="list")
    elif t == "array":
        item = spec["items"]
        w.update(widget="list", summary="{{fields." + next(iter(spec["items"]["properties"])) + "}}", fields=[
            widget(k, v, defs, k in item.get("required", [])) for k, v in item["properties"].items()])
    elif t == "object":
        w.update(widget="object", collapsed=True, fields=[
            widget(k, v, defs, k in spec.get("required", [])) for k, v in spec["properties"].items()])
    elif name in ("description", "notes", "transform", "value"):
        w.update(widget="text")
    else:
        w.update(widget="string")
    return w


def schema_widgets(schema: dict, skip=()) -> list[dict]:
    defs = schema.get("$defs", {})
    return [widget(k, v, defs, k in schema.get("required", []))
            for k, v in schema["properties"].items() if k not in skip]


def cms_config(standards: dict, s: dict) -> dict:
    field_schema = json.loads((SCHEMA / "field.schema.json").read_text())
    std_schema = json.loads((SCHEMA / "standard.schema.json").read_text())
    defs = field_schema["$defs"]
    location_fields = [widget(k, v, defs, k in defs["location"]["required"])
                       for k, v in defs["location"]["properties"].items()]
    per_standard = {
        "label": "standards", "name": "standards", "widget": "object", "required": False,
        "hint": field_schema["properties"]["standards"]["description"],
        "fields": [{"label": st["name"], "name": sid, "widget": "object", "required": False, "collapsed": True,
                    "hint": f"Leave empty if {st['name']} has no such field.", "fields": location_fields}
                   for sid, st in standards.items()],
    }
    backend = {"name": "github", "repo": s["repo"], "branch": "main", "open_authoring": True,
               "commit_messages": {"create": "Add {{collection}} {{slug}}", "update": "Update {{collection}} {{slug}}",
                                   "delete": "Delete {{collection}} {{slug}}"}}
    if s["auth_url"]:
        backend["base_url"] = s["auth_url"]
    return {
        "backend": backend,
        "publish_mode": "editorial_workflow",
        "local_backend": True,
        "site_url": s["site_url"],
        "display_url": s["site_url"],
        "media_folder": "assets/uploads",
        "collections": [
            {"name": "fields", "label": "Fields", "label_singular": "Field", "folder": "fields",
             "extension": "yaml", "format": "yml", "create": True, "identifier_field": "id", "slug": "{{id}}",
             "summary": "{{name}} ({{status}})", "sortable_fields": ["id", "name", "status"],
             "preview_path": "fields/{{id}}/",
             "fields": schema_widgets(field_schema, skip=("standards",)) + [per_standard]},
            {"name": "standards", "label": "Standards", "label_singular": "Standard", "folder": "standards",
             "extension": "yaml", "format": "yml", "create": True, "identifier_field": "id", "slug": "{{id}}",
             "summary": "{{name}}", "fields": schema_widgets(std_schema)},
        ],
    }


CMS_INDEX = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="robots" content="noindex">
  <title>Field editor</title>
</head>
<body>
  <script src="https://unpkg.com/decap-cms@^3.6.0/dist/decap-cms.js"></script>
</body>
</html>
"""


# ------------------------------------------------------------------ main
def write_outputs(standards: dict, fields: dict):
    s = site_settings()
    shutil.rmtree(CONTRACTS, ignore_errors=True)
    shutil.rmtree(DOCS, ignore_errors=True)
    for d in (CONTRACTS, DOCS / "fields", DOCS / "standards", DOCS / "contracts", DOCS / "admin", DOCS / "assets"):
        d.mkdir(parents=True, exist_ok=True)
    for std in standards.values():
        text = contract_text(std, fields)
        (CONTRACTS / f"{std['contractId']}.odcs.yaml").write_text(text)
        (DOCS / "contracts" / f"{std['contractId']}.odcs.yaml").write_text(text)
        (DOCS / "standards" / f"{std['id']}.md").write_text(standard_page(std, fields, s))
    for f in fields.values():
        (DOCS / "fields" / f"{f['id']}.md").write_text(field_page(f, standards, s))
    (DOCS / "index.md").write_text(index_page(standards, fields, s))
    (DOCS / "admin" / "index.html").write_text(CMS_INDEX)
    (DOCS / "admin" / "config.yml").write_text(
        "# Generated by tools/build.py from schema/ and standards/. Do not edit.\n" + dump(cms_config(standards, s)))
    shutil.copy(ROOT / "assets" / "extra.css", DOCS / "assets" / "extra.css")
    print(f"Wrote {len(standards)} contracts to {CONTRACTS.relative_to(ROOT)}/ "
          f"and {len(fields)} field pages to {DOCS.relative_to(ROOT)}/")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true", help="validate only; write nothing")
    args = ap.parse_args()
    errors: list[str] = []
    standards, fields = load(errors)
    if not errors:
        check_contracts(standards, fields, errors)
    if errors:
        print(f"{len(errors)} problem(s):", *errors, sep="\n  ", file=sys.stderr)
        return 1
    print(f"OK: {len(fields)} fields, {len(standards)} standards, contracts valid against ODCS v3.1.0")
    if not args.check:
        write_outputs(standards, fields)
    return 0


if __name__ == "__main__":
    sys.exit(main())
