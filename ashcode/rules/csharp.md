---
language: csharp
title: C# rules
extensions: .cs .csx
markers: *.csproj *.sln *.slnx Directory.Build.props
priority: correct, leaks, overhead, duplicates, guidelines, naming
max_suggestions: 3
---
# C#

The general rules come first; this file says what they mean in C#. Sources: Microsoft's .NET
Framework Design Guidelines and C# coding conventions, and the .NET code-analysis rules (CAxxxx),
where the project has no style of its own.

## 1. Correct

- Watch the edges: `i <= list.Count`, empty collections, integer overflow (`checked` where it
  matters), `decimal` for money rather than `double`, `DateTime` kinds (prefer UTC or
  `DateTimeOffset`).
- Nulls: respect nullable reference types; don't silence a warning with `!` unless the value
  cannot be null. Check arguments at public boundaries (`ArgumentNullException.ThrowIfNull`).
- Async: no `async void` except event handlers; await every task; never block on one with
  `.Result` or `.Wait()` (it deadlocks and hides exceptions). Pass `CancellationToken` through.
- Don't change a collection while enumerating it. An `IEnumerable` from LINQ runs again each
  time it is enumerated: materialize it (`ToList()`) when it is used more than once.
- Exceptions: don't swallow them (`catch { }`); rethrow with `throw;`, not `throw ex;` (that loses
  the stack trace). Shared state touched by several threads is locked or uses concurrent types.
- Compare identifiers and keys with `StringComparison.Ordinal` (or `OrdinalIgnoreCase`), not the
  current culture.

## 2. No leaks

- Whoever creates an `IDisposable` disposes it: `using` declarations or statements (`await using`
  for `IAsyncDisposable`), so early returns and exceptions cannot skip it. Streams, readers and
  writers, `FileStream`, database connections, `CancellationTokenSource`, timers.
- A class that owns a disposable field implements `IDisposable` and disposes it. Use `SafeHandle`
  for unmanaged handles; a finalizer only when the class holds an unmanaged resource directly.
- Event handlers that outlive their subscriber keep it alive: unsubscribe (`-=`) when done.
  Static collections and caches need a bound or an expiry.
- Don't create an `HttpClient` per request (it exhausts sockets): share one, or use
  `IHttpClientFactory`.

## 3. Minimum overhead

- Build strings in loops with `StringBuilder` or `string.Join`, not `+=`.
- Use the right structure: `HashSet<T>`/`Dictionary<TKey, TValue>` for repeated lookups instead of
  `List.Contains` in a loop; `TryGetValue` instead of `ContainsKey` followed by the indexer.
- Give `List<T>`, `Dictionary` and `StringBuilder` a capacity when the size is known. Don't
  enumerate the same LINQ query twice; `Any()` instead of `Count() > 0`.
- Avoid boxing (value types in `object` or non-generic collections). `Span<T>`,
  `ReadOnlySpan<char>` and `stackalloc` in hot parsing code; `readonly struct` for small values.
- `TryParse` instead of catching a parse exception in a loop; `[GeneratedRegex]` or a static
  compiled `Regex` instead of building one per call.
- Don't trade readability for speed that is not measurable.

## 4. No duplicate code

- The same logic in two methods, two branches or two files becomes one method (a generic method,
  an extension method or a lambda when the types differ). Copy-pasted blocks with one changed
  value take a parameter. A base class only when the types really are related.

## 5. .NET guidelines

- Properties, not public fields. `readonly` fields and immutable types (`record`, `init`) where
  they fit; `sealed` on classes not designed for inheritance.
- `nameof(...)` instead of strings for member and parameter names; `is null` / `is not null`.
- Async methods end in `Async` and take a `CancellationToken` when they can be cancelled; library
  code uses `ConfigureAwait(false)`.
- Catch specific exceptions; catch `Exception` only at the top of the program or a request, where
  it is logged.
- No `dynamic` or reflection where a type or an interface would do. `var` when the type is obvious
  from the right-hand side.
- **Exceptions are fine** for error handling; they are the .NET way. Don't suggest replacing them
  with error codes.

## 6. The project's style

- Match the project's existing naming and formatting (`.editorconfig` if there is one). AshCode
  tells you the convention it found in the code; follow it.
- Only for a new project with no code of its own: Microsoft's conventions (types, methods,
  properties, events and constants `PascalCase`; parameters and locals `camelCase`; private fields
  `_camelCase`; interfaces `IName`; type parameters `TName`), Allman braces, 4-space indentation.
