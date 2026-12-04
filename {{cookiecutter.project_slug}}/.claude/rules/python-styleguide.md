---
paths:
  - "**/*.py"
  - "**/pyproject.toml"
  - "**/.editorconfig"
---

# Python Style — the shape of the code

An adaptation of the **Google Python Style Guide §3**: how code is written once what it does
has been decided. Two topics from that guide are not here because they already have an owner: **comments and
docstrings** are set by `comments-and-docstrings.md` (stricter) and **typing** by `ty-typing.md` — of
Google's §3.19 only how an annotated signature is *split* survives here (§18), since that is formatting.

What Google says and is **not** applied here, so nobody reintroduces it:

| Topic | Google | Here |
|---|---|---|
| Line length | 80 | **120**, in `[tool.ruff] line-length` and in `.editorconfig` |
| `Optional[X]` / `Union[X, Y]` / `TypeVar` / `# type: ignore` | allowed | forbidden by `ty-typing.md` |
| Conditional imports | discouraged | prescribed by `ty-typing.md` §11 |
| Silencing the linter | `# pylint: disable=` | **`# noqa: RULE`** (ruff) |
| Per-file licence boilerplate | mandatory | not used |

## 1. Who owns formatting

Two files read together: **`[tool.ruff.format]`** (`quote-style = 'single'`, `indent-style = 'space'`,
`skip-magic-trailing-comma = false`, `line-ending = 'lf'`), applied by the formatter; and **`.editorconfig`**,
which applies even if you run nothing (`utf-8`, `lf`, `insert_final_newline`, and for `*.py`
`trim_trailing_whitespace`, `indent_size = 4`, `max_line_length = 120`) and is what makes two editors produce
the same diff. Don't hand-reformat what the formatter normalises or fight its output: that is discussed in
`pyproject.toml`, not file by file.

**Paths listed in `extend-exclude` are outside the formatter** — there these rules are applied by hand, and an
unformatted excluded file is the expected state, not an oversight. Beware the shortcut: **naming an excluded
file explicitly** (`ruff format path/to/excluded.py`) does format it, because the exclude only acts when walking
the tree, and it puts noise nobody asked for into the diff.

## 2. Line length and how to break

- **120 characters**, declared in two places that move together: `line-length` in `[tool.ruff]` and
  `max_line_length` in `[*.py]` of `.editorconfig`.
- **Backslash line continuation is forbidden.** Use implicit joining inside parentheses, brackets or braces,
  adding a pair of parentheses if needed. This doesn't affect a backslash *inside* a string.
- **Break at the highest possible syntactic level**, and if you break twice, at the same level.
- A long import and a URL or path that breaking would make useless are accepted over the limit.
- A literal that doesn't fit is split with implicit joining, with no operator or backslash:

```python
message = (
    'This will build a very long long long long long long long long long long long long long long long '
    'long long long long long long long long long long string'
)
```

## 3. Indentation and trailing commas

- **4 spaces, never tabs.**
- **Hanging indent of 4, never visual alignment with the opening delimiter.** Google allows both; here not:
  `.editorconfig` disables both alignments (`ij_python_align_multiline_parameters`, `..._in_calls`) and sets
  `ij_continuation_indent_size = 4`. Aligning with the parenthesis forces reindenting the whole call when the
  function is renamed and pollutes the diff with lines that didn't change.
- **Nothing on the first line** when you are going to break. The closer goes at the end of the expression or
  on its own line, at the indentation of the line that opened it.
- **Trailing comma** only when the closer doesn't share a line with the last element, and in one-element
  tuples. With `skip-magic-trailing-comma = false` that comma is an order to the formatter: leave it and it
  explodes the container to one element per line; remove it and it joins it back if it fits.

```python
foo = long_function_name(var_one, var_two)  # fits: one line
onesie = (foo,)  # one-element tuple
```

- **Import blocks are the exception:** `split-on-trailing-comma = false` in `[tool.ruff.lint.isort]` means the
  trailing comma doesn't keep them open, so `from x import (a, b)` collapses to one line if it fits in 120.

