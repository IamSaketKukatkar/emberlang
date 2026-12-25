# The Ember language

A short reference. `examples/tour.ember` shows most of it in one file.

## Values

| kind     | examples                     | notes |
|----------|------------------------------|-------|
| nil      | `nil`                        | the "nothing" value |
| bool     | `true`, `false`              | |
| int      | `0`, `42`                    | whole numbers of any size |
| float    | `1.5`, `0.25`                | 64-bit; no exponent syntax in literals |
| string   | `"hi"`, `"line\n"`           | escapes: `\n \t \r \\ \" \0 \u{1F525}`; cannot span lines |
| list     | `[1, "two", [3]]`            | grows with `push`; indexes start at 0 |
| function | `fn(x) { return x; }`        | functions are values and can capture variables |
| class    | `class A { ... }`            | call it to make an instance |

Only `nil` and `false` count as false. `0` and `""` are true.

## Operators

From loosest to tightest:

| operators            | meaning |
|----------------------|---------|
| `=`                  | assignment (groups to the right; the result is the value) |
| `or`                 | first operand if it is true, else the second |
| `and`                | first operand if it is false, else the second |
| `==` `!=`            | any two values; `1 == 1.0` is true, `1 == true` is false |
| `<` `<=` `>` `>=`    | two numbers or two strings |
| `+` `-`              | `+` also joins two strings |
| `*` `/` `%`          | `/` always gives a float; `%` takes the sign of the right side |
| `-x` `!x`            | negate; logical not |
| `f(x)` `a.b` `a[i]`  | call, property, index |

Operands are evaluated left to right, and both are evaluated before any type
check. In a method call `a.m(x)` the order is: `a`, then `x`, then `m` is
looked up on `a`.

## Statements

```
let name = value;              // 'let name;' starts as nil
print value;
if cond { ... } else if cond { ... } else { ... }
while cond { ... }
for i in start..end { ... }    // start, start+1, ..., end-1; i is new each turn
break;   continue;
fn name(a, b) { ... return value; }
class Name < Parent {
  init(a) { this.a = a; }      // runs when Name(a) is called
  method() { return super.method() + this.a; }
}
{ ... }                        // a block is a scope
```

Conditions need no brackets; bodies always need braces. Comments are
`// to end of line` and `/* block */`.

## Scope rules

* A variable is visible from its `let` to the end of the enclosing block.
* Top-level names (`let`, `fn`, `class`) are known to the whole file, so
  functions may call each other in any order. Reading one before its `let`
  has run is a runtime error.
* An inner block may reuse an outer name. Two declarations of the same name
  in one scope are an error.
* Unknown names are reported before the program starts.

## Built-in functions

| function      | result |
|---------------|--------|
| `len(x)`      | length of a string or a list |
| `push(xs, v)` | adds `v` to the end of list `xs` |
| `pop(xs)`     | removes and returns the last element |
| `str(v)`      | the text `print` would write |
| `floor(x)`    | the largest int not above `x` |
| `sqrt(x)`     | square root, as a float |
| `type(v)`     | `"nil"`, `"bool"`, `"int"`, `"float"`, `"string"`, `"list"`, `"function"`, `"class"` or `"instance"` |
| `clock()`     | seconds from a monotonic clock, as a float |

## Limits

* 200 nested calls, then "stack overflow".
* 100 levels of nested expressions or blocks.
* Strings up to 16,777,216 characters.
* Integers of more than 4,300 digits can be computed but not printed.
