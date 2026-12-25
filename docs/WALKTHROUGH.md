# Walkthrough

How emberlang works, file by file, in the order a program flows through it,
followed by likely interview questions with honest answers.

## The big picture

```
"print 1 + 2;"
    │  lexer.py       text   -> tokens
    │  parser.py      tokens -> syntax tree              (syntax.py)
    │  resolver.py    links every name to its declaration; static errors
    ├──────────────────────────────┐
    │  the fast path               │  the reference path
    │  fold.py       fold constants│  treewalk.py   walk the tree and do
    │  compiler.py   tree -> instrs│                what it says
    │  optimizer.py  peephole, fuse│
    │  bytecode.py   flatten       │
    │  vm.py         run bytecode  │
    │  heap.py       collect garbage
    ▼                              ▼
  output                        output      <- difftest.py: must be identical

errors.py     error types, every runtime message, the caret renderer
semantics.py  what + - * / % < == mean (used by the tree-walker and the folder)
opcodes.py    the instruction set            objects.py  what lives on the VM heap
disasm.py     bytecode -> readable listing   profile.py  count instructions executed
generator.py  random valid programs          faults.py   deliberate bugs, off by default
crashfuzz.py  garbage in, clean error out    reducer.py  shrink a failing program
bench.py      benchmark runner               benchmarks/ five programs + Python twins
runner.py     Session: glue for all of it    repl.py, cli.py   the user-facing parts
```

The most important design choice: **there are two complete implementations of
the language that share only the front end.** The tree-walker is short and
obvious. The VM is long and fast. Neither is trusted on its own; what is
trusted is that they agree on tens of thousands of random programs, with each
optimisation on and off and with the collector in stress mode.

## 1. `lexer.py`: text to tokens

`tokenize(source)` is one loop over the characters. It returns `Token(kind,
text, value, line, col)` objects and ends with an `eof` token.

* `kind` is the punctuation or keyword itself (`"("`, `"while"`), or `ident`,
  `int`, `float`, `string`.
* `1..5` must lex as `1`, `..`, `5`. So a `.` only makes a float when a digit
  follows it.
* Only ASCII letters and digits are allowed in names and numbers. Unicode is
  fine inside strings and comments.
* Strings cannot span lines; that turns "forgot the closing quote" into an
  error on the right line instead of swallowing the rest of the file.
* `\u{...}` escapes reject surrogates (U+D800 to U+DFFF). A surrogate cannot
  be written out as UTF-8, so allowing one would crash `print` later.
* Number literals longer than 300 characters are refused. Python itself
  refuses to convert very long digit strings, and that would otherwise surface
  as a traceback.
* Errors are collected (up to 20) and raised together as one `CompileError`.

## 2. `syntax.py`: the syntax tree

Small dataclasses: `Literal`, `Variable`, `Assign`, `Unary`, `Binary`,
`Logical`, `Call`, `Get`, `Set`, `Index`, `IndexSet`, `ListLiteral`, `This`,
`SuperCall`, `Lambda` for expressions; `Let`, `Print`, `Block`, `If`, `While`,
`ForRange`, `Break`, `Continue`, `Return`, `FnDecl`, `ClassDecl`, `ExprStmt`
for statements.

Every node has `line` and `col`: **the place a runtime error for that node is
reported.** For `a + b` it is the `+`; for a call it is the `(`; for `a.b` it
is `b`. Both engines read the position off the same node, which is the only
reason they can agree on error columns.

`Decl` is one declared variable. The resolver fills in the `decl` field of
every `Variable`, `Assign`, `Let` and so on.

## 3. `parser.py`: tokens to tree

Statements use recursive descent (`declaration`, `statement`,
`if_statement`, `block`, ...). Expressions use Pratt parsing in `binary`:

1. `prefix()` parses something that can start an expression: a literal, a
   name, `(`, `-x`, `[1, 2]`, `fn(...) {...}`, `this`, `super.m(...)`.
2. Then a loop looks at the next token. `_INFIX` gives its binding strength.
   If it is at least `min_strength`, the operator is consumed and the right
   side parsed with `strength + 1` (which makes operators left-associative).
   Calls `f(x)`, property access `a.b` and indexing `a[i]` are just the
   strongest "operators".

`expression()` sits above that and handles `=`, which groups to the right and
needs its left side to be a name, a property or an index.

Two details worth knowing:

* **Depth limit.** `enter()` counts nesting and stops at 100 with "this code is
  nested too deeply". A chain like `1 + 1 + 1 + ...` is parsed by a loop, but
  it still builds a deep tree, so each turn of the loop counts too. Without
  this, 5,000 open brackets end in Python's `RecursionError`.
* **Recovery.** A syntax error raises `_Abort`, the top-level loop calls
  `synchronize()` to skip to the next statement, and parsing continues, so
  one run can report several errors.

