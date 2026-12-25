"""Patterns with a known answer.

VULNERABLE: published slow patterns, each with its public source.
ORDINARY: everyday patterns that are linear when called as stated. All are anchored or start with
a literal, so an engine cannot do superlinear work on them. They measure false alarms.
"""
OWASP = "OWASP, Regular expression Denial of Service"

# (pattern, engine, flags, mode, EXPONENTIAL | POLYNOMIAL, source)
VULNERABLE = [
    (r"^(a+)+$", "python", "", "search", "EXPONENTIAL", OWASP),
    (r"([a-zA-Z]+)*$", "python", "", "match", "EXPONENTIAL", OWASP),
    (r"(a|aa)+$", "js", "", "search", "EXPONENTIAL", OWASP),
    (r"(a|a?)+$", "js", "", "search", "EXPONENTIAL", OWASP),
    (r"^([a-zA-Z0-9])(([\-.]|[_]+)?([a-zA-Z0-9]+))*(@){1}[a-z0-9]+[.]{1}(([a-z]{2,3})|([a-z]{2,3}[.]{1}[a-z]{2,3}))$",
     "js", "", "search", "EXPONENTIAL", OWASP + " (email)"),
    (r"^(([a-z])+.)+[A-Z]([a-z])+$", "python", "", "search", "EXPONENTIAL", OWASP + " (Java class name)"),
    (r"(?:.*,)*[ \t]*([^ \t]+)[ \t]+realm=([\"']?)([^\"']*)\2", "python", "i", "search", "EXPONENTIAL",
     "CVE-2020-8492, Python 3.8.1 urllib"),
    (r"\s*#?\s*$", "python", "", "match", "POLYNOMIAL", "CVE-2018-1061, Python 3.6.4 difflib"),
    (r"^((?:\d+)?\.?\d+) *(milliseconds?|msecs?|ms|seconds?|secs?|s|minutes?|mins?|m|hours?|hrs?|h|days?|d|years?|yrs?|y)?$",
     "js", "i", "search", "POLYNOMIAL", "CVE-2015-8315, npm ms 0.7.0"),
    (r"[\u001B\u009B][[\]()#;?]*(?:(?:(?:[a-zA-Z\d]*(?:;[-a-zA-Z\d\/#&.:=?%@~_]*)*)?\u0007)|"
     r"(?:(?:\d{1,4}(?:;\d{0,4})*)?[\dA-PR-TZcf-ntqry=><~]))",
     "js", "g", "search", "POLYNOMIAL", "CVE-2021-3807, npm ansi-regex 6.0.0"),
    (r"^[\s\u200c]+|[\s\u200c]+$", "python", "", "search", "POLYNOMIAL", "Stack Overflow outage, July 2016"),
    ("(?:(?:\\\"|'|\\]|\\}|\\\\|\\d|(?:nan|infinity|true|false|null|undefined|symbol|math)|\\`|\\-|\\+)+[)]*;?"
     "((?:\\s|-|~|!|{}|\\|\\||\\+)*.*(?:.*=.*)))", "python", "", "search", "POLYNOMIAL", "Cloudflare outage, July 2019"),
    (r"^\w*a\w*b\w*$", "python", "", "search", "POLYNOMIAL", "doyensec/regexploit issue 13 (missed by that tool)"),
    (r".*\.(?:exe|dmg|AppImage|zip)$", "js", "", "search", "POLYNOMIAL",
     "makenowjust-labs/recheck issue 1439; the report called it linear, but only tried matching input"),
]

