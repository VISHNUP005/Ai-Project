# Backend analyzer facts (schema v1)

Produced by `uv run python -m engine.analyze <repo> --ref <branch> --out facts.json`.
Static only: repository code is parsed with Python's `ast`, never imported or executed. Files come through the
Phase 2 safety layer (excluded/blocked files are not analysed; redacted files are analysed in redacted form).

## Rules every fact follows
* `evidence` = `{file, line, end_line, note?}` (file paths are repo-relative, lines are 1-based).
* `confidence`: **high** proven by the syntax tree (literals, resolved imports); **medium** follows a naming/structure
  convention or an author annotation placed away from the code; **low** textual hint only.
* Anything not provable goes to `unresolved` or is counted in `call_stats_per_function`. Nothing is guessed.
* Names, types, defaults, enum values and messages are copied exactly as written (`*_source` keys hold the source text).

## Top-level keys
| Key | Content |
|---|---|
| `meta` | repo, ref, commit, scan run id, safety rules version, scan counts |
| `files` | `analyzed`, `tests_scanned_for_rule_refs`, `skipped` (by reason: `blocked:secret`, `excluded:*`, `role:test`, `role:migration`), `parse_errors` |
| `symbols` | functions/methods/classes: id, signature, decorators, layer (+`layer_basis`), role (enum/schema/model), evidence |
| `routes` | method, full path, handler, mount chain, params (`in`: path/query/header/cookie, `required`, `public_name` = alias), `request_body`, `response_model`, `status_code_effective`, `dependencies`, `auth` |
| `schemas` | Pydantic models: fields (annotation, required, nullable, default, alias, constraints, refs), validators |
| `enums` | members with exact values and order |
| `tables` | SQLAlchemy tables: columns (sql_type, type_source explicit/inferred, nullable, pk, fk, enum), relationships, constraints, mixin origin |
| `validations` | every `raise`: exception, status/code/message (mapped via the exception's `__init__` signature), `guard` condition, `rule_ids` + `rule_id_links` (line, placement above/trailing) |
| `rules` | author annotations of requirement IDs (comment/docstring) with the anchored statement/condition and its effects; `ref_kind` = behavior/stub/declaration/constant/doc/doc_range |
| `constants` | UPPER_CASE module constants and config dataclass defaults, with value and rule IDs |
| `requirements` | rows parsed from markdown tables (`| ID-NN | ... |`) |
| `requirement_coverage` | per requirement: `code_status` (below), `ref_kinds`, files, tests mentioning it |
| `test_rule_refs` | test files/functions that mention a rule ID (a claim, not proof of coverage) |
| `edges` | calls, instantiates, references (function values), uses_enum, references_model, references_schema, references_class; only proven targets |
| `chains` | per route: breadth-first hops handler -> service -> repository (each hop: who called it, file:line), tables touched (`constructs`/`references`), rule IDs and validation count along the chain |
| `unresolved` | `items` (unmounted routers, dynamic prefixes `«?»`, unresolved includes) and `call_stats_per_function` (external/builtin/dynamic/unknown call counts) |
| `stats` | counts and requirement status summary |

`code_status` values: `annotated_logic` (a rule ID sits on real logic) / `annotated_stub_only` (only on `NotImplementedError`)
/ `annotated_declaration_or_constant_only` (model/schema field or constant) / `mentioned_in_docstring_only`
/ `docstring_range_only` (inside an "A-01 .. A-16" range, low confidence) / `not_referenced_in_code`.
These describe what authors *claimed*; they do not prove a rule is implemented correctly.

## Verified how
Tests compare the analysis of all four HRMS branches with what FastAPI (`app.openapi()`) and SQLAlchemy
(`Base.metadata`) report themselves, via a test-only oracle (`tests/oracle/hrms_oracle.py`). The engine never runs repo code.

## Known limits (v0.1)
* Calls through local variables or instance attributes (`db.add(x)`, `x = Foo(); x.m()`) are counted, not linked (no type inference).
* Function-level imports are treated as module-wide. `app.mount`, `add_api_route`, websocket routes, class-based dependencies
  and dependency factories that do not return a nested function are not followed (the last is reported as `note`).
* Table access is "references/constructs the model class"; read vs write is not proven. Raw SQL strings and Alembic migrations are not analysed.
* Layer (router/service/repository/...) comes from file names (medium confidence).
* Python backends only; Dart/Flutter analysis is a later phase.
