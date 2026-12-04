---
paths:
  - "**/*.py"
---

# Who holds the session — wiring between layers

The database session is a resource with a single owner. Spreading it across layers is the most common
way to dissolve the boundary between domain and infrastructure without any import giving it away.

## 1. Only one layer holds the session

The repository is the only layer that keeps it:

- **Repository**: receives it through its constructor (`__init__(self, session: AsyncSession)`) and uses
  it to build and execute every query, pagination included. It never creates, opens or closes the
  session, and it returns DTOs, never ORM entities (`sqlalchemy-orm.md` §5).
- **Service**: **SHALL NOT** declare or receive a session-typed parameter in its constructor, under any
  circumstance, nor with an annotation that disguises it (`object`, `Any`). It receives the repository
  through constructor injection and delegates every database operation to it — pagination included. If a
  service method needs to paginate, the corresponding method lives in the repository
  (`repository.list_x(...)`).
- **Composition**: builds the controller → service → repository chain and is the only place that resolves
  the session dependency. That session is passed **exactly once**, only when building the repository. It
  is never also passed to the service.
- **The session provider** (the `yield` dependency that creates it) owns the transaction boundary: it
  commits if the handler returned, rolls back if it raised, and re-raises the exception so the error
  layer sees it. It is the only layer that commits, so it also translates a constraint violation raised by
  the commit itself (`sqlalchemy-orm.md` §4). It is also where the session is opened against the
  tenant's database (`multi-tenant.md` §4). **It is declared with `Depends(..., scope='function')`**
  (FastAPI ≥ 0.121): with the
  default (`request`) scope, FastAPI runs the code after `yield` *after* sending the response, so the
  client receives a 200 for a commit that has not happened yet — and that, if it fails, can no longer
  become a 500. A test walks the real routes and requires that scope at every point that resolves the
  session.

A module has up to **two composition roots**, and the session rule applies equally to both:

- **The controller factory**, which the routing layer resolves to serve a request. It builds the whole
  chain and lives next to the controller.
- **The providers the module exposes to other modules**, each building an already-wired collaborator —
  usually its service — so that another module's composition root receives it by injection instead of
  reaching into its repository. They live in a file separate from the controller, because the consumer
  must be able to import them without dragging in the owner's HTTP layer or closing an import cycle with
  it.

Having two does not relax anything: each resolves the session on its own and each hands it **only** to
the repository it builds. Two roots are two places to check the same thing, not a place where the rule
does not apply.

## 2. Why the split is non-negotiable

- **A single commit point.** If two layers hold the session, two layers can commit, and the use case's
  transaction boundary stops existing. Having the session provider commit when the request closes makes
  this rule mechanical: no lower layer has a reason to call `commit()`, because its unit of work is
  published automatically when the request finishes successfully.
- **The service stays testable without a database.** A service that only knows the repository is tested
  with a test double; one that accepts a session drags a real engine or an ORM mock into every unit test.
- **Extracting the module stays mechanical.** Business logic does not reference infrastructure, so it
  moves without being rewritten. And the providers a module exposes to others are the inventory of what
  would have to be replaced with a remote call: in one file they are read at once; spread across
  controllers they have to be hunted down.

## 3. Linters cannot see this — verify it by hand

An import analyser checks import paths, not which objects a constructor receives: passing the session
twice changes no import and passes the gate green. Two complementary defences:

- **Forbid by import what reveals the intent.** If the service cannot import the ORM package or the
  pagination helper, it cannot type a session or paginate on its own. This covers most cases.
- **Assert on the constructor signature in a test.** It is the only thing that catches the unannotated
  variant. A test that discovers the classes from the filesystem covers new modules without being edited.

If you touch a composition root or a service or repository constructor, review it manually in addition to
checking the gate.
