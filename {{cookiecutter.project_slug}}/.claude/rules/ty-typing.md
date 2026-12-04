---
paths:
  - "**/*.py"
  - "**/ty.toml"
  - "**/pyproject.toml"
---

# Strict Type Checking with ty (Python 3.12+)

With **ty** (every rule at its default level, warnings failing the gate), all code passes the check without a single warning or error. Typing is the
contract that holds a modular architecture together: no cosmetic annotations, and no silencing the checker
to move on.

## 1. Modern Typing Syntax and Prohibitions

- **Built-in collections (PEP 585):** importing `List`, `Dict`, `Set`, `Tuple` or `Sequence` from `typing`
  is forbidden. Use `list[str]`, `dict[str, Any]`, `set[int]`, `tuple[str, int]`,
  `collections.abc.Sequence[str]`.
- **Unions and optionals (PEP 604):** `typing.Union` and `typing.Optional` are forbidden. Only the pipe:
  `str | None`, `int | float`.

## 2. Eliminating and Restricting `Any`

`Any` silences the checker and spreads unsafety; an implicitly inferred `Any` is still a gap in the contract.

- **Explicit typing:** every function declares the type of all its arguments and its return.
- **Dynamic payloads:** explicit `dict[str, Any]`, narrowed immediately at the input layer.
- **Forbidden in the domain:** never `Any` in service or repository signatures. If the type can vary, use
  generics. **When the real shape is not decided yet, `object` is the right answer and `Any` the wrong
  one:** `object` forces narrowing, `Any` silences the whole path.

## 3. Modern Generics and Type Aliases (PEP 695)

No classic `typing.TypeVar`: type parameters go in brackets in the signature
(`def get_first[T](items: list[T]) -> T | None`, `class Repository[T]:`). Type aliases use the `type` keyword
(`type JsonDict = dict[str, Any]`), **except** an `Annotated` carrying validation constraints, which stays a
plain assignment (below).

```python
class Repository[ModelT: Base]:
    def __init__(self, *, session: AsyncSession, model: type[ModelT]) -> None: ...
```

**Watch this combination in any FastAPI project:** an `Annotated` whose purpose is to carry a JSON Schema
keyword — `format`, `maxLength`, `ge` — is **not** declared as a PEP 695 alias if that keyword must appear
*inside* the property or parameter. The boundary is not where the type is used: it is **how the alias is
declared**. `type X = Annotated[...]` creates a named type; Pydantic publishes it in `$defs` and leaves the
property as a `$ref` without constraints. A plain assignment *is* the `Annotated` itself, has no name at
runtime, and the keyword is inlined.

```python
# Inlined: `format: date-time` and `maxLength: 120` travel inside the property
RFC3339DateTime = Annotated[AwareDatetime, BeforeValidator(_reject_numeric_timestamp)]
message: Annotated[str, Field(max_length=120)]

# Emits `{'$ref': '#/$defs/AwareTime'}`, and the property loses its `format`
type AwareTime = Annotated[time, AfterValidator(_reject_naive_time)]
```

This applies equally to a query or path parameter and to a model field, input or output: for the parameter
FastAPI emits it, for the field Pydantic does — and FastAPI then hoists it to `components/schemas` — but the
effect is the same: the constraint leaves the property. And the cost is invisible: if the hand-written spec
declares it inline and the served document moves it to a component, no validator complains; only a contract
comparison that looks at each property's *schema*, not just its name, catches it. Where both forms coexist
in a shared params module, check how the neighbour is declared before copying it.

**Two usages do not justify an alias** (`pydantic-schemas.md` §2): writing `Annotated[...]` inline in both
places reads the same. Reserve the `type` statement for what you actually want to publish as a reusable
contract component.

## 4. Abstract Classes (ABC) vs Structural Interfaces (Protocol)

- **`abc.ABC`** when there is a clear "is-a" relationship and you want to share base behaviour or state
  across infrastructure implementations.
- **`typing.Protocol`** in the domain, to declare dependencies on external components without coupling
  them to a concrete base class (`class NotificationSender(Protocol): ...`).
- `@runtime_checkable` only if you need `isinstance()` at runtime.

## 5. `@override` on every implementation of a base class

Every method that implements or replaces one from a base class carries `@override` (from `typing`). Without
it, a change in the base — a different signature, a renamed method — leaves your implementation as an
orphan method nobody calls, and the checker cannot warn you. `@override` turns that drift into an immediate
type error instead of a method that silently stopped being called.

## 6. Strict Data Structures (TypedDict and Literal)

- **`Literal`** for strings, integers or booleans with exact fixed values.
- **`TypedDict`** for structured dictionaries, with `Required`, `NotRequired` and `ReadOnly` (PEP 705) to fix
  key immutability in configuration dictionaries.

## 7. Typing Functions, Callables and Decorators (ParamSpec)

