---
paths:
  - "**/*.py"
---

# Comments and docstrings

Applies to all code you write or edit, tests included. Auto-generated files are out of scope: don't remove
headers written by a tool (Alembic revision docstrings, `*_pb2.py`, generated clients). Design rationale
lives in the project's architecture and decision docs (ADRs, design docs) and in the other rule files; the
code does not repeat it.

**§1–§10 are the core rules** and are stricter than any external guide. **§11–§19** collect what
the *Google Python Style Guide* contributes on docstring mechanics, tests, overridden methods, classes,
exceptions, inline comments, wording and `TODO`. Where Google disagrees with §1–§10, §1–§10 win: we do not
adopt its mandatory docstring on every public API, the "Typical usage example", the per-file licence block,
or the paragraph before every complex operation.

## 1. Language

**Everything inside a code file is written in English:** comments, docstrings, identifiers, `TODO` text, log
and exception messages, test names. This holds whatever the language of the instructions, the conversation
or whoever is writing to you. If you reason in another language, translate before the comment reaches the
file. Exception: user-facing strings whose language is a product requirement (UI, i18n).

## 2. Default

**Write no comments.** A comment is an exception that must be justified, not a courtesy. Naming, types and
small functions are the primary documentation; reach for a comment only when those three have failed.

## 3. The test

*Would this line surprise a competent person who knows this code and has the file open?*
No → delete the comment. Yes → what surprises them is the only thing the comment says.
"Surprising" = the code looks wrong, arbitrary or fragile and isn't. It does **not** mean "it took me a while
to get here".

## 4. Hard limits

- **At most 2 lines** per comment. If it needs more, restructure the code or move it to a design doc.
- **At most 80 characters** per line, including the `#` — narrower than the 120 code limit on purpose.
- **No block comments** over imports, constants or `__init__` bodies, unless they pass §3.
- More than one comment per ~20 lines is a bad sign: delete the weakest.
- State the fact, not the reasoning that produced it. One sentence.

## 5. Never write

- A restatement of what the code does (`# Save the repository`).
- A citation of a spec, an ADR, a ticket or a decision number. The one exception is the ticket in a `TODO`
  (§19).
- A reference to a rules file (§6).
- A design justification, or a defence against a reviewer's imagined objection.
- What the code does *not* do, alternatives considered or discarded paths.
- An explanation of `TYPE_CHECKING`, deferred imports or other standard project patterns.
- History: "it used to be X", "changed to Y". Git keeps that.
- Who calls the code ("today, only the users service"): it expires with the second caller.
- A comment on a constant whose name already says it.

## 6. Never reference the rules

Rule files, `AGENTS.md`, `CLAUDE.md` and change-proposal documents are instructions *for you*: they are not
part of the code's vocabulary and do not appear in anything you commit — not in comments, docstrings, commit
messages or PR descriptions. No paths to rule files, no pointers to sections or decisions (`§11`,
`Decision 2`, `per ARCHITECTURE.md §8`), no phrases that name the instruction layer ("as the rules require",
"the convention mandates"), and no notes that a rule allows what you just did.

Two reasons: it is a **second copy that drifts** (rename the file or renumber the decision and the code points
to something that no longer says that), and it is **aimed at the wrong reader** — whoever opens the file wants
to understand the code, not to be shown you complied with a document they don't have in front of them. If the
code needs a rule to be cited to make sense, the rule has failed to be self-evident: state the constraint
itself, in your own words, in one sentence, or say nothing.

```python
# Bad — points at the rulebook
# Deferred per ty-typing.md to avoid the import cycle.

# Bad — names the instruction layer
# ARCHITECTURE.md permits depending on another domain's service.

# Good — the constraint, standing on its own, and only if it passes §3
# Comparison is case-sensitive: the provider echoes the ID verbatim.
```

The same goes for identifiers and structure: no `_arch_8_allowed_dep`, no `# --- Decision 3 ---` headers, no
module docstring summarising which spec gave rise to the file. Explaining it **in conversation or in a review
reply** is fine: the prohibition is about what gets committed.

## 7. Do write

- A workaround for an external bug or platform quirk, with a link.
- A constraint that originates outside the file and is not visible from it (an undocumented API limit, the
  column the DB indexes on, a contract with the caller).
- Code that reads like a mistake and isn't (`# noqa`, deliberately swallowed exceptions, deliberate
  ordering).
- A unit, format or invariant the type does not convey (`# UTC, seconds`).
- A performance decision with a **measured** reason (`# ~40x faster than .apply()`).
- A deliberate absence: a column that references another table without a `ForeignKey`, or a relationship
  without `cascade`, is not an oversight — name the real constraint that requires it. Without this, both
  developers and AI assistants "fix" the absence and reintroduce coupling that was removed on purpose.
- A `WHERE` that exists to restrict visibility for authorisation (not just to filter business data) — state
  which permission invariant it enforces and that it must remain a `WHERE` clause, never a post-fetch filter.