## 4. Blank lines

Two between top-level definitions (functions or classes). One between methods and between a class docstring
and its first method. None right after a `def`. Inside a function, whatever helps reading it.

## 5. Whitespace

- **No space** inside parentheses, brackets or braces; before a comma, semicolon or colon; nor before the
  parenthesis or bracket opening a call, index or slice. **Nor at end of line.**
- **One space after** a comma, semicolon or colon, except at end of line.
- **One space on each side** of assignment, comparisons (`==`, `<`, `in`, `is`, …) and booleans. For
  arithmetic, use judgement.
- **Never spaces around the `=`** of a keyword argument or default value — **except** when the parameter has a
  type annotation, where they do go.
- **Don't align vertically** with spaces (`:`, `#`, `=`): renaming a key forces touching every neighbouring
  line.

The `E`/`W` rules check this in addition to the formatter, and `.editorconfig`'s `trim_trailing_whitespace`
handles trailing spaces even if you run nothing.

## 6. Parentheses and statements

- **Parentheses sparingly:** not in a `return` or a conditional, except for implicit continuation or to mark a
  tuple (`return foo`, not `return (foo)`; `if not x:`, not `if not(x):`). In a one-element tuple yes, because
  they read better than a lone comma.
- **No semicolons**, neither to end a line nor to join two statements.
- **One statement per line**, with no exceptions: the formatter splits a one-line `if x: return` anyway.

## 7. Strings

- **Single quotes** (`quote-style = 'single'`). Double quotes only to avoid escaping a quote inside the string;
  the formatter respects that exception.
- **Format with f-strings, `%` or `.format()`**, never concatenating with `+` to build a message (a lone
  `a + b` is fine).
- **Never accumulate a string with `+=` in a loop:** accumulate in a list and `''.join(...)`, or write to an
  `io.StringIO`. The `+=` version can degrade to quadratic time, and CPython sometimes optimising it is an
  implementation detail nobody promises.
- **`"""` for multiline**, never `'''`. A multiline string doesn't follow the code's indentation: if you can't
  accept the extra spaces, concatenate single-line strings or use `textwrap.dedent()`.

## 8. Logging

Levels, structured format and the PII ban are set by `async-ops.md`. Here only the **shape of the call**: **the
message is always a constant literal** and the values travel separately — as key-value fields when the logger
takes them, otherwise as `%` arguments — never interpolated with an f-string. A constant message can be
grouped and queried as one event, and you don't pay to render a message no handler will emit.

## 9. Error messages

Applies to an exception's message and to any text that ends up in front of a person:

- **Describe the real condition**, not the one you assume. An `except OSError` after an `rmdir` doesn't mean
  "already deleted": it means it couldn't be deleted.
- **Interpolated values stand out at a glance:** `f'Not a probability: {p=}'` reads better than a value glued
  to the text, and `%r` in a log makes clear where the value starts and ends.
- **Greppable:** don't build the sentence around the variable value, or if the value turns out to be
  `deleted` the message ends up saying anything.

The message's language and the ban on citing rules or specs in it are set by `comments-and-docstrings.md`.

## 10. Files, sockets and stateful resources

Close them explicitly with `with` — and likewise everything that closes the same way: database connections,
`mmap`, matplotlib figures. For what doesn't support `with`, `contextlib.closing()`. Don't rely on the
collector: there is no guarantee when `__del__` runs, an unexpected reference from a traceback can extend the
object's life indefinitely, and tying the resource's life to the object's is the mistake that reappears every
decade in every language. Resources that live as long as the process — the engines, the HTTP client — are set
by `runtime-asgi.md` §2. If you can't use a context manager, document how the resource's lifetime is managed.

## 11. Import formatting

`ruff` (rule `I`) sorts and groups on its own, via `[tool.ruff.lint.isort]`: five sections in the order
`future`, `standard-library`, `third-party`, `first-party`, `local-folder`; `known-first-party` set to the
application package, without which it would land among third-party imports; and
`no-lines-before = ['local-folder']`, which attaches relative imports to the first-party block. What the tool
doesn't decide:

