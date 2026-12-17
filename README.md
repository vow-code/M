# Vow v0

A small experimental language: code states its promises and its side effects.

    python3 vow.py bank.vow          # run the example
    python3 vow.py bank.vow --json   # errors as JSON, for tools and AI
    python3 -m unittest test_vow     # tests

The last line of bank.vow breaks a rule on purpose, so it ends with a contract error.

## What works
- `fn`, `type`, `let`, `var`, `if`/`else`, `while`, `return`; Int, Str, Bool, records, `List[T]`
- `for x in list`, `len`, `range`; lists never change in place, `+` makes a new one
- `requires`, `ensures`, `old()`, `result` (checked while the program runs)
- `uses` effects (checked before the program runs). Built-ins: `print` (Console), `db_save` (Database, simulated)
- `mut`: a function can change a record only through a `mut` parameter (direct writes are rejected before running, writes through another name while running)
- Static types: type and name errors are reported before anything runs
- No null values

## Not yet
- No rollback when `ensures` fails; the program just stops
- No modules, concurrency or compiler
