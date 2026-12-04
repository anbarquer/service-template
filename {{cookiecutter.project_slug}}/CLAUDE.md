# Project rules for AI assistants

This file documents **how we work** in this repository: language, testing discipline and
the quality-gate policy. How to use the day-to-day tooling lives in `README.md`.

## Who owns what

| Document | Owns |
|---|---|
| This file | How we work: language, quality gate, testing discipline |
| `README.md` | Tooling: local environment, Makefile, scripts, conventions and how to use them |
| `.claude/rules/*.md` | Per-technology practice and architecture rules applied to the code (layers, tenancy, schemas). Loaded according to the `paths` in their frontmatter |
| `openapi.yaml` | What the API must *do*: the contract |
{%- if cookiecutter.use_kubernetes == 'yes' %}
| `PROPOSAL.md` | Production deployment recommendations beyond what `kubernetes/` ships |
{%- endif %}

**No document repeats what another owns.** If a change leaves one of them out of date,
update it in the **same commit**: nothing lints prose, so drift survives a green gate.

## Generated code is not edited by hand

`app/modules/*/generated/` is derived from `openapi.yaml` by `scripts/generate.py`
(`.claude/rules/openapi-design.md` explains what is generated and what is written by
hand). It is gitignored and rebuilt by `make generate-all`; to change a route, change the
spec and regenerate.

## Language

Every `*.md` file is written **in English**. Code, comments, docstrings, logs, exception
messages, test names and commit messages are in English too, whatever the language of the
conversation.

## The quality gate does not run unless someone asks for it

It is a prohibition, not a preference: a full run burns a large share of an AI session's
context, and spending it unasked is the most expensive mistake here. Closing a task,
touching many files or suspecting a breakage do not justify it.

**Nor in pieces:** running `make format`, `make lint`, `make typecheck`, `make coverage`,
`make test`, `make test-imports` or `make test-contract` one by one, or `pytest` over the
whole suite, is running it all the same. It only runs when the user asks in those words or
equivalent ("run the gate", "run the tests", "verify"). While iterating,
`uv run pytest -q --reuse-db -m 'not contract' -k <test>` on the module you touch is enough.

When a change is finished, **offer it in one line and wait for an answer**. If you finish
without running it, say so explicitly in the report, so the user knows what is still
unverified. This is the canonical statement of the policy: any other mention of "the
quality gate", including the order of its steps in `README.md`, refers to this.

## Test first

New behaviour starts with a failing test: RED → GREEN → REFACTOR. Write the test, watch it
fail for the reason you expect, write the least code that makes it pass, then clean up with
the test green. A bug fix starts with a test that reproduces the bug. How tests are
structured, where they live and which fixtures exist is set by `.claude/rules/testing.md`.

## Which scripts in `scripts/` are tested

Decide which category a script falls into before writing a test for it:

- **Local development tooling → not tested.** Scripts that only exist to set up or drive
  the local environment: seeding the local database, benchmarks, any utility whose only
  user is whoever develops on their machine. No deployed environment runs them; if one
  breaks, it shows when used and is fixed then.
- **Scripts that generate, check or modify something the application runs → tested.**
  For example the router generator{% if cookiecutter.use_multi_tenant == 'yes' %} or the tenant migration runner{% endif %}. Their output
  ends up in the code or in the application's database, so a silent failure reaches the
  product. They follow `.claude/rules/testing.md` and the RED → GREEN → REFACTOR cycle like
  any module.

The criterion is **what the script acts on**, not its size or complexity. When in doubt: if
its effect stays in the local environment of whoever runs it, it is tooling; if it touches
`app/` or what the application runs, it is tested.
