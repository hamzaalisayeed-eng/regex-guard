import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "skills", "regex-guard", "scripts")
sys.path.insert(0, SCRIPTS)
sys.setrecursionlimit(8000)
NODE = shutil.which("node")
needs_node = unittest.skipUnless(NODE, "node is not installed")


def node(script, data):
    """Runs a line of JavaScript with `d` as the parsed input and returns what it passes to out()."""
    code = 'const d=JSON.parse(require("fs").readFileSync(0,"utf8"));' \
           'const out=(x)=>require("fs").writeSync(1,JSON.stringify(x));' + script
    r = subprocess.run([NODE, "-e", code], input=json.dumps(data).encode("ascii"), stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, timeout=60)
    if r.returncode:
        raise AssertionError(r.stderr.decode("utf-8", "replace"))
    return json.loads(r.stdout.decode("utf-8"))


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="rg test \u00e9 ")  # space and non-ASCII on purpose
        self.dir = self.tmp.name
        self.addCleanup(self.tmp.cleanup)

    def write(self, name, text):
        path = os.path.join(self.dir, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(text if isinstance(text, bytes) else text.encode("utf-8"))
        return path

    def cli(self, *args, code=0, stdin=None, env=None):
        r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "regex_guard.py")] + list(args), cwd=self.dir,
                           input=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120,
                           env=dict(os.environ, **(env or {})))
        out, err = r.stdout.decode("utf-8"), r.stderr.decode("utf-8")
        self.assertEqual(r.returncode, code, out + err)
        self.assertNotIn("Traceback", err)
        self.err = err
        return out

    def js(self, *args, **kw):
        return json.loads(self.cli(*args, "--json", **kw))