In REPL mode a final expression with no `;` becomes a `Print`, which is how
`ember> 1 + 2` prints `3`.

## 4. `resolver.py`: which `x` is this?

One pass over the tree before anything runs.

* `scopes` is a stack of `{name: Decl}`. `lookup` searches it from the inside
  out, then the global table. Not found means "undefined variable", reported
  before the program starts.
* If a name is found in a scope that belongs to a *different function*, that
  `Decl` is marked `captured`. The compiler uses this to decide between
  popping a local and closing it (see section 9).
* Top-level `let`, `fn` and `class` are declared in a first pass, so two
  functions can call each other whatever order they are written in. Reading
  such a global before its `let` has run is a *runtime* error.
* A `let x = x + 1` in an inner block refers to the outer `x` on the right,
  because the initialiser is resolved before the new name is declared.
* Also checked here: `return` outside a function, `break` outside a loop,
  `this` outside a method, `super` without a superclass, a class inheriting
  from itself, returning a value from `init`, duplicate names.

`GlobalTable` gives each global a slot number. A REPL session keeps one table
across inputs; `snapshot`/`restore` undo the declarations of a line that
failed to compile.

## 5. `semantics.py`: what the operators mean

`truthy`, `equal`, `negate`, `binary(op, a, b)` and `format_number`, written
as plainly as possible. Things that surprise people:

* Only `nil` and `false` are false. `0` and `""` are true.
* `1 == 1.0` is true but `1 == true` is false. Python thinks `True == 1`, so
  `equal` checks for booleans first.