IPV4 = r"(?:25[0-5]|2[0-4]\d|1\d{2}|[1-9]?\d)"
# (pattern, mode)
ORDINARY = [
    (r"^\d+$", "search"), (r"^[a-z0-9]+(?:-[a-z0-9]+)*$", "search"), (r"^\d{4}-\d{2}-\d{2}$", "search"),
    (r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)$", "search"),
    (r"^#(?:[0-9a-fA-F]{3}){1,2}$", "search"), (r"^" + IPV4 + r"(?:\." + IPV4 + r"){3}$", "search"),
    (r"^(?:\d{3}-)?\d{3}-\d{4}$", "search"), (r"^\+?[1-9]\d{1,14}$", "search"),
    (r"^[A-Za-z_][A-Za-z0-9_]*$", "search"), (r"^[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*$", "search"),
    (r"^[^@\s]+@[^@\s]+$", "search"), (r"^[^@\s]+@[a-z0-9-]+(?:\.[a-z0-9-]+)+$", "search"),
    (r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$", "search"),
    (r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$", "search"),
    (r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", "search"),
    (r"^v?(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?(?:\+([0-9A-Za-z.-]+))?$", "search"),
    (r"^(?:[01]\d|2[0-3]):[0-5]\d$", "search"), (r"^-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?$", "search"),
    (r"^\s*#", "search"), (r"^\s*$", "search"), (r"^\s*(\w+)\s*=\s*(\S+)$", "search"),
    (r"^\[([^\]]+)\]$", "search"), (r"^[^:]+:\s", "search"), (r"^(GET|POST|PUT|DELETE) (\S+) HTTP/(\d\.\d)$", "search"),
    (r"\bTODO\b", "search"), (r"\b[A-Z]{2,5}\b", "search"), (r"[^\w-]", "search"), (r"\s", "search"), (r"[<>&\"']", "search"),
    (r"\d{3}", "search"), (r"\r?\n", "search"), (r"^(?:yes|no|true|false)$", "search"), (r"^.*$", "search"),
    (r"^.{1,255}$", "search"), (r"^[\w.-]{1,64}$", "search"), (r"^/(?:[\w.-]+/)*[\w.-]*$", "search"),
    (r"^(?=.*\d)(?=.*[a-z])(?=.*[A-Z]).{8,}$", "search"), (r"^(?!.*\.\.)[\w.]+$", "search"),
    (r"(?<!\d)\d{4}(?!\d)", "search"), (r"^\"(?:[^\"\\]|\\.)*\"$", "search"), (r"^'(?:[^'\\]|\\.)*'$", "search"),
    (r"^\$\{(\w+)\}$", "search"), (r"^(?:[A-Za-z0-9+/]{4})*(?:[A-Za-z0-9+/]{2}==|[A-Za-z0-9+/]{3}=)?$", "search"),
    (r"^(\d+)(?:,(\d+))*$", "search"), (r"^\d{1,3}(?:,\d{3})*(?:\.\d+)?$", "search"), (r"^[A-Z][a-z]+(?: [A-Z][a-z]+)*$", "search"),
    (r"^(?:\s*\w+\s*,)*$", "search"), (r"^https?://[^\s/?#]+(?:/[^\s?#]*)?(?:\?[^\s#]*)?(?:#\S*)?$", "search"),
    (r"^(?:a|b|c)*$", "search"), (r"^abcd(-[0-9a-z]{10,20}){2}$", "search"),
    (r"\w+", "match"), (r"[a-z]+\d+[a-z]+$", "match"), (r"\s+", "match"), (r"\[\w+\]", "fullmatch"), (r"[^,]*(?:,[^,]*)*", "fullmatch"),
]

# The rewrites in references/rewrites.md: (before, after, flags). Each must be quiet afterwards and behave the same.
REWRITES = [
    (r"^(?:a+)+$", r"^a+$", ""), (r"^(?:\w+\s?)*$", r"^(?:\w+(?:\s\w+)*\s?)?$", ""), (r"^(?:a|ab|b)*$", r"^[ab]*$", ""),
    (r"^(.*),(.*)$", r"^(.*),([^,\n]*)$", ""), (r"^\s*\w*\s*=", r"^\s*(?:\w+\s*)?=", ""), (r"\s+$", r"(?<!\s)\s+$", ""),
]
