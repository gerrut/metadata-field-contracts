# Metadata field contracts

General definitions of metadata fields, and where each field sits in several metadata standards.
For every standard an [ODCS v3.1.0](https://bitol-io.github.io/open-data-contract-standard/) data
contract is generated from these definitions.

Current standards: NL-DIDL / MODS (`nl_didl`), OpenAIRE Literature Repositories 4 (`oai_openaire`)
and OpenAIRE CRIS Managers 1.2 / CERIF-XML (`oai_cerif_openaire`).

- **Review site:** https://gerrut.github.io/metadata-field-contracts/: one page per field, with the general
  definition, a side-by-side table of all standards and the examples
- **Form editor:** https://gerrut.github.io/metadata-field-contracts/admin/
- **Contracts:** on the site (each standard page has a download), and as the `odcs-contracts` artifact of every build

## How it is organised

```
fields/<id>.yaml          one general field: shared definition + location per standard   ← edit
standards/<id>.yaml       one metadata standard: contract header, namespaces, record context ← edit
vocabularies/<id>.yaml    a list of general values with the source values per standard,
                          e.g. publication_types                                            ← edit
schema/                   JSON schemas of the two file types (the lists to choose from live here)
                          + the official ODCS v3.1.0 schema the contracts are checked against
tools/build.py            validation, contract builder, site and form-editor generator
mkdocs.yml                site settings; repo_url and site_url are used for all links
```

A field file gives the general values once; each standard only adds its location and what differs:

```yaml
id: date_issued
name: Date issued
status: proposed                       # draft | proposed | approved | deprecated
description: Date on which the publication was formally issued ...
logicalType: string                    # string | date | timestamp | time | number | integer | boolean | object | array
logicalTypeOptions: {pattern: '^\d{4}(-\d{2}(-\d{2})?)?$'}
obligation: mandatory                  # mandatory | mandatory-if-applicable | recommended | optional
obligationByType:                      # optional: exceptions for some publication types
  - types: [article, conferenceObject] #   ids from vocabularies/publication_types.yaml
    obligation: recommended
    note: Why, or a link to the rule.
cardinality: '1'                       # 0..1 | 1 | 0..n | 1..n
examples:
  - {value: '2026-05', description: Year and month only.}
standards:
  oai_cerif_openaire:
    physicalName: cerif:PublicationDate
    physicalType: xpath                # xpath | xml-element | xml-attribute | json-path
    obligation: optional               # overrides the general value for this standard only
    obligationByType: [...]            # replaces the general list of exceptions for this standard only
    cardinality: '0..1'
    definition: https://...            # the element in the specification
    transform: ...                     # how the source value becomes the general value
    notes: ...
    examples:
      - value: '<cerif:PublicationDate>2026-05</cerif:PublicationDate>'
```

How a field becomes an ODCS property in the contract of each standard:

| Field template | ODCS property |
|---|---|
| `id`, `name`, `description` | `name`, `businessName`, `description` |
| `logicalType`, `logicalTypeOptions` | the same; with cardinality `0..n`/`1..n` it becomes `logicalType: array` with these as `items` |
| `obligation` | `required: true` only when mandatory for every publication type in the standard; the obligation itself in `customProperties` |
| `obligationByType` | one `quality` rule per obligation (not for optional): `type: custom`, `engine: xpath`, an XPath that is true when the record is fine, with `severity` error (mandatory) or warning (mandatory if applicable, recommended); the exceptions per type in `customProperties.obligationByType` |
| `vocabulary` | a `quality` rule `metric: invalidValues` with the allowed source values of the standard |
| `physicalName`, `physicalType` | the same |
| `transform` | `transformDescription` |
| `examples` (of the standard, else the general ones) | `examples` |
| `definition` (general / per standard) | `authoritativeDefinitions` (`businessDefinition` / `implementation`) |
| `cardinality`, `status`, `notes` | `customProperties` (`cardinality`, `reviewStatus`, `notes`) |

Fields with status `deprecated` are left out of the contracts.

### Obligation per publication type

A field can be mandatory for some publication types only. `obligation` is the default for every type;
`obligationByType` lists the exceptions. The types are the ids in `vocabularies/publication_types.yaml`, which
also gives, per standard, the values that stand for each type (`info:eu-repo/semantics/article` in NL-DIDL, COAR
URIs in the OpenAIRE formats). Where the type is found in a record is the location of the field
`publication_type`.

A standard inherits the general obligation and exceptions. Giving `obligation` in a standard replaces the default
for that standard; giving `obligationByType` there replaces the whole list of exceptions. (An empty list
counts as "not given", so to drop an exception in one standard, list its types with the default obligation.)

In the contract of each standard every exception becomes an executable XPath rule, evaluated on the record
context of the standard, for example in NL-DIDL:

```yaml
quality:
- name: doi_recommended_by_type
  description: Recommended when the publication type is article. Most journal articles have a DOI.
  dimension: completeness
  severity: warning
  type: custom
  engine: xpath
  implementation: not((mods:genre)[normalize-space(.) = 'info:eu-repo/semantics/article'])
    or boolean((mods:identifier[@type='doi'])[normalize-space(.)])
```

Types without a value in a standard (such as `dataset` in NL-DIDL) are left out of that standard's rules. Each
field page shows the result as a table of publication types against standards.

## How to contribute

**Comment or review**: open a field on the review site and choose **Review or comment**. The GitHub
form has the field already filled in and lets you pick approve, change requested or question, and the
part concerned. Each field page links to the discussion about that field.

**Change a field with the form editor**: choose **Edit in form** on a field page (or open `/admin/`
and sign in with GitHub). The form has drop-down lists for the types, obligation and cardinality, and a
hint under every input. *Save* creates a branch; *Set status → Ready* opens a pull request. People
without write access to this repository get a fork and a pull request from it automatically.

**Change the YAML directly**: choose **Edit YAML** on a field page, or press `.` in the repository to open
github.dev. With the recommended YAML extension, VS Code and github.dev complete and check the field files
against `schema/` (`.vscode/settings.json`).

**Propose a new field**: use the *Propose a new field* issue form, or create one in the form editor.

## How a change is reviewed

1. Every change is a pull request; preferably one field per pull request (the form editor does this).
2. The build check validates the field against the template, builds all contracts and validates them
   against the official ODCS v3.1.0 schema. The contracts can be downloaded from the check's artifacts.
3. Reviewers comment on lines in the pull request, or in the field's review issue.
4. On merge, the field's `status` says how far it is: `draft` → `proposed` (ready for review) →
   `approved`. The site shows the status on every field.
5. On merge into `main` the site and contracts are published again.

To require a reviewer, fill in `.github/CODEOWNERS` and turn on branch protection for `main`
(*Settings → Branches → Require a pull request before merging / Require review from Code Owners*).

## Build locally

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python tools/build.py          # validate, write contracts/ and build/docs/
.venv/bin/python tools/build.py --check  # validate only
.venv/bin/mkdocs serve                   # review site on http://127.0.0.1:8000/metadata-field-contracts/
```

`contracts/`, `build/` and `site/` are generated and not committed.

To try the form editor locally without signing in (needs Node.js): run `npx decap-server` in this folder
next to `mkdocs serve` and open http://127.0.0.1:8000/metadata-field-contracts/admin/. It then writes straight to your working
copy.

## Setting up on GitHub (once)

1. Create the repository `metadata-field-contracts` and push. If it gets another name or owner, change
   `repo_url` and `site_url` in `mkdocs.yml` and the URL in `.github/ISSUE_TEMPLATE/config.yml`.
2. *Settings → Pages → Source: GitHub Actions*. The next push to `main` publishes the site.
3. Create the labels `review` and `new-field` (used by the issue forms).
4. **Form editor sign-in.** The form editor runs entirely in the browser, but GitHub sign-in needs a
   small OAuth helper, because GitHub Pages cannot keep a secret:
   - Deploy [sveltia-cms-auth](https://github.com/sveltia/sveltia-cms-auth) as a free Cloudflare Worker.
     It works with Decap CMS too.
   - Create a GitHub OAuth App (*Settings → Developer settings → OAuth Apps*) with callback URL
     `https://<worker>.workers.dev/callback`, and give the worker its client id and secret
     (`GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET`) and `ALLOWED_DOMAINS=gerrut.github.io`.
   - Put the worker URL in `mkdocs.yml` under `extra.cms_auth_url`.
5. Open authoring (forks for outside contributors) needs a public repository.

## Adding a standard

Add `standards/<id>.yaml` (or use *Standards* in the form editor). The build then adds a column to every
comparison table, a section to the form for each field, and a contract. Add the standard to the
*Which part?* list in `.github/ISSUE_TEMPLATE/field-review.yml` by hand.

## Notes

- The form editor rewrites a file in its own YAML layout and drops comments, so put explanations in
  `description`, `notes` or `transform`, not in YAML comments.
- The drop-down lists are defined once, in `schema/*.json`. The form editor is generated from them,
  so a new value there (for example a `physicalType`) appears in the form after the next build.
- Material for MkDocs is in maintenance until 2027; its successor Zensical reads the same `mkdocs.yml`.
