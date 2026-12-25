# regex-guard

A Claude Code skill that finds regular expressions which can hang your code (ReDoS, CWE-1333), proves it in the real
engine, and checks that the repaired pattern still behaves the same.

A regex such as `^(\w+\s?)*$` works in every test, then takes a second on a 22-character input and doubles with each
character after that. Reviewing by eye goes wrong in both directions: many scary-looking nested patterns are harmless, and
a plain `\s+$` can be slow. regex-guard gives Claude tools to settle it with a measurement.

| Command | What it does |
|---|---|
| `scan` | Finds regexes in Python and JavaScript/TypeScript files, checks each one, and counts what it could not check |
| `analyze` | Checks one pattern for ambiguity, and builds a worst-case input |
| `prove` | Times that input in Python or Node, in a separate process with a hard limit: CONFIRMED, NOT REPRODUCED or UNKNOWN |
| `compare` | Tests an old pattern against a new one on thousands of strings and yours, and shows the shortest difference |
| `portability` | Lists what changes between Python, JavaScript, PCRE and Go |
| `doctor` | Checks that all of this works on your machine |

Python 3.9+, standard library only. Node is optional, for timing and comparing JavaScript patterns. Nothing uses the network.

## Example

```
$ python regex_guard.py prove --at app.py:12
CONFIRMED  [python 3.14.6, search]  ^(\w+\s?)*$
  each extra repeat multiplies the time by about 2.1
  input (from analyze): "a" + "a" * N + "-"
  measured: 6 chars 0.0151 ms, 9 chars 0.0846 ms, 12 chars 0.665 ms, 15 chars 9.58 ms, 18 chars 67 ms, 21 chars 708 ms
  one match takes about 1 second at roughly 22 characters on this machine

$ python regex_guard.py compare '\s*,\s*' '(?<!\s)\s*,\s*'
DIFFERENT  [search]
  first difference: ",\n,"
    the first match agrees, but later ones (findall, sub, split) do not
    old: 0-2 ",\n", 2-3 ","
    new: 0-2 ",\n"
```

## How accurate is it

Measured on one Windows 11 PC with Python 3.14.6 and Node 24.18:

| Test | Result |
|---|---|
| 14 published slow patterns (OWASP, four CVEs, the Cloudflare and Stack Overflow outages, tool issue trackers) | 14 found, 14 confirmed by timing |
| 55 ordinary patterns, in Python and JavaScript mode (110 checks) | 0 false alarms |
| 1,296 regexes in the Python 3.14 standard library and its tests | 53 distinct findings, all 53 confirmed by timing |
| 986 regexes in the npm package that ships with Node | 57 distinct findings, all 57 confirmed by timing |
| Reading JavaScript: 1,243 files, compared with the acorn parser | the same 1,068 regex literals |

"Confirmed" means the time grew faster than the input. Most of those findings are the low-severity kind that needs thousands of
characters, and many never see untrusted input.

