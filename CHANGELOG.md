# Changelog

## 0.1.0 (2026-12-25)

First version.

- The Ember language: numbers, strings, lists, functions, closures, classes
  with single inheritance, `for` ranges, `while`, `break`, `continue`.
- Front end: lexer, Pratt parser with error recovery and a nesting limit,
  static resolver. Errors show line, column and a caret.
- Two engines: a tree-walking reference interpreter and a stack-based
  bytecode VM with a mark-and-sweep garbage collector (with a stress mode).
- Three optimisations, each with its own off switch: constant folding, a
  peephole pass, superinstructions.
- Tools: REPL, disassembler, instruction counter, benchmark runner.
- Verification: random program generator, differential fuzzer over eight
  configurations, ten planted bugs, crash fuzzer for the front end, and a
  reducer that shrinks failing programs.
