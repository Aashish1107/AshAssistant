"""Ash-Check's error catalog: a code, a plain title, the cause and the fix for common problems.

C++: C01xx names, C02xx syntax, C03xx types and calls, L04xx linking, B05xx CMake,
R06xx running programs, W07xx warnings. C#: S01xx-S06xx (catalog_cs.py).
`ashcode explain C0201` (or S0101) prints the long text.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .model import Diagnostic


@dataclass
class Entry:
    code: str
    pattern: str
    title: str
    why: str
    help: str
    explain: str = ""
    kinds: tuple = ("compile",)
    flags: tuple = ()
    rule: str = "correct"
    fix: str = ""
    syntax: bool = False
    needs: tuple = ()                 # derived values that must exist (e.g. "header", "suggest")
    context: str = ""                 # regex that must match the diagnostic's context too
    regex: Optional["re.Pattern[str]"] = field(default=None, repr=False)
    lang: str = "cpp"                 # the language pack the entry belongs to (cpp, csharp)


E = Entry
CATALOG: List[Entry] = [
    # ---- names and declarations ------------------------------------------------------
    E("C0101", r"'(?P<name>[\w:~]+)' (?:is not a member of '(?P<ns>[\w:]+)'|was not declared in this scope|"
               r"has not been declared)",
      "`{qual}` needs #include {header}",
      "{header} declares `{qual}`, and this file does not include it, so the name is unknown here.",
      "add `#include {header}` near the top of {file}",
      "The compiler only knows names that were declared earlier in the same file, directly or through an "
      "#include. Standard-library names live in headers: std::vector in <vector>, std::string in <string>, "
      "std::cout in <iostream>, std::sort in <algorithm>. Relying on another header to pull one in by accident "
      "works on one compiler and breaks on the next, so include what you use.\n\nExample:\n"
      "    #include <vector>          // add this\n    std::vector<int> prices;",
      needs=("header",), fix="include"),
    E("C0102", r"'(?P<name>[\w:~]+)' (?:is not a member of '(?P<ns>[\w:]+)'|was not declared in this scope|"
               r"has not been declared).*did you mean '(?P<suggest>[\w:~]+)'",
      "`{name}` is not declared; did you mean `{suggest}`?",
      "Nothing called `{name}` is visible here, but `{suggest}` is, and the names differ by a letter or two.",
      "rename `{name}` to `{suggest}`",
      "A typo in a name gives this error. GCC compares the unknown name with the names it does know and "
      "suggests the closest one. Check that the suggestion is what you meant: a close name can also be a "
      "different variable.",
      fix="rename"),
    E("C0103", r"'(?P<name>[\w:~]+)' was not declared in this scope",
      "`{name}` is not declared here",
      "It is used before its declaration, declared inside another block or function, or misspelled.",
      "declare `{name}` before this line (in a scope that reaches it), or include the header that declares it",
      "C++ reads a file from top to bottom, and a name exists only from its declaration to the end of the "
      "enclosing block ({ }). A variable declared inside an if or a loop is gone after it. Functions must be "
      "declared (a prototype is enough) before they are called."),
    E("C0104", r"'(?P<name>[\w:~]+)' is not a member of '(?P<ns>[\w:]+)'",
      "`{ns}` has no member called `{name}`",
      "Either the name is misspelled or the header that declares `{ns}::{name}` is not included.",
      "check the spelling, and include the header that declares it",
      "Names inside a namespace or class are looked up only there. If `{ns}::{name}` really exists, its header "
      "is missing; otherwise the name is wrong."),
    E("C0105", r"'(?P<name>[\w:<>]+)' does not name a type",
      "`{name}` is not a known type here",
      "The type is misspelled, declared later in the file, missing its namespace (std::), or its header is "
      "not included.",
      "include the header that defines `{name}`, add the namespace, or move the type above this line",
      "Wherever C++ expects a type (a declaration, a parameter, a return type), the name has to be a known type "
      "at that point. A common cause is two headers including each other: one of them sees the other only half "
      "declared. A forward declaration (class X;) breaks such cycles."),
    E("C0106", r"redefinition of '(?P<name>.+?)'",
      "`{name}` is defined twice",
      "The same definition appears twice in one .cpp file, usually because a header is included twice and "
      "has no include guard.",
      "keep one definition; put `#pragma once` at the top of the header",
      "Each .cpp file (with all its includes) may define a function, class or variable only once. Headers "
      "protect against being included twice with #pragma once or an #ifndef include guard."),
    E("C0108", r"'(?P<cls>.+?)' has no member named '(?P<name>\w+)'(?:; did you mean '(?P<suggest>\w+)'\?)?",
      "`{cls}` has no member `{name}`",
      "The class does not declare `{name}`{suggest_hint}.",
      "check the member's name, or add it to the class",
      "Members are looked up in the class and its bases. If the object is a pointer, use -> instead of ."),
    E("C0109", r"'(?P<name>.+?)' is private within this context",
      "`{name}` is private",
      "Only the class's own members and friends can use private members.",
      "use a public member function, or make it public if outside code should use it",
      "Keep data private and expose what callers need through member functions (Core Guidelines C.9)."),
    E("C0110", r"invalid use of incomplete type '(?P<type>.+?)'",
      "`{type}` is only forward-declared here",
      "A forward declaration (class X;) says the type exists, but using its members or size needs the full "
      "definition.",
      "include the header that defines `{type}` in this .cpp file",
      "Forward declarations are good in headers (fewer includes, faster builds), but the .cpp that uses the "
      "type's members must include its full definition."),
    # ---- syntax ----------------------------------------------------------------------
    E("C0201", r"expected (?:'[^']+'(?:,? or |, )?)*';'(?:(?:,? or |, )'[^']+')* before '(?P<next>[^']+)'",
      "missing `;` at the end of line {prev_line}",
      "The statement on line {prev_line} is not finished, so the compiler reads on and stops at `{next}` "
      "on line {line}.",
      "add `;` at the end of line {prev_line}",
      "Every statement and every class/struct definition ends with ;. The error points at where the compiler "
      "noticed (the next token), which is usually the line after the one missing the semicolon.",
      syntax=True, fix="semicolon"),
    E("C0202", r"expected '}' at end of input",
      "a `{` is never closed",
      "The file ended while a block, function or class was still open.",
      "add the missing `}`; the editor's brace matching shows which `{` has no partner",
      "An unclosed brace makes everything after it part of the wrong block, so errors can appear far from "
      "the real cause.",
      syntax=True),
    E("C0203", r"expected primary-expression before '(?P<tok>[^']+)'",
      "`{tok}` cannot appear here",
      "Usually a follow-on error from an earlier mistake on this line, a missing operand, or a type name used "
      "where a value is expected.",
      "fix the earlier error on this line first; otherwise check for a missing value or operator",
      "A primary expression is a value: a name, a literal, a call. The compiler found something else.",
      syntax=True),
    E("C0204", r"expected (?:unqualified-id|initializer|declaration) before '(?P<tok>[^']+)'",
      "unexpected `{tok}`",
      "Something before `{tok}` is incomplete: often a missing `;` after a class definition or a stray "
      "character.",
      "look at the line above for a missing `;` or `}`",
      "", syntax=True),
    E("C0205", r"stray '(?P<ch>.+?)' in program",
      "stray character `{ch}` in the code",
      "Often a smart quote or invisible character pasted from a web page or document.",
      "retype the line by hand, using plain quotes",
      "", syntax=True),
    E("C0206", r"expected '(?P<tok>[)\]>}])' before '(?P<next>[^']+)'",
      "missing `{tok}` before `{next}`",
      "A bracket opened earlier on this line or the line above is not closed.",
      "add the missing `{tok}`",
      "", syntax=True),
    # ---- types and calls -------------------------------------------------------------
    E("C0301", r"no matching function for call to '(?P<call>(?P<fname>[\w:~<>]+)\((?P<args>.*)\))'",
      "no overload of `{fname}` accepts ({args})",
      "{candidates_why}",
      "convert the argument to a type a candidate accepts, or add an overload that takes ({args})",
      "The compiler lists every function with that name (the candidates) and why each does not fit. Read the "
      "first 'no known conversion for argument N' note: it names the argument and the type that was expected."),
    E("C0302", r"invalid conversion from '(?P<from>.+?)' to '(?P<to>.+?)'",
      "`{from}` does not convert to `{to}` implicitly",
      "C++ refuses this conversion without an explicit cast because it can lose information or constness.",
      "change the variable's type, or convert explicitly if you are sure (static_cast)",
      "Implicit conversions that drop const or turn pointers into integers are errors. Prefer fixing the types "
      "over casting."),
    E("C0303", r"cannot convert '(?P<from>.+?)' to '(?P<to>.+?)'",
      "`{from}` cannot become `{to}`",
      "There is no conversion between these types.",
      "pass a value of type `{to}`, or convert it explicitly",
      ""),
    E("C0304", r"passing '(?P<type>.+?)' as 'this' argument discards qualifiers",
      "calling a non-const member function on `{type}`",
      "`{member}` is not marked const, so C++ assumes it may change the object and refuses to call it through "
      "a const reference or pointer.",
      "if `{member}` does not modify the object, mark it const",
      "Member functions that only read should be declared const (Core Guidelines Con.2). Then they can be "
      "called on const objects and const references.\n\nExample:\n    int total() const { return total_; }",
      fix="const_member"),
    E("C0305", r"use of deleted function '(?P<fn>std::unique_ptr<.*>::unique_ptr\(const std::unique_ptr<.*>&\).*)'",
      "a std::unique_ptr cannot be copied",
      "A unique_ptr is the only owner of its object; a copy would make two owners, so the copy constructor is "
      "deleted.",
      "move it with std::move(...) if ownership should pass on, or pass a reference for non-owning use",
      "Containers copy what you push_back unless you move it. After std::move(p), p is empty.",
      fix="move_unique"),
    E("C0306", r"use of deleted function '(?P<fn>.+?)'",
      "`{fn_short}` is deleted",
      "This operation is disabled (= delete) for the type, often because the type cannot be copied.",
      "move the object instead of copying it, or use a reference",
      ""),
    E("C0307", r"no match for 'operator-' \(operand types are '.*_List_iterator.*'",
      "std::sort needs random-access iterators, which std::list does not have",
      "std::sort jumps around the range (it computes last - first), and list iterators can only step one by "
      "one.",
      "call the list's own sort: `{container}.sort()`, or keep the values in a std::vector",
      "Algorithms state which iterators they need. std::sort needs random access (vector, deque, arrays). "
      "std::list provides its own member sort().", fix="list_sort"),
    E("C0308", r"no match for 'operator(?P<op>[^']+)' \(operand types are '(?P<a>.+?)' and '(?P<b>.+?)'\)",
      "no `operator{op}` for `{a}` and `{b}`",
      "Neither type defines `{op}` for this combination.",
      "convert one side, or define `operator{op}` for these types",
      ""),
    E("C0309", r"lvalue required as left operand of assignment",
      "assigning to something that cannot be assigned",
      "The left side of = is a value, not a variable. In a condition this is often = written for ==.",
      "use == to compare; = assigns",
      ""),
    E("C0310", r"cannot bind non-const lvalue reference of type '(?P<ref>.+?)' to an rvalue of type '(?P<val>.+?)'",
      "a temporary cannot bind to a non-const reference",
      "The function takes `{ref}` and may change it, but the argument is a temporary value that disappears "
      "right after the call.",
      "take the parameter as const (const T&) if it is not modified, or pass a named variable",
      ""),
    E("C0311", r"narrowing conversion of '(?P<expr>.+?)' from '(?P<from>.+?)' to '(?P<to>.+?)'",
      "`{from}` to `{to}` loses information in {{}} initialization",
      "Brace initialization forbids conversions that can lose data.",
      "use a `{to}` value, or convert explicitly with static_cast<{to}>(...)",
      ""),
    E("C0312", r"too (?P<which>many|few) arguments to function '(?P<fn>.+?)'",
      "too {which} arguments for `{fn}`",
      "The call does not match the number of parameters.",
      "check the function's declaration",
      ""),
    E("C0313", r"invalid operands of types '(?P<a>.+?)' and '(?P<b>.+?)' to binary 'operator(?P<op>.+?)'",
      "`{op}` does not work on `{a}` and `{b}`",
      "For example two string literals cannot be added; they are arrays, not std::string.",
      "make one side a std::string (std::string(\"a\") + \"b\"), or use a suitable type",
      ""),
    E("C0314", r"return-statement with (?:no value|a value), in function returning '(?P<type>.+?)'",
      "the return does not match the function's return type `{type}`",
      "The function is declared to return `{type}`.",
      "return a `{type}` value, or change the declared return type",
      ""),
    # ---- linking ---------------------------------------------------------------------
    E("L0401", r"undefined reference to `(?P<sym>WinMain|main|wmain|WinMain@16)'",
      "the program has no `{sym}` function",
      "{main_why}",
      "{main_help}",
      "Every program needs exactly one entry point. A console program starts in main(). If the build is set "
      "up as a Windows GUI program (-mwindows, or WIN32 in add_executable), the linker looks for WinMain instead.",
      kinds=("link",)),
    E("L0402", r"undefined reference to `(?P<sym>.+?)'",
      "`{sym}` is used but never defined",
      "{undefined_why}",
      "{undefined_help}",
      "The compiler accepts a call when it has seen a declaration. The linker then needs the definition (the "
      "body) in one of the object files or libraries it links. It is missing when the body was never written, "
      "its .cpp file is not part of the target (add_executable), the signature differs slightly between "
      "declaration and definition (int vs long, const, namespace), or a library was not linked "
      "(target_link_libraries).", kinds=("link",), fix="undefined"),
    E("L0403", r"multiple definition of `(?P<sym>.+?)'",
      "`{sym}` is defined in more than one .cpp file",
      "{multiple_why}",
      "mark it `inline` in the header, or move the body into one .cpp and keep only the declaration in the header",
      "Each function or global variable may be defined once in the whole program (the one-definition rule). "
      "A body written in a header is compiled into every .cpp that includes the header. Functions defined in "
      "headers must be inline (or templates, or class members defined in the class).",
      kinds=("link",), fix="inline_header"),
    E("L0404", r"cannot find (?P<lib>-l\S+|\S+)",
      "the linker cannot find `{lib}`",
      "The library is not installed, or its folder is not on the linker's search path.",
      "install it (MSYS2: pacman -S <package>), then link it through CMake: "
      "find_package(...) and target_link_libraries(...)",
      "", kinds=("link",)),
    # ---- cmake -----------------------------------------------------------------------
    E("B0501", r"(?:Could not find a package configuration file provided by|By not providing) "
               r"\"(?:Find)?(?P<pkg>[\w.+-]+?)(?:\.cmake)?\"",
      "CMake cannot find the package `{pkg}`",
      "find_package({pkg}) found neither a Find{pkg}.cmake module nor a {pkg}Config.cmake file.",
      "install it (with MSYS2 the package is usually mingw-w64-ucrt-x86_64-{pkg_lower}; `pacman -Ss "
      "{pkg_lower}` shows the exact name), or tell CMake where it is with -DCMAKE_PREFIX_PATH=<install folder>",
      "find_package looks in standard places and in CMAKE_PREFIX_PATH. With MSYS2, packages installed in the "
      "UCRT64 environment are found when CMake runs from the UCRT64 shell or uses that environment's cmake.",
      kinds=("build",)),
    E("B0502", r"Cannot find source file:\s*(?P<src>\S+)",
      "CMakeLists.txt lists `{src}`, which does not exist",
      "A source path in add_executable or add_library is wrong or the file was moved.",
      "fix the path in CMakeLists.txt (paths are relative to that CMakeLists.txt)",
      "", kinds=("build",)),
    E("B0503", r"Unknown CMake command \"(?P<cmd>\w+)\"",
      "CMake does not know the command `{cmd}`",
      "The command is misspelled, or it comes from a module that was not include()d.",
      "check the spelling, or include the module that provides it",
      "", kinds=("build",)),
    E("B0504", r"No CMAKE_CXX_COMPILER could be found|CMAKE_CXX_COMPILER not set",
      "CMake cannot find your C++ compiler",
      "g++ is not on PATH for this shell, or CMake picked a generator for another compiler.",
      "run CMake from the MSYS2 UCRT64 shell (or add C:\\msys64\\ucrt64\\bin to PATH) and use "
      "-G \"Ninja\" or -G \"MinGW Makefiles\"",
      "", kinds=("build",)),
    E("B0505", r"does not appear to contain CMakeLists\.txt",
      "there is no CMakeLists.txt in that folder",
      "cmake -S must point at the folder that holds the project's top CMakeLists.txt.",
      "run cmake -S <project folder> -B build",
      "", kinds=("build",)),
    E("B0599", r".", "CMake stopped with an error", "{message}", "read the message above; fix the CMakeLists.txt "
      "line it names", "", kinds=("build",)),
    # ---- running programs ------------------------------------------------------------
    E("R0601", r"the program crashed: (?:segmentation fault|access violation)",
      "the program touched memory it does not own ({reason})",
      "Typical causes: a null or dangling pointer, an index past the end of an array or vector, or using an "
      "object after delete.",
      "run it again through `ashcode check --leaks -- {program}`: it re-runs under Dr. Memory (Windows) or "
      "valgrind (Linux) and shows the exact line",
      "The operating system stopped the program because it read or wrote an address it does not own. Building "
      "with -g and running under a memory checker (or gdb) points to the line. Prefer containers and smart "
      "pointers over raw new/delete and pointer arithmetic.", kinds=("runtime",)),
    E("R0602", r"the program crashed: stack overflow",
      "the program ran out of stack (usually endless recursion)",
      "A function keeps calling itself without reaching its base case, or a very large local array lives on "
      "the stack.",
      "check the recursion's stopping condition; put large arrays in a std::vector",
      "", kinds=("runtime",)),
    E("R0603", r"uncaught exception (?P<exception>\S+?)(?:: (?P<what>.*))?$",
      "`{exception}` was thrown and never caught",
      "{exception_why}",
      "{exception_help}",
      "An exception that no try/catch handles ends the program through std::terminate. Catch it where you "
      "can do something useful (report, retry, skip), or fix the condition that throws it.",
      kinds=("runtime",)),
    E("R0604", r"assertion failed: (?P<cond>.+)",
      "the assertion `{cond}` failed",
      "The code assumed `{cond}` is always true at {file}:{line}, and it was not.",
      "find out how the program got here with `{cond}` false; the assert documents an assumption that broke",
      "", kinds=("runtime",)),
    E("R0605", r"arithmetic error|division by zero|integer-divide-by-zero",
      "division by zero",
      "An integer was divided by zero (or the remainder % was taken of zero).",
      "check the divisor before dividing",
      "", kinds=("runtime",)),
    E("R0606", r"heap-use-after-free|Invalid read|Invalid write|unaddressable access",
      "memory was used after it was freed (or outside what was allocated)",
      "A pointer still points to memory that was deleted or never belonged to it.",
      "don't keep raw pointers past delete; let std::unique_ptr or a container own the object so its lifetime "
      "is automatic",
      "", kinds=("runtime",)),
    E("R0607", r"(?:heap|stack|global)-buffer-overflow",
      "read or write past the end of an array",
      "An index went beyond the array's size.",
      "check loop bounds (< size, not <=); use .at(i) while debugging or a range-for loop",
      "", kinds=("runtime",)),
    E("R0608", r"attempting double-free|double free|Invalid free",
      "the same memory was freed twice",
      "Two owners deleted the same object, or a pointer was deleted twice.",
      "give each object exactly one owner (std::unique_ptr); never delete the same pointer twice",
      "", kinds=("runtime",)),
    E("R0609", r"signed integer overflow",
      "an `int` overflowed",
      "Signed overflow is undefined behavior: the result is not guaranteed (it usually wraps to a negative "
      "number).",
      "use a wider type (long long / std::int64_t) or check the range before the arithmetic",
      "", kinds=("runtime",)),
    E("R0610", r"leak of \d+ bytes|bytes in [\d,]+ blocks are (?:definitely|possibly) lost|^leak|possible leak",
      "memory allocated in `{function}` is never freed",
      "A `new` (or malloc) has no matching delete on some path, so the memory stays taken until the program "
      "ends.",
      "let an owner free it automatically: std::unique_ptr, std::vector or another container (RAII) instead "
      "of a raw new",
      "Leaks grow with every call. In modern C++, raw new/delete are rarely needed: containers and smart "
      "pointers free memory when they go out of scope (Core Guidelines R.11, R.20).",
      kinds=("runtime",), rule="leaks"),
    E("R0611", r"the program crashed: a DLL the program needs was not found",
      "a DLL the program needs is missing",
      "Programs built with MinGW GCC need libstdc++-6.dll, libgcc_s_seh-1.dll and libwinpthread-1.dll at run "
      "time.",
      "run it from the MSYS2 UCRT64 shell, add C:\\msys64\\ucrt64\\bin to PATH, or link with "
      "-static-libstdc++ -static-libgcc",
      "", kinds=("runtime",)),
    E("R0612", r"uninitiali[sz]ed|Conditional jump or move depends",
      "a value was read before it was set",
      "A variable was used before anything was assigned to it, so its value is garbage.",
      "initialize variables where they are declared (Core Guidelines ES.20)",
      "", kinds=("runtime",)),
    E("R0613", r"the program crashed: (?P<reason>.+)",
      "the program crashed ({reason})",
      "The operating system stopped the program.",
      "run it through `ashcode check --leaks -- {program}` to find the line",
      "", kinds=("runtime",)),
    # ---- warnings --------------------------------------------------------------------
    E("W0701", r"unused (?:variable|parameter) '(?P<name>\w+)'", "`{name}` is never used",
      "It is declared but nothing reads it: dead code, or a sign that something was forgotten.",
      "remove it, or mark it [[maybe_unused]] if it is kept on purpose", "",
      flags=("-Wunused-variable", "-Wunused-parameter", "-Wunused-but-set-variable"), rule="guidelines"),
    E("W0702", r"comparison of integer expressions of different signedness",
      "comparing a signed and an unsigned number",
      "Before comparing, the signed value is converted to unsigned; a negative number becomes huge and the "
      "comparison goes wrong.",
      "use std::size_t for indexes that are compared with .size(), or a range-for loop",
      "Container sizes are unsigned (std::size_t). An int index works until it is negative or the container is "
      "very large; matching the types removes the trap.", flags=("-Wsign-compare",), fix="size_t_index"),
    E("W0703", r"control reaches end of non-void function",
      "a path through the function returns no value",
      "When that path runs, the caller gets a garbage value: undefined behavior.",
      "return a value on every path (add the missing return, or an else branch)", "",
      flags=("-Wreturn-type",)),
    E("W0704", r"'(?P<name>[^']+)' (?:may be|is) used uninitialized",
      "`{name}` may be used before it gets a value",
      "On at least one path it is read before anything is assigned.",
      "initialize it where it is declared (Core Guidelines ES.20)", "",
      flags=("-Wmaybe-uninitialized", "-Wuninitialized")),
    E("W0705", r"deleting object of (?:polymorphic|abstract) class type '(?P<base>[^']+)' which has non-virtual "
               r"destructor|'(?P<base2>[^']+)' has virtual functions and accessible non-virtual destructor",
      "deleting through `{base}` without a virtual destructor",
      "Only `{base}`'s destructor runs; the derived class's destructor is skipped and whatever it owns leaks.",
      "give `{base}` a virtual destructor: `virtual ~{base}() = default;`",
      "A class meant to be used through base pointers needs a public virtual destructor (Core Guidelines "
      "C.35).", flags=("-Wdelete-non-virtual-dtor", "-Wnon-virtual-dtor"), rule="leaks", fix="virtual_dtor"),
    E("W0706", r"declaration of '(?P<name>\w+)' shadows",
      "`{name}` hides another variable with the same name",
      "Code below uses the inner one, which is easy to misread.",
      "rename one of them", "", flags=("-Wshadow",), rule="guidelines"),
    E("W0707", r"loop variable '(?P<name>\w+)'.*(?:copy|creates a copy)",
      "the loop copies every element",
      "Each iteration makes a copy of the element.",
      "use `const auto& {name}` (or `auto&` to modify)", "",
      flags=("-Wrange-loop-construct",), rule="overhead"),
    E("W0708", r"moving a local object in a return statement prevents copy elision|redundant move",
      "std::move here makes the return slower",
      "Returning a local by name already moves (or elides the copy entirely); std::move blocks elision.",
      "return the local variable without std::move", "",
      flags=("-Wpessimizing-move", "-Wredundant-move"), rule="overhead"),
    E("W0709", r"format '(?P<fmt>[^']+)' expects argument of type '(?P<want>[^']+)', but argument (?P<n>\d+) "
               r"has type '(?P<got>[^']+)'",
      "printf format `{fmt}` does not match argument {n} ({got})",
      "printf trusts the format string; a mismatch prints garbage or crashes.",
      "use the right format for `{got}`, or std::cout / std::format", "", flags=("-Wformat",)),
    E("W0710", r"will be initialized after",
      "members are initialized in declaration order, not in the order written",
      "The initializer list is in a different order from the member declarations.",
      "reorder the initializer list to match the declarations", "", flags=("-Wreorder",), rule="guidelines"),
    E("W0711", r"suggest parentheses around assignment used as truth value",
      "assignment inside a condition (did you mean ==?)",
      "`if (a = b)` assigns and then tests the result.",
      "use == to compare; if the assignment is intended, add parentheses", "", flags=("-Wparentheses",)),
    E("W0712", r"leak of|-Wanalyzer-malloc-leak|double-'free'|use after 'free'|use after 'delete'",
      "GCC's analyzer found a memory problem", "{message}", "let a smart pointer or container own the memory",
      "", flags=("-Wanalyzer-malloc-leak", "-Wanalyzer-double-free", "-Wanalyzer-use-after-free"), rule="leaks"),
]

from .catalog_cs import ENTRIES as _CS_ENTRIES  # noqa: E402  (C#: codes S01xx-S06xx)

CATALOG.extend(_CS_ENTRIES)
for _e in CATALOG:
    _e.regex = re.compile(_e.pattern)
BY_CODE = {e.code: e for e in CATALOG}


class _Safe(dict):
    def __missing__(self, key: str) -> str:
        return "…"


def _derived(d: Diagnostic, groups: Dict[str, Any]) -> Dict[str, Any]:
    v: Dict[str, Any] = dict(d.extra.get("derive") or {})       # values a language pack worked out
    v.update({k: (x or "") for k, x in groups.items() if x or k not in v})
    f, l, c = d.where
    v.update(file=f or "the file", line=l, message=d.message, program=d.extra.get("program", "<program>"))
    for note in d.notes:
        m = re.search(r"defined in header '(<[^']+>|\"[^\"]+\")'", note.message)
        if m:
            v["header"] = m.group(1)
        if "in call to" in note.message:
            m2 = re.search(r"in call to '(?:[\w:<>,\s\*&]+?\s)?(?:[\w:<>]+::)?(?P<member>\w+)\(", note.message)
            if m2:
                v["member"] = m2.group("member") + "()"
    if "member" not in v:
        v["member"] = "the member function"
    m = re.search(r"did you mean '([\w:~]+)'", d.message)
    if m:
        v["suggest"] = m.group(1)
    v["suggest_hint"] = f"; did you mean `{v['suggest']}`" if v.get("suggest") else ""
    name = v.get("name", "")
    v["qual"] = f"{v.get('ns')}::{name}" if v.get("ns") and "::" not in name else name
    v["prev_line"] = d.extra.get("prev_line", max(1, l - 1))
    fn = v.get("fn", "")
    v["fn_short"] = re.sub(r"<.*>", "<…>", fn)[:70]
    v["container"] = d.extra.get("container", "the list")
    v["pkg_lower"] = v.get("pkg", "").lower()
    v["reason"] = d.extra.get("signal_text") or d.message.replace("the program crashed: ", "")
    v["function"] = d.extra.get("function", "this function")
    # calls: summarize the candidates
    cands = [n for n in d.notes if n.message.startswith("candidate")]
    conv = next((n.message.strip() for n in d.notes if "no known conversion" in n.message), "")
    if cands:
        why = f"{len(cands)} candidate{'s' if len(cands) != 1 else ''} exist, and none accepts these arguments."
        m3 = re.search(r"no known conversion for argument (\d+) from '(.+?)'.*? to '(.+?)'", conv)
        if m3:
            why += f" Argument {m3.group(1)} is {m3.group(2)}, where {m3.group(3)} is expected."
        v["candidates_why"] = why
    else:
        v["candidates_why"] = "No function with that name takes these argument types."
    # runtime exceptions
    exc = v.get("exception", "")
    what = v.get("what", "")
    if "out_of_range" in exc:
        v["exception_why"] = f"An index was outside the container's size ({what})." if what else \
            "An index was outside the container's size."
        v["exception_help"] = "check the index against .size() before .at(i), or loop with a range-for"
    elif "bad_alloc" in exc:
        v["exception_why"] = "An allocation failed: the program asked for more memory than it could get."
        v["exception_help"] = "check sizes before allocating (a negative size converted to unsigned is huge)"
    elif "invalid_argument" in exc:
        v["exception_why"] = f"A function rejected its argument ({what})." if what else "A function rejected its argument."
        v["exception_help"] = "validate the input first (std::stoi throws this for text that is not a number)"
    else:
        v["exception_why"] = f"Nothing catches it{': ' + what if what else ''}."
        v["exception_help"] = "catch it where the program can recover, or prevent the condition that throws"
    sym = v.get("sym", "")
    v["main_why"] = ("The build looks for WinMain, which means it is set up as a Windows GUI program."
                     if "WinMain" in sym else "No .cpp file in the target defines int main().")
    v["main_help"] = ("remove -mwindows (or WIN32 in add_executable), or add a main() function"
                      if "WinMain" in sym else "add `int main() { ... }` to one of the target's .cpp files")
    v.setdefault("undefined_why", d.extra.get("undefined_why") or
                 "The compiler saw a declaration, but no object file or library linked into the program has "
                 "the definition.")
    v.setdefault("undefined_help", d.extra.get("undefined_help") or
                 "write the function's body, add its .cpp to add_executable, or link the library that provides it")
    v["undefined_why"] = d.extra.get("undefined_why") or v["undefined_why"]
    v["undefined_help"] = d.extra.get("undefined_help") or v["undefined_help"]
    v["multiple_why"] = d.extra.get("multiple_why") or ("A body written in a header is compiled into every .cpp "
                                                        "that includes it.")
    if "base" in v and not v["base"]:
        v["base"] = v.get("base2", "")
    return v


def match(d: Diagnostic) -> Optional[Entry]:
    """The catalog entry for a diagnostic; fills code, title, why, help and rule."""
    msg = d.message
    lang = d.extra.get("lang", "cpp")
    for e in CATALOG:
        if e.lang != lang:
            continue
        if d.kind not in e.kinds and not (d.kind == "lint" and "compile" in e.kinds):
            continue
        if e.flags and d.flag not in e.flags:
            continue
        if not e.flags and d.severity == "warning" and d.kind == "compile":
            continue
        m = e.regex.search(msg)
        if not m:
            continue
        values = _derived(d, m.groupdict())
        if any(not values.get(k) for k in e.needs):
            continue
        d.code = e.code
        d.title = e.title.format_map(_Safe(values))
        d.why = e.why.format_map(_Safe(values))
        d.help = e.help.format_map(_Safe(values))
        d.rule = d.rule or e.rule
        d.extra["values"] = values
        d.extra["syntax"] = e.syntax
        d.extra["fix_strategy"] = e.fix
        return e
    return None


def explain(code: str) -> Optional[str]:
    e = BY_CODE.get(code.upper())
    if not e:
        return None
    clean = lambda s: re.sub(r"\{(\w+)\}", lambda m: f"<{m.group(1)}>", s)   # noqa: E731
    text = [f"{e.code}: {clean(e.title)}", "", clean(e.why), "", "Fix: " + clean(e.help)]
    if e.explain:
        text += ["", e.explain]
    return "\n".join(text)
