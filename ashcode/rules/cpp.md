---
language: cpp
title: C++ rules
extensions: .cpp .cc .cxx .c++ .hpp .hh .hxx .h .ipp .ixx .cppm
markers: CMakeLists.txt
priority: correct, leaks, overhead, duplicates, guidelines, naming
max_suggestions: 3
---
# C++

The general rules come first; this file says what they mean in C++. Sources: the C++ Core
Guidelines, then Google's and LLVM's style guides where the project has no style of its own.

## 1. Correct

- Watch the edges: `i <= v.size()`, signed/unsigned comparisons, integer overflow, empty
  containers, iterators used after the container changed, dangling references to temporaries.
- No undefined behaviour: uninitialized variables, out-of-bounds access, use after move or free,
  data races on shared state.

## 2. No leaks

- Every resource has one owner: RAII types, containers, `std::unique_ptr` (or `std::shared_ptr`
  when ownership really is shared). No naked `new`/`delete`, `malloc`/`free` or owning raw pointers.
- Files, locks and handles are released by destructors (`std::fstream`, `std::lock_guard`,
  `std::scoped_lock`), so early returns and exceptions cannot skip the release.
- A class that owns a resource follows the rule of zero (let members own it) or, if it must
  manage it itself, the rule of five. A base class used polymorphically has a virtual destructor.

## 3. Minimum overhead

- Pass large types by `const&` (or by value and `std::move` when the function keeps a copy).
  Loop over containers by `const auto&`, not by value.
- `reserve()` when the size is known; no copies of containers or strings in hot loops; no
  repeated lookups of the same key; `std::move` what is not used again.
- Use the right structure: `std::unordered_set`/`unordered_map` for repeated membership tests
  instead of searching a vector in a loop; `std::sort` + binary search for a static list.
- `std::string_view` and `std::span` for read-only views; no `std::endl` in loops (use `'\n'`).
- Don't trade readability for speed that is not measurable.

## 4. No duplicate code

- The same logic in two functions, two branches or two files becomes one function (a template or
  a lambda when the types differ). Copy-pasted blocks with one changed value take a parameter.

## 5. C++ Core Guidelines

- `nullptr`, not `NULL` or `0`. `override` on overriding functions, `final` where meant.
- C++ casts (`static_cast` …), never C-style casts. `const` and `constexpr` wherever they fit.
- `enum class` over plain enums. Initialize every variable where it is declared.
- Keep functions short and single-purpose; prefer algorithms (`std::find_if`, `std::accumulate`)
  to hand-written loops when they say the intent more clearly.
- **Exceptions are fine** for error handling. Don't suggest replacing them with error codes.

## 6. The project's style

- Match the project's existing naming (types, functions, variables, members, constants) and its
  formatting (braces, indentation, `.clang-format` if there is one). AshCode tells you the
  convention it found in the code; follow it.
- Only for a new project with no code of its own: Google's naming (types and functions
  `CamelCase`, variables `snake_case`, members `snake_case_`, constants `kCamelCase`) and the
  formatting Google and LLVM share (2-space indentation, lines under 80 columns).
