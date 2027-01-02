---
language: general
title: General rules
---
# How code should be

These rules apply in every language. A language's own rules file adds to them.

When rules conflict, the first one wins:

1. **Correct.** The code does what it is meant to do, including at the edges: empty input, the
   last element, errors from files, the network and the user.
2. **No leaks.** Every resource (memory, files, sockets, locks, threads) has one clear owner that
   releases it, on every path, errors included.
3. **Minimum overhead.** No needless copies, allocations, conversions or repeated work. Prefer
   the better algorithm or data structure when the gain is real and measurable, not in theory.
   Speed comes before the style rules below.
4. **No duplicate code.** Logic that appears twice lives in one place. Two copies drift apart
   and a fix in one is missed in the other.
5. **The language's guidelines** (in its own rules file).
6. **The project's own style.** Match the naming and formatting the project already uses,
   even where a style guide says otherwise. Only a new project with no code of its own takes
   the defaults in the language's rules file.

## When to speak up

- Suggest a change only when it clearly matters under these rules. Code that works and follows
  them is left alone: no restyling, no "consider" comments, no personal taste.
- Once you understand what the code is for, a simpler or faster way to do the same thing is
  worth saying, with the concrete gain (O(n²) → O(n), one allocation instead of n).
- Each suggestion gives the concrete problem, why it matters here, and the exact change.
- No suggestion at all is a good answer when nothing matters.
