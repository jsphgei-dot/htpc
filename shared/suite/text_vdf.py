# Reads and writes Steam's text VDF files (like localconfig.vdf) keeping key order, in the same layout Steam writes them
import re

TOKEN = re.compile(r'"((?:[^"\\]|\\.)*)"|([{}])|//[^\n]*|\s+')


def _unescape(s):
    return re.sub(r"\\(.)", lambda m: {"n": "\n", "t": "\t"}.get(m.group(1), m.group(1)), s)


def _escape(s):
    return s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\t", "\\t")


def loads(text):
    stack = [{}]
    key = None
    pos = 0
    while pos < len(text):
        m = TOKEN.match(text, pos)
        if not m:
            raise ValueError(f"unexpected text at {pos}")
        pos = m.end()
        string, brace = m.group(1), m.group(2)
        if string is not None:
            if key is None:
                key = _unescape(string)
            else:
                stack[-1][key] = _unescape(string)
                key = None
        elif brace == "{":
            child = {}
            stack[-1][key] = child
            stack.append(child)
            key = None
        elif brace == "}":
            stack.pop()
    return stack[0]


def dumps(data, depth=0):
    out = []
    pad = "\t" * depth
    for k, v in data.items():
        if isinstance(v, dict):
            out.append(f'{pad}"{_escape(k)}"\n{pad}{{\n{dumps(v, depth + 1)}{pad}}}\n')
        else:
            out.append(f'{pad}"{_escape(k)}"\t\t"{_escape(v)}"\n')
    return "".join(out)