On the 609 distinct npm patterns, regex-guard and [recheck](https://github.com/makenowjust-labs/recheck) never contradicted each
other: 44 slow and 514 clean according to both. recheck gave no answer on 50, using its JavaScript backend and a 1.5 second
limit; regex-guard gave none on 12. On the 50 ordinary patterns called by searching, `safe-regex2`, which counts nesting, flagged 20.

The ordinary patterns were chosen for this project, so treat that row as a regression test rather than an independent score.
They are listed in `tests/corpus.py`.

## Install

```bash
npx skills add hamzaalisayeed-eng/regex-guard
```

Or as a plugin, inside Claude Code:

```
/plugin marketplace add hamzaalisayeed-eng/regex-guard
/plugin install regex-guard@regex-guard
```

Or copy `skills/regex-guard` into `~/.claude/skills/` (all projects) or `.claude/skills/` (one project).

Then check it: `python <skill folder>/scripts/regex_guard.py doctor`. On macOS and Linux, use `python3` if `python` is not found.

## Quick start

Ask Claude something like:

- "Check this repo for regexes that could hang on user input."
- "CodeQL says the pattern in `validators.py` line 40 is a ReDoS. Is it real?"
- "Make this regex safe without changing what it accepts."

Or use the script directly:

```bash
python regex_guard.py scan src/ --prove
python regex_guard.py analyze --at src/validators.py:40
python regex_guard.py compare --old-at src/validators.py:40 --new-file new.txt --strings examples.txt
```

## Best practices

**Use it when** a pattern reads text from outside your program, when a linter flags one, when a process sits at full CPU, or
before you "simplify" an old regex.
**Skip it when** the pattern runs on Go, Rust or RE2, which do not backtrack, or only ever sees short text you wrote yourself.

### Prompts that work well

- "Scan `api/`. Ignore anything that cannot reach a request body or header, and prove the rest."
- "Fix `EMAIL_RE`. These must match: ... These must not: ... Show me any difference from the old one."
- "We are moving these patterns from Python to Go. What breaks, and what silently changes?"

### Habits that pay off

1. **Say where the input comes from and how long it can be.** A quadratic pattern on a 200-character field is not a problem.
2. **Give real examples** to `compare`, with a few that should fail. Generated strings do not know your data.
3. **Point at the code** with `--at file.py:40` instead of pasting. Shells change backslashes and dollar signs.
4. **Keep a test.** Add the proved input to your test suite with a time limit.
5. **Accept findings in writing**: `# regex-guard: ignore, only reads our own config`.

### Common mistakes

- **Reading UNKNOWN as fine.** It means there is no answer.
- **Swapping `.*` for `.*?`.** The cost of a failed match is the same.
- **Adding `(?<!\s)` or a possessive `+` and stopping there.** Both can change later matches. Run `compare`.
- **Proving it in one engine and assuming the other.** Results differ between Python and Node.

## How it works

1. The pattern is parsed with the target dialect's rules and turned into an automaton. Anything not understood is UNKNOWN.
2. The automaton is searched for text that can be read in more than one way, and for an ending that makes the match fail.
3. That input is replayed in a small matcher that counts steps, which removes candidates a real engine would not struggle with.
4. `prove` times it in the real engine and fits the growth.

The parser, matcher and automaton are tested against Python's `re` and Node on randomly generated patterns.

## Compared with other tools

| | Focus | What regex-guard adds |
|---|---|---|
| [igbuend/grimbard](https://github.com/igbuend/grimbard) `redos-anti-pattern` | Written guidance on spotting nested quantifiers | Tools that decide and measure. Nesting alone is a poor signal |
| [jayrha/agent-skills](https://github.com/jayrha/agent-skills) `regex-architect` | Writing and explaining regexes, with a test script and a timing probe | A worst-case input built from the pattern, and old/new comparison. For designing a new regex, use theirs |
| [recheck](https://github.com/makenowjust-labs/recheck) | Mature JavaScript detector and ESLint plugin | Python, timing in your engine, `compare`. For a lint rule in a JavaScript project, use recheck |
| [regexploit](https://github.com/doyensec/regexploit) | Finds ReDoS in several languages, including C#, YAML and JSON | Overlaps such as `^\w*a\w*b\w*$` that it is reported to miss, atomic groups, JSON output |
| [safe-regex](https://github.com/davisjam/safe-regex) | Fast nesting check | Fewer false alarms and misses |

## Troubleshooting

| Problem | Fix |
|---|---|
| The pattern shown is not the one you typed | The shell changed it. Use `--at` or `--file` |
| `Not checked: N calls` | The pattern is built at run time. Read those lines, or pass the final pattern with `--file` |
| `Not fully read: file.js:120` | The tokenizer lost its place there. Everything after that line is unchecked |
| `UNKNOWN` with "stopped at the time limit" | Raise `--timeout`, or try a shorter `--prefix` |
| `RG190` | Ambiguous, but no slow input found. Usually harmless; try `prove` with your own `--pump` |
| `prove` says NOT REPRODUCED, `analyze` says POLYNOMIAL | The engine has a shortcut for this pattern. Test the version you deploy |
| Scan is slow | Expect a second or so per finding. Narrow the path, or use `--list` first |

## Limitations

- "None found" is a statement about a model of the engine, not a guarantee.
- `scan` reads calls to Python's `re` and `regex` modules, JavaScript regex literals and `RegExp(...)`. It does not see patterns
  passed to frameworks (Django routes, pandas, pydantic, JSON Schema, `str.match("...")`), or code inside Vue, Svelte, HTML and notebooks.
- `prove` and `compare` run the Python that starts the script, and the `node` on your PATH. PCRE and Go are not run; their
  portability rules come from the documentation.
- Not modelled, so UNKNOWN: the JavaScript `v` flag, script and emoji properties, unbounded lookbehind, PCRE recursion and
  verbs. Backreferences, conditionals, multi-character lookaround and most atomic groups are approximated, then checked by replay.
- Patterns for the `regex` module are read with `re` rules.
- `compare` tests strings; it does not prove equality. The extra automaton line covers which strings match, not positions or groups.
- Times are for one match on your machine.
- Memory of the timing process is capped on Linux and macOS where the system allows it, not on Windows. Inputs stop at 200,000 characters.
- Developed on Windows 11; see the tests workflow for other platforms.

## Development

```bash
python -m unittest discover -s tests
```

Tests that need Node are skipped without it.

## Uninstall

Delete the `regex-guard` skill folder, or run `/plugin uninstall regex-guard@regex-guard`. It keeps no other files.

## Credits

The ambiguity tests follow published work on backtracking automata, notably Weideman, van der Merwe, Berglund and Watson,
"Analyzing Matching Time Behavior of Backtracking Regular Expression Matchers by Using Ambiguity of NFA" (2016). Issue reports in
recheck, safe-regex and regexploit shaped the test cases. The code and text here are original. MIT licence.
