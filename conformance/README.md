# Conformance kit (editors' draft v0.6)

A shared set of fixtures, schemas and a small runner for checking memory objects against the
[editors' draft v0.6](../working-group/exchange-and-runtime/2026-11-09-working-spec-v0.6.md).
Any implementation can use it, and anyone can extend it.

**What this is not.** The draft has not been adopted, and every MUST in it is still a proposal.
Passing these checks does not make an implementation conformant, and nobody should claim that
it does. The kit is a starting point for the group, and for the December hackathon in particular.
It will change as the draft changes.

## What it checks

| Layer | Where | Source in the draft |
|---|---|---|
| Minimal profile, per memory | `schema/memory-object.v0.6.minimal.schema.json` | 1.1-1.3 field table, 3.1.1 contributors, 3.1.4 evidence, 3.2 links |
| Audit profile, per memory | `schema/memory-object.v0.6.audit.schema.json` | 3.7: provenance with a human (3.1.3), `checksum`, `version`, evidence on derived memories |
| Proposals, opt in | `schema/proposals/<id>.schema.json` | I-4, I-17, I-19, I-3b, U-2, U-10 |
| Checks a schema cannot express | `run.py` | calendar-valid timestamps, unique `identifier` per export (1.3), identifier comparison (#30), credential-like content (3.5.6, #34) |
| Round trip | `run.py roundtrip` | unknown fields preserved (1.3), dangling references kept (3.5.5), unknown author stays unknown (3.1.5), identifier kept (I-8) |
| Markdown and JSON pairs | `run.py golden` | the golden-file idea from #33 |

The base schemas encode only base text. Each proposal is a separate overlay, so the group can
see what a proposal would change before deciding on it. For example, `--proposals I-4` fails the
draft's own Example, because I-4 withdraws the `{value, comparator}` form of `version`.

## Run it

```bash
pip install jsonschema pyyaml            # pyyaml only for .md files and golden pairs
python conformance/run.py selftest       # every fixture behaves as expected.json says

# your implementation's export: a .json memory, a list, an envelope with "memories", or a folder
python conformance/run.py check ./my-export
python conformance/run.py check ./my-export --profile audit --proposals I-4,U-2 --json

# import the kit's records into your system, export them again, then compare
python conformance/run.py roundtrip conformance/fixtures/roundtrip/in ./my-reexport
```

Each finding is printed on one line with its JSON pointer and the section of the draft it comes
from. Findings are `FAIL` (base-text rule) or `WARN` (heuristic, or a point still open in an issue).
The exit status is 1 when anything fails.

## Fixtures

`fixtures/expected.json` is the index. For every fixture it records the expected outcome, the
pointer of the finding, the section and rule it exercises, and where the idea came from.

- `minimal/valid`, `minimal/invalid`: the field table and contributor rules.
- `audit/valid`, `audit/invalid`: the per-record items of the audit profile.
- `proposals/`: one pass case and one or more fail cases for each overlay.
- `exports/`: rules that apply across one export: duplicate identifiers, case and Unicode
  normalization, credentials, timestamps without an offset, and an export envelope.
- `roundtrip/`: an input set, a faithful re-export and a lossy one.
- `golden/`: the same memory as markdown with front matter and as JSON.

All content is invented.

## Adding a fixture

1. Add the record under the folder that matches what it tests.
2. Add an entry to `fixtures/expected.json` with `expect`, `pointer` for fail and warn cases,
   `cites` naming the section and rule, and `source` if the idea came from an issue, a PR or an
   implementation.
3. Run `python conformance/run.py selftest`.

A fixture that shows two implementations disagreeing is useful even when the draft does not say
yet which one is right. Add it, mark it `warn`, and link the issue.

## Invitation

The kit is meant to belong to everyone working on the draft. If you maintain an implementation
(Cloudflare, Cognee, Letta, IBM, Mozilla, Context Nest, or one that isn't listed here), please
run it and open a PR with the fixtures your system handles differently. Results from more
implementations make the draft better. Co-maintainers are welcome.

## Credits

- **The Cloudflare OMP example** ([irvinebroque/omp-cloudflare](https://github.com/irvinebroque/omp-cloudflare),
  Apache-2.0) is the most complete implementation of the draft so far, and its `CONFORMANCE.md`
  is a model for mapping each clause to its evidence. The kit adopts several of its ideas:
  calendar-date validation, opaque identifiers containing colons, the export envelope of
  manifest, memories and tombstones, and its credential patterns, which `run.py` adapts for
  the 3.5.6 check.
- **Duncan Davidson**: exact identifier comparison and the case and NFC/NFD fixtures (#30), JSON
  as the interchange form and golden markdown/JSON pairs (#33), and a credential rule that can
  be tested, reported here as a warning and not a hard failure (#34).
- **Taylor Dolezal**: #36's approach of keeping one source and building everything else from it
  in CI. `run.py selftest` is written so it can run as a CI step in the same way.
- The first fixtures came from an independent Context Nest adapter written against v0.5 and
  were updated for v0.6 here.

Licensed under the repository's Apache-2.0 license.
