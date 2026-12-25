# Rewrites that keep the meaning

Run `analyze` and `compare` on every rewrite, including these. A rewrite is only equivalent for one engine, one set of
flags and one way of calling it.

## Exponential (RG101): the loop can read the same text in two ways

| Before | After | Why it is the same |
|---|---|---|
| `^(?:a+)+$` | `^a+$` | The outer loop adds nothing |
| `^(?:a\|ab\|b)*$` | `^[ab]*$` | Overlapping alternatives, same language |
| `^(?:\w+\s?)*$` | `^(?:\w+(?:\s\w+)*\s?)?$` | The separator is now required between words |

The third is the one to learn. When the separator is optional, "ab" can be one word or two. Write
`item(?:separator item)*` so each character has one role.

If the group captures, `(a+)+` keeps its last pass. Usually that is the whole run, but check with `compare`, which looks
at groups. Changing the number of groups breaks code that reads `m.group(2)` or `$2`; use `(?:...)` for new ones.

## Polynomial inside the pattern (RG102): two loops share text

| Before | After | Why it is the same |
|---|---|---|
| `^(.*),(.*)$` | `^(.*),([^,\n]*)$` | A greedy first part already takes everything up to the last comma, where `.` excludes only `\n` |
| `^\s*\w*\s*=` | `^\s*(?:\w+\s*)?=` | The second `\s*` only applies after a word |

`^(.*),(.*)$` becomes `^(.*),([^,\n]*)$` only where `.` excludes just `\n` (Python and PCRE without the `s` or
DOTALL flag). In JavaScript `.` also excludes `\r`, so the new pattern accepts `",\r"` and the old one does not;
with DOTALL the old pattern accepts `",\n\n"` and the new one does not. Run `compare` with your engine or flags before
you use it there.

`.*?` is not a fix. Lazy and greedy loops try the same splits in a different order, and cost the same on failure.

## Polynomial from searching (RG103)

The pattern is fine from one position, but the engine tries all of them.

- Trimming: use `rstrip()`, `trimEnd()`. As a pattern, `(?<!\s)\s+$` starts only at the first space of a run.
- Validation: use `fullmatch`, or start with `^`. Remember that `$` accepts a final newline in Python and PCRE.
- Extraction: exclude the opening delimiter as well as the closing one, `\[[^\[\]]*\]` rather than `\[[^\]]*\]`. This
  changes the result for `[[x]`, so compare.
- Otherwise cap the length first.

**Trap:** adding a lookbehind can break the second match. `(?<!\s)\s*,\s*` finds the same first match as `\s*,\s*`, but in
`", ,"` the first match consumes the space, and the next comma then fails the lookbehind. `compare --mode search` reports
this as "later matches". Splitting on `,` and stripping each part is simpler.

## Atomic groups and possessive quantifiers

`(?>...)` and `a++` never give text back. Use them when the text after the loop can never start with something the loop
accepts. Otherwise they change the result: `\w++x` can never match.

- Python 3.11+ and PCRE have both.
- JavaScript: `(?=(\w+))\1` behaves like `(?>\w+)`. It adds a capturing group, so later group numbers shift.
- They stop the splitting inside the pattern, not the retries of a search (RG103).

## Bounded repeats (RG104)

`{1,64}` instead of `+` limits the damage but does not remove it: `(?:a{1,30}){1,30}` is still slow. Remove the overlap too.

## Things that look dangerous but are not

`^(?:a+b)*$`, `^[a-z]+(?:-[a-z]+)*$` and `(?:[0-9a-f]{3}){1,2}` have nested or repeated quantifiers, yet each character can
only be read one way. Rules based on nesting flag them; do not rewrite them to please such a rule.