- **One module per `import` statement** (`import os, sys` is not written). A `from` import may bring several
  names, and the formatter joins them on one line when they fit (§3).
- They go **at the top of the file**, after the module docstring and before any global or constant. The
  exception is test suites: `PLC0415` is disabled for tests, so an import inside a fixture is legitimate there
  when it avoids a cycle.
- Within each group, lexicographic order by full module path, ignoring case.

What is imported from `typing` and how imports are deferred is set by `ty-typing.md`.

## 12. Naming

`module_name`, `package_name`, `ClassName`, `method_name`, `ExceptionName`, `function_name`,
`GLOBAL_CONSTANT_NAME`, `global_var_name`, `instance_var_name`, `function_parameter_name`, `local_var_name`. A
leading underscore marks internal. Checked by `ruff` (rule `N`) with a single tweak: `classmethod-decorators`
includes Pydantic validators, so the `cls` of a `field_validator` isn't flagged.

- **Descriptive**, in proportion to the scope where they are visible.
- **Don't abbreviate**, least of all by deleting letters inside a word.
- **A single character** only for counters and iterators (`i`, `j`, `k`), `f` in a file `with`, and
  unconstrained private type variables.
- **Avoid a leading double underscore:** name mangling doesn't make it truly private and gets in the way of
  reading and testing. One underscore is enough.
- **Never:** dashes in a module or package name, inventing `__double_underscore__` names (those a library
  defines, like `__tablename__`, are used as documented), offensive terms, or names that include the type
  (`id_to_name_dict`).
- Files always have the `.py` extension and never dashes, so they can be imported and tested.
- **Test names:** `test_<what_it_tests>_<state>`.
- If code following a paper's notation comes in, those short names win, the source is cited, and the rule is
  silenced with a `# noqa` of the narrowest possible scope.

### A caught exception is always named `error`

No `exc`, `ex`, `e` or the lowercase class name: always `error`, both in `except ... as error` and in the
`raise ... from error` that re-raises or wraps it. It is the same spot in every file, so the reader doesn't
have to learn a different name per block, and `grep -n 'from error'` finds every re-raise in the codebase with
one search.

```python
# Bad — a different name in each except, saying nothing `except` doesn't already say
try:
    return await rates_client.fetch(currency=currency)
except UpstreamTimeoutError as exc:
    raise RatesUnavailableError(currency=currency) from exc
except UpstreamResponseError as e:
    raise InvalidRatesError(currency=currency) from e

# Good — one name, across the whole codebase
try:
    return await rates_client.fetch(currency=currency)
except UpstreamTimeoutError as error:
    raise RatesUnavailableError(currency=currency) from error
except UpstreamResponseError as error:
    raise InvalidRatesError(currency=currency) from error
```

It also applies when two exceptions share a block (`except (Foo, Bar) as error:`) and when the block re-raises
nothing, only logs or builds a default value from `error`.

## 13. Getters and setters

Use them when they add behaviour: the operation is expensive, invalidates state or rebuilds something, now or
predictably. If they only read and write an internal attribute, make the attribute public — a function call
promises a cost that doesn't exist. Names `get_foo()`/`set_foo()`, or a `@property` if the logic is simple. If
something used to be accessed as an attribute, don't tie the new getters to a `@property`: let the code that
depended on the old behaviour fail visibly, instead of continuing to work with a cost that is no longer what it
was. The ban on `@property` **in models** is set by `sqlalchemy-orm.md`.

## 14. Function length

Small, single-focus functions. There is no hard limit, but past ~40 lines consider whether it can be split
without harming the program's structure. Working today is not the criterion: the problem is whoever adds a case
to it six months from now. And don't be intimidated by an existing long function — if it is hard to debug or
you want to reuse a piece, splitting it is the right change.

## 15. Don't extract a single-use private function