- A chokepoint: one of the few functions many others depend on (permission resolution, the database
  session, tenant binding) states what depends on it and what changing it enables, so a future optimisation
  knows where to plug in without touching the rest of the code.
- A handler or query that rebuilds a relationship the database cannot guarantee on its own (no FK between the
  tables involved) — say which invariant it restores, not just what it does.
- `TODO: <ticket> - …` with the ticket that gives context (format in §19).

## 8. Docstrings

- **Public functions, classes and modules get one only when their name and signature don't already say
  it**, and then it is one line, imperative mood, ending in a period. No additional body unless the caller
  cannot use it otherwise.
- **`Args`/`Returns`/`Raises`:** only for parameters whose name and type don't explain them, or exceptions
  the caller must handle. Never a table that repeats the signature.
- **No docstring at all:** private helpers (`_foo`), dunders, simple properties, test functions, or anything
  whose name is the docstring.
- Never describe the implementation: the docstring is the contract, not the method.

## 9. Worked example

Two comments that are candidates for deletion in a typical review: a six-line essay on a deferred import — it
explained a pattern the typing rules already mandate and cited the rules file by path and section (§5, §6) —
and a domain mapping that restated a spec decision, cited it by number and detailed which values were
*excluded* when that is already visible in the tuple itself. The only thing that survives that pruning is
what the signature cannot say:

```python
self._repository = repository
# None when built by `dependencies`; only `get_for_user` requires it.
self._users = users
```

`UserService | None` already says it is optional; it does not say *which* call sites tolerate the `None`.

## 10. When you feel the urge

A long comment is usually one of four things: **a bad name** (rename), **a function doing two things** (split
it), **a decision that belongs in a design doc** (put it there and stay silent in the code), or **a missing
test** (a test documents better than prose). Reach for those four before prose.

## 11. Docstring mechanics

- **Always `"""`**, also for one-liners: it is the only thing `pydoc` and tools recognise.
- **The summary line is one physical line** and ends with a period, question mark or exclamation mark. The
  limit here is the formatter's, 120, not Google's 80.
- **If you write more** (§8 says when), a blank line follows the summary and the rest starts at the column of
  the first quote.

## 12. Module docstring in a test file

**Not needed**, and omitted by default. It only exists when it adds something not deducible from the file:
how the suite runs, unusual setup, a dependency on the external environment. A docstring that repeats the
module name (`"""Tests for app.modules.users.repository."""`) is not written.

## 13. Descriptive or imperative, but one per file

It can be descriptive (`"""Fetches rows…"""`) or imperative (`"""Fetch rows…"""`), but don't alternate within
the same file. **The established style is imperative** ("Return…", "Build…"); follow it unless you are
editing a file that consistently uses the other. **A `@property` is the exception:** it is documented as an
attribute, with a noun phrase (`"""The DSN the async engine connects with."""`), not as a function returning
something.

## 14. What the contract includes

A docstring (§8) must be enough to write a call **without reading the body**. Two clarifications:

- **A side effect is documented.** If the function mutates an argument or leaves the system different from
  how it found it, that is part of the contract.
- **`Raises:` lists only exceptions relevant to the interface.** Don't document the one raised when the
  caller violates what the docstring requires: that would make incorrect use part of the API.

## 15. Overriding methods

A method with `@override` **needs no docstring**: the decorator already says where it is documented. It only
gets a docstring when the implementation **genuinely refines** the base contract (a new side effect, a condition the base does not
promise), and then it documents that difference, not the whole method. `"""See base class."""` adds nothing:
omit it.

## 16. Classes and exceptions

A class docstring starts with **one line saying what an instance represents**: not "class that…" nor "this
class is used to…". **An exception describes the condition it represents, not the place it is raised** —
"Raised when…" describes the caller's context, which changes as soon as someone raises it elsewhere; what is
stable is what it means (`"""No order with the requested id."""`). If you document public attributes,
use an `Attributes:` section with the `Args:` format, and only for those the name and type don't already
explain (§8).

## 17. Block and inline comments

§2 still rules: by default, none. When one passes §3, **start it at least 2 spaces after the code**, with `#`
and at least one space before the text. **Never describe what the code does**: assume the reader knows Python
better than you; what they don't know is what you intended.

## 18. Punctuation, spelling and grammar

Initial capital, correct punctuation and spelling. A complete sentence reads better than a fragment; short
end-of-line comments can be more informal, but be consistent within the file.

## 19. TODO comments

`TODO` in capitals, a colon, the **ticket** that gives context, a dash and the explanation:

```text
# TODO: PROJ-123 - Replace the mocked dataset once the table lands.
```

The ticket is what gets tracked, so no person or team goes in its place: `TODO(user)` and `TODO: @user` are
ruled out — who wrote it is in Git, and the name expires before the task does. If the `TODO` is "do something
later", tie that later to a verifiable event ("when every client accepts the paginated response"), not a vague
date.
