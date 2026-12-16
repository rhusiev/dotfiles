---
name: rust
description: Write and review Rust APIs, implementations, unsafe code and asynchronous tasks
---

# Rust

## Make the contract visible

Parse once into a type that enforces the facts. Use newtypes, typestate or `NonNull` when they rule out misuse. Small data structs can just name fields. Avoid forwarding wrappers, gratuitous `Deref` and one-use trait machinery. Use standard conversions, formatting and derives where they fit

Give distinct outcomes and meaningful absence named variants. Extract a payload when callers need it alone. Prefer additive APIs and features. Keep existing configurations working, including allocator-free and `no_std` builds. Flag semver breaks with migration steps

Read names at the use site. Reconsider prefixes after a move, including fields and glob re-exports. Use module hierarchy for shared prefixes. Follow local suffixes and `as_` versus `to_`. Explain surprising choices early. Group inherent methods. Mutating one argument suggests `&mut self`. Prefer an associated constructor to a local closure. Free functions fit foreign types. Keep callbacks, reused captures and fixture builders local

## Flow

Use `?`, `let ... else`, short iterator chains and literals where clear. Prefer `if` for compound conditions. Bind complex inputs before matching. Label ambiguous loop exits. A guarded `match` can show policy in priority order. Nested matches fit state tables. Explain non-obvious arms. Separate deciding from doing with an action enum when they have different owners

Use `break value` for a loop result. Scope temporaries, imports, constants and local items narrowly. A local `async` block can collect errors for one cleanup path. Explain a helper extracted solely to scope `?`

Bind independent expressions separately. Related branch results, immediately destructured private pairs and joined `(key, result)` pairs can stay tuples. Prefer named data for stored values. Destructure exhaustively where new fields require a choice, explicitly ignoring known exceptions. Explain why. Use a catch-all only if all future variants belong there

## Failure

Give library callers structured, compatible error types implementing standard traits. Preserve sources. Wrap transparently for a unique origin. Distinguish operations when causes overlap. Print the chain once. Pass owned strings without another copy. Reserve display-only errors for final user output. Use the project's structured logging format

Justify every panic, `expect` and `unwrap` with the invariant that excludes failure. Offer a documented non-panicking alternative where useful. Document all public `None`, error and panic conditions, safety, cancellation, platform and interrupt constraints as applicable. Keep examples minimal and runnable

## Soundness and concurrency

Block any safe path to undefined behavior, even without a current caller. Report uncertainty. Encapsulate unsafe operations narrowly. A safe function cannot dereference an arbitrary unvalidated pointer. State unsafe function and trait obligations and consequences under `# Safety`. Each `// SAFETY:` proves each obligation here, naming where the code establishes and protects it

Trace cancellation through callers at every await. Document what a drop can leave done. Check races, selects and timeouts for lost progress and retained futures nobody polls. Justify each scarce resource or lock across an await in place. State executor, `Send`, blocking offload, timer and scheduling assumptions

Prefer messages or one indivisible state over coordinated writes. For every atomic ordering explain the happens-before edge and observer, or why no edge is needed. Run available interleaving, memory model and unsafe checks. Inspection alone cannot settle a race. State the unchecked risk

Use LSP diagnostics after edits, otherwise `cargo clippy`. Check macro and string wrapping by hand where rustfmt skips it, normally at 80 columns