* `/` always gives a float. `%` follows the sign of the right operand.
* Integers never overflow (they are Python integers). Turning a huge one
  into a float raises "number is out of range"; printing one with more than
  4,300 digits raises "integer is too large to turn into text" (that limit is
  Python's own).
* Strings are capped at 16 million characters, so `s = s + s` in a loop is
  an error rather than a frozen machine.

The tree-walker and the constant folder call these functions. The VM has its
own inlined copies. That duplication is deliberate: it is what the
differential fuzzer checks.

## 6. `treewalk.py`: the reference interpreter

`Interpreter` has one method per node type and two dictionaries
(`_exec`, `_eval`) that map a node's class to its method.

* Variables live in `Env` objects: a dictionary keyed by `Decl`, plus a
  parent link. Because the key is the declaration and not the name, shadowing
  cannot confuse it.
* `break`, `continue` and `return` are Python exceptions (`_Break`,
  `_Continue`, `_Return`) caught by the loop or the call.
* A `for` loop makes a new `Env` for every turn, so closures created in the
  body each keep their own loop variable.
* `call_function` checks, in this order: argument count, call depth (200),
  step budget. The VM checks in the same order, so both stop at the same
  place.
* `eval_call` treats `a.m(args)` specially: evaluate `a`, evaluate the
  arguments, *then* look `m` up. See interview question 4.

It has no heap of its own; Python's memory management does the work.

## 7. `opcodes.py`, `bytecode.py`: the compiled form

Bytecode is a flat list of integers: an opcode, then its operands. 64
opcodes. `OPERANDS` says how many operand words each one takes; `JUMPS` lists
the ones whose first operand is a jump target; `SUPER` lists the
superinstructions and what each replaces.

The opcode numbers are ordered by how often each instruction ran in a profile
of the benchmark programs. Section 10 explains why.

`FunctionProto` is one compiled function: `code`, `constants`, `positions`
(one `(line, col)` per code word), and `upvalues` (what it captures).
`Instr` is one instruction before flattening; `assemble` turns a list of
them into `code` and converts jump targets from instruction numbers to
offsets.

## 8. `fold.py`: constant folding

Rebuilds the tree bottom-up. Where an operator has literal operands it calls
`semantics.binary` and puts a `Literal` in its place. If that call raises
(`1 / 0`, `1 + "a"`), the expression is left alone, so the program still
fails at run time with the right message and position. `true and x` becomes
`x`; `false and x` becomes `false`. Results over 4,096 characters or bits are
not folded.

## 9. `compiler.py`: tree to instructions

A stack machine needs no register allocation: `a + b * c` becomes "push a,
push b, push c, MUL, ADD".

* **Locals are stack slots.** The compiler tracks how many locals are on the
  stack (`local_count`) and maps each `Decl` to a slot. Slot 0 of every
  function holds the function itself, or `this` in a method.
* **Scopes.** `end_scope` emits one instruction per local that is going
  away: `POP`, or `CLOSE_UPVALUE` if the resolver marked it captured.
* **Captured variables** (`upvalue`). If a function uses a variable of an
  enclosing function, the prototype records `(True, slot)` when it belongs to
  the function directly outside, or `(False, index)` when it must be passed
  down through the enclosing function's own captures.
* **Loops.** `while` is: condition, `POP_JUMP_IF_FALSE` to the exit, body,
  `LOOP` back. `for i in a..b` keeps two hidden locals (counter and limit)
  and pushes a fresh copy of the counter as `i` each turn.
* **`break` and `continue`** first emit the pops for every local declared
  inside the loop body (`drop_down_to`), then jump.
* **Method calls** `a.m(x)` compile to: `a`, `x`, `BIND_CALLEE m`, `CALL`.
  The optimiser may fuse the last two into `INVOKE`.
* `constant()` shares equal constants, keyed by type and `repr`, so `1`,
  `1.0`, `true`, `0.0` and `-0.0` stay five different constants.

## 10. `optimizer.py`: peephole and superinstructions

Both passes use `_rewrite`: slide over the instruction list, ask a rule
whether the window starting here can be replaced, and afterwards renumber
every jump target. A rule may not rewrite a window if a jump lands in the
middle of it; `_targets` and `_interior_free` enforce that.

`peephole` (run until nothing changes):

* a value pushed and immediately popped is removed (`x;`)
* `NOT` followed by a conditional jump becomes the opposite jump
* `TRUE` + `POP_JUMP_IF_FALSE` disappears (`while true`)
* a jump to a jump goes straight to the final target
* a jump to the next instruction is removed
* code after an unconditional jump or `RETURN`, up to the next jump target,
  is removed

`fuse` replaces common sequences with one superinstruction, for example
`GET_LOCAL a; GET_LOCAL b` with `GET_LOCAL2 a b`, a comparison plus a
conditional jump with one compare-and-jump, and `i = i + 1` (five
instructions) with `INC_LOCAL`. The list was chosen from a measured profile
of instruction pairs in the benchmarks, not guessed.

## 11. `objects.py`, `heap.py`: the heap and the collector

Numbers, booleans, nil and strings are plain values. Everything that can be
changed or can point at other things is a heap object: `ObjList`,
`ObjClosure`, `ObjUpvalue`, `ObjClass`, `ObjInstance`, `ObjBoundMethod`.

`Heap.track(obj)` registers a new object. `Heap.collect()`:

1. asks the VM for the **roots** (stack, callers' closures, the running
   closure, open upvalues, globals) and marks them;
2. pops objects off a `grey` worklist and marks whatever each points at;
3. walks the list of all objects: marked ones survive (mark cleared),
   unmarked ones get `poison()` called on them and are dropped.

`poison` empties the object. That is what really releases memory (it also
breaks reference cycles, so Python's reference counting can free the pieces),
and it means a use-after-free fails loudly: the next access to the object
raises, and the VM reports an internal error.

A collection runs when the live count reaches a threshold (1,024 at first,
then twice the number of survivors). In **stress mode** it runs before every
allocation.

The one rule the VM must follow: *when you allocate, everything the new
object will point at must already be reachable from a root.* For example
`BUILD_LIST` allocates the list while the elements are still on the stack and
only then moves them in. The planted bug `gc-list-early-pop` does it in the
other order.

## 12. `vm.py`: the virtual machine

`VM.run` is one long loop: fetch an opcode, find its code, do the work.

* **Dispatch.** Python has no jump table, so finding an instruction's code
  means comparing the opcode number. The comparisons form a search tree
  (`if op < 4: ... elif op < 12: ...`), and the opcodes are numbered by
  frequency, so the four most common ones take three comparisons.
* **State in local variables.** `code`, `consts`, `ip`, `base`, `closure`
  are Python locals, because local access is the fastest thing Python has.
  Calling a function saves them as a tuple on `frames` and loads the
  callee's; `RETURN` restores them. Ember calls never recurse in Python.
* **Calls.** `CALL`, `INVOKE` and `SUPER_INVOKE` work out what is being
  called and then share one block that handles closures, bound methods,
  classes (allocate the instance, then call `init` if there is one) and
  built-in functions.
* **Upvalues.** `_capture(slot)` returns the `ObjUpvalue` for a stack slot,
  creating it once so two closures that capture the same variable share it.
  `_close_upvalues(from_slot)` copies each captured value off the stack into
  its upvalue when the variable's scope ends.
* **Errors.** Instructions raise `EmberRuntimeError(message)`; one `except`
  at the bottom looks up `positions[ip - 1]` for the line and column, builds
  the call chain, and resets the VM. Any other exception becomes
  `InternalError`: by definition a bug in the VM.
* **Step budget.** `LOOP` and every call of an Ember function count one
  step. The tree-walker counts the same events, so a program cut off by
  `--max-steps` stops at the same point in both.

## 13. `difftest.py`, `generator.py`, `faults.py`, `reducer.py`

`difftest.CONFIGS` lists eight ways to run a program: the tree-walker, the VM
with no optimisation, each optimisation alone, all of them, and two with GC
stress. `run_once` returns an `Outcome` (status, output, error text with
position). `check` runs all eight and returns the ones that differ from the
tree-walker. `fuzz` does that for a range of seeds.

`generator.ProgramGenerator` writes program text directly. It tracks the
variables in scope and their types (`int`, `float`, `str`, `bool`, lists,
functions, instances), so nearly every program compiles and runs to the end.
It deliberately produces the things that break VMs: closures over loop
variables, shadowed names, `break` out of nested scopes, `super` calls,
lists of objects, constant expressions, dead code. Integer products of two
variables are wrapped in `% 1000003` so numbers cannot explode, and loops
are short so programs finish. About a quarter of programs also get "risky"
statements that may fail at run time.

`faults.py` holds ten deliberate bugs, each a one-line change guarded by
`faults.enabled(name)`. Nothing is active unless a test or `--plant` asks.

`reducer.reduce_source` shrinks a failing program by deleting lines and
whole `{ ... }` blocks while a predicate stays true.

## 14. `crashfuzz.py`

Four kinds of bad input: random bytes, random statement fragments, mutated
valid programs, and one construct repeated thousands of times. The front end
must answer with a `CompileError` or a compiled program, never any other
exception. Inputs that do compile are run on both engines and compared.

## 15. `profile.py`, `bench.py`, `benchmarks/`

`profile.count_instructions` runs a program on a copy of the VM loop that
has one extra line (`_counts[op] += 1`). The copy is made by reading the
source of `VM.run`, inserting the line and compiling it, so the normal loop
pays nothing for a feature it rarely uses.

`bench.run_benchmark` times one program under six configurations plus its
Python twin, refuses to report anything unless all outputs match, and takes
the best CPU time of several interleaved repeats.

## 16. `runner.py`, `repl.py`, `cli.py`

`Session` owns a global table and one engine; `run(source)` does front end,
then either compile + VM or the tree-walker. The REPL keeps one session,
reads lines, and asks for more when the only error is "found end of file".
`cli.py` is argparse with one function per command and documented exit codes.

---

## Five interview questions

**1. Why build a tree-walker as well? Isn't that twice the work?**

It is about 550 lines, and it is what makes the other 2,300 believable. A
compiler bug rarely crashes; it prints a slightly wrong number. Hand-written
tests only cover what I thought of. With a second implementation I can
generate programs nobody would write and compare. The honest limit: both
engines share the lexer, parser and resolver, and both run on Python's
arithmetic. A bug in those shared parts is invisible to the comparison, and
only the ordinary tests cover them.

**2. How do closures work in the VM?**

A local variable lives in a stack slot, and the slot disappears when the
function returns. So a closure does not point at the slot directly; it points
at an *upvalue* object. While the variable is alive the upvalue holds the
slot number ("open"). When the variable's scope ends, the compiler has
emitted `CLOSE_UPVALUE` (or the function returns), and the VM copies the
value into the upvalue itself ("closed"). Two closures over the same
variable share one upvalue, so they see each other's writes. This is the
design from the *Crafting Interpreters* book; my `for` loop adds a fresh
variable per turn, which the planted bug `loop-no-close` breaks.

**3. How do you know the garbage collector is correct?**

I do not have a proof. I have three kinds of evidence. Stress mode collects
before every allocation, so an object that is not reachable from a root at
that moment is freed immediately and the next use fails. Freed objects are
emptied, so that failure is an error, not a silent wrong answer. And four
planted collector bugs (skip a closure's captures, skip an instance's fields,
skip the globals, pop list elements before allocating) are each caught by the
fuzzer. What this does not cover: allocation paths that the generator never
reaches at a moment when an unrooted object exists.

**4. Did any optimisation change what programs mean?**

One nearly did, and I caught it by reasoning, not by fuzzing. The usual way
to speed up `a.m(x)` is to fuse "get property" and "call" into one `INVOKE`
that looks the method up *after* the arguments are on the stack. Unfused,
the lookup happens *before* the arguments are evaluated. Those differ if an
argument reassigns `a.m`, or if `m` does not exist and an argument prints
something. I made "look up after the arguments" the language rule, and made
the unfused path (`BIND_CALLEE` then `CALL`) and the tree-walker follow it.
`test_method_call_looks_the_method_up_after_the_arguments_run` pins it down.

**5. Why is it 22 to 39 times slower than Python, and what would you do
about it?**

Every Ember instruction costs several Python bytecodes: fetch the opcode,
walk the comparison tree, index the stack list, check types, store the
result. CPython does the same job in C with a jump table. The measured
answer in the README is the cost of an interpreter running on an
interpreter. Within Python, superinstructions are the main lever because
they remove whole trips through the dispatch code (27% to 43% fewer
instructions on the benchmarks). Beyond that the real fix is to stop
interpreting in Python: write the VM in C or Rust, or translate each Ember
function into Python source and let CPython run it.
