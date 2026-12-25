# Engine options

A rewrite removes the cause. These limit the damage, and help when patterns come from users or cannot be changed.

## Length limits

The simplest defence, and enough for most RG102 and RG103 findings. Take the length from `prove` and stay well below it:
server machines are slower and handle many requests. A limit does not help much with RG101, where 30 characters can be
enough.

Check the length before matching. `^.{0,100}$` inside the same pattern does not stop the engine from trying the rest.

## Python

- `re` has no timeout. A thread cannot stop a running match, and it usually holds the GIL, so other threads stop too. Only
  ending the process works.
- 3.11 added atomic groups and possessive quantifiers.
- The third-party `regex` module accepts `timeout=` on its matching functions. Its syntax and results differ in places, so
  compare first.
- `google-re2` binds RE2: linear time, no lookaround or backreferences. `portability --to go` lists most of the
  differences, because Go uses nearly the same syntax.

## JavaScript

- No timeout and no atomic groups. A stuck match blocks the event loop. A worker thread can be terminated from outside.
- The `re2` npm package binds RE2 for Node.
- V8 has an experimental linear engine, off by default. `node --enable-experimental-regexp-engine-on-excessive-backtracks`
  switches to it after many backtracks (50,000 by default). On Node 24.18 it made `^(a+)+$` instant, but the same loop
  inside a lookahead or with a backreference stayed slow. `node --v8-options` shows whether your version has it. It is
  experimental, so treat it as a second line of defence.

## Others

- **PCRE**: `pcre2_set_match_limit` stops with an error. PHP exposes it as `pcre.backtrack_limit`, and `preg_match` then
  returns `false`, not 0. Code that treats `false` as "no match" may let bad input through.
- **.NET**: pass a `matchTimeout`, or `RegexOptions.NonBacktracking` from .NET 7.
- **Ruby**: `Regexp.timeout` from 3.2.
- **Go `regexp`, Rust `regex`, RE2**: linear in the input. Cost can still grow with pattern size and large repeats.

## User-supplied patterns

No check makes an arbitrary pattern safe on a backtracking engine. Use RE2 or another linear engine, or run the match in a
process that can be killed. If the user text should be literal, escape it (`re.escape`).

## Moving a pattern between engines

`portability` covers syntax and the common silent changes. The ones that cause most trouble:

| | Python `re` (str) | JavaScript | PCRE2 | Go |
|---|---|---|---|---|
| `$` without `m` | end, or before a final `\n` | end | end, or before a final `\n` | end |
| `\Z` | end | the letter Z | end, or before a final `\n` | error |
| `\z` | end, from 3.14 | the letter z | end | end |
| `\d`, `\w`, `\b` | Unicode | ASCII | ASCII unless UCP is on | ASCII |
| `\s` | Unicode | Unicode | ASCII unless UCP is on | ASCII, no `\v` |
| `.` excludes | `\n` | `\n`, `\r`, U+2028, U+2029 | `\n` (build option) | `\n` |
| Named group | `(?P<n>)` | `(?<n>)` | both | `(?P<n>)`; `(?<n>)` from 1.22 |
| Lookbehind | fixed width | any | limited width | none |
| Backreference to an unset group | fails | matches empty | fails | none |

Replacement text differs too, and is not checked: `\1` or `\g<1>` in Python, `$1` in JavaScript, `${1}` in Go, where `$1x`
means a group named `1x`.
