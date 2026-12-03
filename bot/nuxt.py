"""Minimal evaluator for Nuxt 2 `window.__NUXT__=(function(a,b,...){return {...}}(1,"x",...))`.

The payload is a JS *literal* wrapped in an IIFE whose parameters stand in for
repeated values. We never execute JavaScript: we parse the parameter names, the
argument literals, and then any sub-object we care about, resolving identifiers.
"""
from __future__ import annotations

import json
import re
from typing import Any

_IDENT = re.compile(r"[A-Za-z_$][\w$]*")
_NUM = re.compile(r"-?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")


class _Parser:
    def __init__(self, src: str, env: dict[str, Any], pos: int = 0):
        self.s, self.env, self.i = src, env, pos

    def ws(self) -> None:
        s, n = self.s, len(self.s)
        while self.i < n and s[self.i] in " \t\r\n":
            self.i += 1

    def value(self) -> Any:
        self.ws()
        c = self.s[self.i]
        if c == "{":
            return self.obj()
        if c == "[":
            return self.arr()
        if c in "\"'":
            return self.string()
        if c == "!":  # !0 / !1
            self.i += 1
            return not self.value()
        if self.s.startswith("void 0", self.i):
            self.i += 6
            return None
        m = _NUM.match(self.s, self.i)
        if m and (c.isdigit() or c in "-."):
            self.i = m.end()
            t = m.group(0)
            return float(t) if any(x in t for x in ".eE") else int(t)
        m = _IDENT.match(self.s, self.i)
        if m:
            self.i = m.end()
            name = m.group(0)
            if name == "true":
                return True
            if name == "false":
                return False
            if name in ("null", "undefined"):
                return None
            # Optional trailing `new Date(...)` etc. are not used by the fields we read.
            return self.env.get(name)
        raise ValueError(f"unexpected {c!r} at {self.i}")

    def string(self) -> str:
        q = self.s[self.i]
        j = self.i + 1
        out = []
        s = self.s
        while s[j] != q:
            if s[j] == "\\":
                out.append(s[j : j + 2] if s[j + 1] != "u" else s[j : j + 6])
                j += 2 if s[j + 1] != "u" else 6
            else:
                out.append(s[j])
                j += 1
        self.i = j + 1
        raw = "".join(out)
        if q == "'":
            raw = raw.replace("\\'", "'").replace('"', '\\"')
        return json.loads('"' + raw + '"')

    def key(self) -> str:
        self.ws()
        if self.s[self.i] in "\"'":
            return self.string()
        m = _IDENT.match(self.s, self.i) or _NUM.match(self.s, self.i)
        self.i = m.end()
        return m.group(0)

    def obj(self) -> dict:
        self.i += 1
        out: dict[str, Any] = {}
        while True:
            self.ws()
            if self.s[self.i] == "}":
                self.i += 1
                return out
            k = self.key()
            self.ws()
            if self.s[self.i] == ":":
                self.i += 1
                out[k] = self.value()
            else:  # shorthand {a}
                out[k] = self.env.get(k)
            self.ws()
            if self.s[self.i] == ",":
                self.i += 1

    def arr(self) -> list:
        self.i += 1
        out: list[Any] = []
        while True:
            self.ws()
            if self.s[self.i] == "]":
                self.i += 1
                return out
            out.append(self.value())
            self.ws()
            if self.s[self.i] == ",":
                self.i += 1


class NuxtState:
    def __init__(self, html: str):
        start = html.find("window.__NUXT__=")
        if start < 0:
            raise ValueError("no __NUXT__ payload")
        end = html.find("</script>", start)
        self.src = src = html[start:end]
        m = re.match(r"window\.__NUXT__=\(function\(([^)]*)\)", src)
        if not m:
            raise ValueError("unexpected __NUXT__ shape")
        params = [p.strip() for p in m.group(1).split(",") if p.strip()]
        # Skip the returned object literal to find where the argument list starts.
        ret = src.find("return ", m.end())
        p = _Parser(src, {}, ret + len("return "))
        p.value()
        p.ws()
        if src[p.i] != "}":
            raise ValueError("unexpected __NUXT__ body")
        p.i += 1
        p.ws()
        args = p.arr_like()  # type: ignore[attr-defined]
        self.env = dict(zip(params, args))

    def find_all(self, key_regex: str) -> list[Any]:
        """Parse every value that follows `key:` (array/object) for a key matching regex."""
        out = []
        for m in re.finditer(r"[{,](" + key_regex + r"):(?=[\[{])", self.src):
            out.append(_Parser(self.src, self.env, m.end()).value())
        return out


def _arr_like(self: _Parser) -> list:
    """Parse '(' a, b, ... ')' as a list."""
    assert self.s[self.i] == "("
    self.i += 1
    out = []
    while True:
        self.ws()
        if self.s[self.i] == ")":
            self.i += 1
            return out
        out.append(self.value())
        self.ws()
        if self.s[self.i] == ",":
            self.i += 1


_Parser.arr_like = _arr_like  # type: ignore[attr-defined]