Before pulling a fragment out into a private function (module-level or method), count how many calls it would
have. **With two or fewer, don't extract**: the code stays where it is used, and if the fragment is an
expression — building an object, transforming a collection — it is written inline with a comprehension,
inline conditional or implicit joining, never stored in a variable that is read only once to pass to the next
line.

```python
# Bad — two helpers only build_order_summary calls, and a variable
# (`totals`) read only once to pass to the next line
def _line_totals(order: Order) -> list[Decimal]:
    return [line.quantity * line.unit_price for line in order.lines]


def _total_of(order: Order) -> Decimal:
    totals = _line_totals(order)
    return sum(totals, Decimal(0))


def build_order_summary(order: Order) -> OrderSummary:
    return OrderSummary(id=order.id, total=_total_of(order))


# Good — inline, with a generator expression and no intermediate functions
def build_order_summary(order: Order) -> OrderSummary:
    return OrderSummary(
        id=order.id,
        total=sum((line.quantity * line.unit_price for line in order.lines), Decimal(0)),
    )
```

Extract only when the fragment is called **three times or more**, or when leaving it inline breaks §14's ~40
line limit or nests more than two levels of loop or conditional inside the calling expression — there a named
function reads better than the expression it replaces. When the fragment does need a name for what it does, not
for how often it is called, the way to give it one without pulling it out of the method is a nested function —
see §16.

## 16. Nested functions: when the fragment does need a name

There is a middle ground between leaving the fragment inline (§15) and pulling it out into a module or class
function: a **nested function**, declared inside the method that uses it. It is the right form when **both
conditions hold at once** — with only one, there is no need to nest anything:

- **Only the enclosing function uses it.** If another place would need it, it is a candidate for a module or
  class function, and then count how many calls it would have (§15).
- **It does real data manipulation**: it builds an intermediate structure — grouping, indexing, validating,
  reshaping something — from the method's context. A one-line transformation that already fits in a
  comprehension or inline conditional doesn't qualify: that is still §15.

The nested function **closes over the method's context** (`self`, the parameters) without having to receive it
as arguments, so its signature doesn't repeat what is visible two lines above. It is declared at the start of
the method body, invoked immediately after, and the result is stored in a variable named as the symbol would be
if it were top level — without the leading underscore.

```python
def build_order_summary(order: Order) -> OrderSummary:
    def _totals_by_category() -> dict[str, Decimal]:
        totals: dict[str, Decimal] = defaultdict(Decimal)
        for line in order.lines:
            totals[line.product.category] += line.quantity * line.unit_price
        return totals

    totals_by_category: dict[str, Decimal] = _totals_by_category()
    return OrderSummary(
        id=order.id,
        totals_by_category=totals_by_category,
        total=sum(totals_by_category.values(), Decimal(0)),
    )
```

Grouping lines by category is not a one-line transformation — it walks, groups and builds an intermediate
dictionary — and nothing outside this function needs it, so it is nested instead of living next to it as yet
another module-level helper.

Don't make it the default habit: if the fragment is still a short expression — a comprehension, an inline
conditional — §15 still rules and it stays inline, with no name wrapping it.

## 17. Executable files

Most `.py` files don't have `#!`. Only one meant to be run directly, and then `#!/usr/bin/env python3` (the
kernel uses the line; Python ignores it on import). Its functionality goes in a `main()` function under
`if __name__ == '__main__':`, so the module can be imported — and documented with `pydoc` — without running
anything. Mind what you leave at the top level of any module: it runs on import.

## 18. How to split an annotated signature

- Break **between parameters**, never between the name and its annotation. If it all fits on one line, leave
  it.
- With breaks, one parameter per line, a comma after the last so the return type gets its own line, and the
  closing parenthesis at the `def`'s indentation — never aligned with the opening one (§3).
- **Prefer not to split a type:** if a name and its type don't fit together, declare an alias for the type
  before splitting the annotation.

```python
def list_orders(
    self,
    *,
    filters: OrderFilters,
    page: int,
) -> OrderPage: ...
```
