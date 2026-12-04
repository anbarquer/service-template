---
paths:
  - "**/schema.py"
  - "**/schemas.py"
  - "**/schemas/**/*.py"
  - "**/dto.py"
  - "**/dtos.py"
  - "**/controller.py"
  - "**/controllers.py"
  - "**/controller/**/*.py"
  - "**/controllers/**/*.py"
  - "**/router.py"
  - "**/routers.py"
  - "**/routes.py"
  - "**/routers/**/*.py"
  - "**/api/**/*.py"
  - "**/endpoints/**/*.py"
  - "**/repository.py"
  - "**/repositories/**/*.py"
  - "**/settings.py"
  - "**/config.py"
  - "**/settings/**/*.py"
  - "**/config/**/*.py"
---

# Validation and Serialisation with Pydantic V2

Pydantic V2 is the application's data boundary: everything entering or leaving over HTTP, all
configuration and every DTO crosses a Pydantic model (the one deliberate exception, the filter object, is in
`fastapi-endpoints.md` §2). Take advantage of its Rust core — define types well
and let the library validate, instead of writing validation by hand.

## 1. Model Configuration (`model_config`)

- **Explicit `ConfigDict`:** Configure models via `model_config = ConfigDict(...)`, never with the
  V1-style inner `Config` class (deprecated).
- **Settings by Model Role:**
    - *Output schemas (Read):* `from_attributes=True` so you can `model_validate(orm_obj)`.
    - *Input schemas (Create/Update):* `extra='forbid'` to reject undeclared fields (stops clients from
      silently slipping data in) and `str_strip_whitespace=True`.
    - *Internal DTOs and Value Objects:* `frozen=True` for immutability and hashability.
- **Populate by Name + Alias:** When the external JSON uses `camelCase`, define
  `alias_generator=to_camel` with `populate_by_name=True`, keeping `snake_case` in Python. The same pattern
  (`validation_alias=...` + `populate_by_name=True`) decouples a field's public name from the underlying
  ORM column name when they differ, without renaming either.

## 2. Rich Types and Declarative Constraints

- **Do Not Hand-Validate What the Type Already Expresses:** Don't write `if len(x) > 50: raise` when you can
  declare the limit in the type. Use `Annotated` + `Field` or constrained types:
    - `Annotated[str, Field(min_length=1, max_length=255)]`
    - `Annotated[int, Field(ge=0, le=100)]`
    - `EmailStr`, `HttpUrl`, `UUID` (not `UUID4`: identifiers are time-ordered UUIDs,
      `sqlalchemy-orm.md` §1), `AwareDatetime` (timezone required).
- **Reusable constrained types:** a constraint repeated in three or more fields becomes a named alias,
  declared as a **plain assignment**, not a PEP 695 `type` statement: the `type` form moves the constraints
  out of the property into a `$ref` (`ty-typing.md` §3).

  ```python
  NonEmptyStr = Annotated[str, Field(min_length=1, max_length=255)]
  Percentage = Annotated[int, Field(ge=0, le=100)]
  ```

- **Exact Numerics:** For money or exact quantities use `Decimal` with
  `Field(max_digits=..., decimal_places=...)`, never `float`.

## 3. Validators: When and How

- **Order of Preference:** (1) declarative constraints on the type → (2) `@field_validator` for single-field
  rules → (3) `@model_validator(mode='after')` for rules spanning several fields. Don't use validators for
  what a constraint solves.
- **`mode='after'` by Default:** Prefer `@field_validator(..., mode='after')`, where the value already has
  its guaranteed type. Reserve `mode='before'` for normalising/coercing raw input (e.g. parsing a string
  into a type).
- **Pure Validators:** A validator has no side effects and does not access the DB or external services.
  Business rules that require I/O belong to the domain service, not the schema.
- **One meaning for "no text":** an optional text field normalises `''` to `None` in a `mode='before'`
  validator (a reusable `BeforeValidator` in the alias), so the database only ever sees `NULL`
  (`sqlalchemy-orm.md` §1).
- **Computed Fields:** For derived output fields use `@computed_field`, not a validator that mutates state.

## 4. One Schema per Operation (Never Reuse a Single Model)

- **One Schema per Intent:** Don't use the same model to create, update and read. Define explicit
  families: `ItemCreate` (no `id`, no timestamps), `ItemUpdate` (all fields optional for PATCH),
  `ItemRead` (with `id`, `created_at`, loaded relationships).
- **Correct Partial PATCH:** In `ItemUpdate`, distinguish "field absent" from "field set to null" by using
  `model_dump(exclude_unset=True)` when applying the patch, so you don't overwrite with `None` what the
  client did not send.
- **Shared Base Model:** Extract common fields into an `ItemBase` and have `Create`/`Read` inherit from it,
  without dragging write-only fields into reads.

## 5. Safe, Contract-Aware Serialisation

- **Never Over-Expose:** The `Read` schema is an explicit allow-list. Adding a field to the ORM model must
  not automatically leak it to the API; it only appears if it is in the schema.
- **`model_dump` with the Right Mode:** When producing JSON by hand use `model_dump(mode='json')` so
  `datetime`, `UUID`, `Decimal` and `Enum` serialise to valid JSON types.
- **Consistency with the ORM loading strategy:** a `Read` with nested relationships requires the
  repository to have loaded them explicitly (`selectinload`/`joinedload`). A schema declaring a
  relationship the query did not hydrate is a contract bug, not a serialisation detail — and with the ORM
  configured to forbid lazy loading, it blows up at runtime during serialisation.
- **Pagination Envelopes:** reuse the pagination library's envelope as a named subclass
  (`fastapi-endpoints.md` §1).

## 6. Configuration with `pydantic-settings`

- **Typed, Cached Settings:** Configuration lives in a `BaseSettings` with
  `model_config = SettingsConfigDict(env_file=..., env_prefix=..., frozen=True)`. Load it once through a
  plain `@lru_cache` function and inject it with an `async def get_settings()` dependency that returns that
  cached instance (`fastapi-endpoints.md` §10); never `@lru_cache` on the `async def` itself, which caches the
  coroutine, not the settings.
- **Secrets as `SecretStr`:** passwords and tokens are typed as `SecretStr` so they never appear in logs or
  `repr`; read them only with `.get_secret_value()` at the point of use. A URL type such as `PostgresDsn`
  does **not** hide its password: keep the database password as its own `SecretStr` and compose the URL
  where the engine is built (`multi-tenant.md` §4).
- **Fail Fast:** The app must fail at startup if a required variable is missing; never use silent defaults
  for production secrets. The same applies to the tenant directory: invalid or duplicated tenant entries
  stop startup (`multi-tenant.md` §1).