- **`Callable` is imported from `collections.abc`**, never from `typing`.
- **Decorators preserve the signature** using modern `ParamSpec` syntax:
  `def log_execution[**P, R](func: Callable[P, R]) -> Callable[P, R]`.

## 8. Async Code and Generators

The return of an `async def` is typed with the final object: ty infers the coroutine. For streams,
`collections.abc.AsyncIterator` or `AsyncGenerator` — not the abstract utilities from `typing`.

## 9. Type Narrowing

- **Prefer `assert isinstance(x, Class)` or `assert x is not None`** for narrowing, instead of
  `typing.cast`. The one exception is a value `isinstance` can't check, such as a `TypedDict` read from an
  untyped container (lifespan state on `request.state`): one `cast` in the single accessor that reads it
  (`runtime-asgi.md` §2).
- **Custom guards with `typing.TypeIs`** (PEP 742), which narrows in both branches, not `TypeGuard`:
  `def is_str_list(val: list[object]) -> TypeIs[list[str]]`.

## 10. Advanced Typing for Specific Cases

- **`typing.Self`** in factories, builders and fluent methods returning an instance of the same class;
  never the class name as a string.
- **`typing.Never`** to close impossible branches so ty verifies exhaustiveness: if you add a case to
  the enum and don't handle it, the build breaks.

## 11. Circular Imports and Optimisation (typing.TYPE_CHECKING)

`if TYPE_CHECKING:` makes an import visible to ty and nonexistent at runtime. Three reasons to use it:
**breaking a cycle** (the common case), **reducing the import cost** of a heavy module used only in
annotations, and **type-only dependencies** that are then not needed in production.

- **`from __future__ import annotations` is decided per file, not as a global rule.** It defers annotation
  evaluation, but in a stack that **introspects annotations at runtime** (Pydantic building models, FastAPI
  resolving dependencies) turning them into strings forces resolving them later: any symbol not visible in
  the module goes from a type-checker error to a startup failure. Use it only in files that need it.
- **Inside the block** go heavy infrastructure modules, stubs, and classes that create cycles.
- **Restricted use:** a symbol imported under `TYPE_CHECKING` is only valid in pure annotations. Forbidden
  in inheritance, decorators, instantiation (`Class()`) or `isinstance`.

This is how a cycle between two module services is broken, with the annotation quoted because the symbol
does not exist at runtime:

```python
if TYPE_CHECKING:
    from app.modules.invoices.service import InvoiceService


def __init__(self, *, invoices: 'InvoiceService') -> None: ...
```

## 12. Escape Hatches (Ignore with Judgement)

Only when an unstubbed third-party library breaks typing and there is no architectural alternative:
`# ty: ignore[rule-name]` on the specific line, with the exact error. A global or generic
`# type: ignore` that hides other errors on the same line is **forbidden**.

## 13. Calls with Keyword Arguments

ty does not detect a positional argument in the wrong position when two parameters share a type:
`foo(a: int, b: int)` called as `foo(y, x)` passes the check even though they are swapped — it only compares
types, not names. **Every call to a function, method or constructor of the project's own passes its
arguments by name**, except `self`/`cls`. This does not require marking every parameter keyword-only with
`*` in the signature (that is a per-function design decision), only that the caller names the argument even
where the signature would allow it positionally. Calls to third-party APIs follow the library's convention
(`sorted(it, key=…)`).

## 14. Explicit typing inside the body too

Typing does not stop at the signature: **every local variable carries its annotation on its first
assignment**, even if ty could infer it unaided. The same prohibitions as §1 apply — `list[str]`, never
`List[str]`; `float | None`, never `Optional[float]` — and the rest of this file decides which type to use in
each case: `TypedDict` for a fixed-shape payload (§6), `object` instead of `Any` when the shape is not
decided yet (§2).

- **Annotate on the first assignment**, not on every later reassignment: `total: float = 0.0`, and the
  following lines that only update `total` do not repeat the annotation.
- **Don't annotate where Python does not allow it**: the target of a `for`, a comprehension or a `:=`
  assignment accepts no inline annotation — there ty decides and there is nothing to write.
- The reason is not that ty needs it to infer the type: the annotation writes the intent down on the
  line itself, so a refactor that changes what a call returns breaks right there, not two functions further
  down where the value is finally used in an incompatible way.

```python
from decimal import Decimal
from typing import TypedDict


class Item(TypedDict):
    name: str
    price: Decimal


def process_cart(items: list[Item], discount: Decimal = Decimal('0.05')) -> tuple[list[str], Decimal]:
    item_names: list[str] = []
    total_cost: Decimal = Decimal(0)
    for item in items:
        discounted_price: Decimal = item['price'] * (1 - discount)
        item_names.append(item['name'])
        total_cost += discounted_price
    return item_names, total_cost
```
