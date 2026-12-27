#!/usr/bin/env python3
"""
AutoHotkey (.ahk v1/v2 minimal) to Python/xdotool translator & runner.

Supported statements:
    Click [, x, y]
    MouseMove, x, y
    Sleep, ms               (interruptible, checks stop_check every 50 ms)
    Send, <keys>           ({Space}, {Enter}, {Left}, ... and plain text)
    Loop [, count] [{ ... }]   (nested, default infinite)
    Break
    If / IfNot expression   (==, !=, <, <=, >, >= on `name` or numbers; optional `{` block)
    }
    ; comment   and   /* block comment */
    name := value           (variable assignment)

e.g.
    Loop, 3 {
        Send, {Space}
        Sleep, 500
    }
"""
import re
import subprocess
import sys
import time

KEY_ALIASES = {
    "space": "space",
    "enter": "Return",
    "return": "Return",
    "tab": "Tab",
    "esc": "Escape",
    "escape": "Escape",
    "backspace": "BackSpace",
    "up": "Up",
    "down": "Down",
    "left": "Left",
    "right": "Right",
    "left": "Left",
    "ctrl": "ctrl",
    "lctrl": "ctrl",
    "rctrl": "ctrl",
}

_XDOTOOL_SPECIAL = {
    "enter": "Return",
    "esc": "Escape",
    "escape": "Escape",
    "backspace": "BackSpace",
}


class ParseError(Exception):
    pass


def _strip_comments(content):
    content = re.sub(r"/\*.*?\*/", "", content, flags=re.S)
    lines = []
    for raw in content.splitlines():
        lines.append(re.sub(r"(?<!:);.*$", "", raw))
    return lines


def _tokenize(content):
    """Parse source into a nested list of instructions (tuples)."""
    lines = _strip_comments(content)
    root = []
    # stack entries: (list_for_children, loop_node_or_None)
    stack = [root]
    for lineno, raw in enumerate(lines, 1):
        line = raw.strip()
        if not line:
            continue

        # handle inline "Loop { ... }" / "Loop, 2 {" / "If x { ... }"
        m = re.match(r"^((?:Loop(?:\s*,\s*\d+|\s+\d+)?|IfNot|If)(?:\s+.+?)?)\s*\{(.*)$", line, re.I)
        if m:
            head, rest = m.group(1).strip(), m.group(2).strip()
            lines.insert(lineno, head)
            if rest:
                lines.insert(lineno + 1, rest)
            continue

        # closing brace: may close a Loop or an If block
        while line.startswith("}"):
            if len(stack) == 1:
                raise ParseError(f"Baris {lineno}: '}}' berlebih")
            stack.pop()
            line = line[1:].strip()
        if not line:
            continue

        if line == "Break" or re.match(r"^Break\b", line, re.I):
            stack[-1].append(("BREAK",))
            continue

        m = re.match(r"^Click(?:\s*,\s*(-?\d+)\s*,\s*(-?\d+))?", line, re.I)
        if m:
            x, y = m.group(1), m.group(2)
            stack[-1].append(("CLICK", int(x) if x is not None else None, int(y) if y is not None else None))
            continue

        m = re.match(r"^MouseMove\s*,\s*(-?\d+)\s*,\s*(-?\d+)", line, re.I)
        if m:
            stack[-1].append(("MOUSEMOVE", int(m.group(1)), int(m.group(2))))
            continue

        m = re.match(r"^Sleep\s*,\s*(\d+)", line, re.I)
        if m:
            stack[-1].append(("SLEEP", int(m.group(1))))
            continue

        m = re.match(r"^(?:SendInput|SendPlay|SendEvent|Send)\s*,?\s*(.+)$", line, re.I)
        if m:
            stack[-1].append(("SEND", m.group(1).strip()))
            continue

        m = re.match(r"^Loop(?:\s*,\s*(\d+)|\s+(\d+))?\s*$", line, re.I)
        if m:
            count = m.group(1) or m.group(2)
            node = ["LOOP", int(count) if count else None, []]
            stack[-1].append(node)
            stack.append(node[2])
            continue

        m = re.match(r"^(IfNot|If)\s*\((.*)\)\s*\{?$", line, re.I)
        if not m:
            m = re.match(r"^(IfNot|If)\s+(.+?)\s*\{?$", line, re.I)
        if m:
            kind = m.group(1).lower()
            cond = m.group(2).strip()
            node = ["IF", kind == "ifnot", cond, []]
            stack[-1].append(node)
            stack.append(node[3])
            continue

        m = re.match(r"^([A-Za-z_]\w*)\s*:=\s*(.+)$", line)
        if m:
            stack[-1].append(("ASSIGN", m.group(1), m.group(2).strip()))
            continue

        raise ParseError(f"Baris {lineno}: perintah tidak dikenali: {line!r}")

    if len(stack) != 1:
        raise ParseError("Kurang '}' penutup blok")
    return root


def parse_script(content):
    return _tokenize(content)


def _send_keys(keys, sender, logger=None):
    parts = re.findall(r"\{([^{}]+)\}|([^{}\s]+)|(\s)", keys)
    for braced, plain, space in parts:
        if space:
            continue
        k = braced or plain
        if braced:
            # {Space 2} repeats
            bits = braced.split()
            key = bits[0]
            repeat = int(bits[1]) if len(bits) > 1 and bits[1].isdigit() else 1
            for _ in range(repeat):
                try:
                    sender("key", key)
                except Exception:
                    if logger:
                        logger.exception("Gagal mengirim key %s", key)
        else:
            try:
                sender("key", k)
            except Exception:
                if logger:
                    logger.exception("Gagal mengirim key %s", k)


def _eval_condition(cond, variables):
    m = re.match(r"^\s*([A-Za-z_]\w*|\d+)\s*(==|!=|<=|>=|<|>)\s*(.+?)\s*$", cond)
    if not m:
        # truthiness
        val = _lookup(cond.strip(), variables)
        return bool(val) and str(val).lower() not in ("0", "false", "")
    left, op, right = m.groups()

    def value(tok):
        tok = tok.strip()
        if (tok.startswith('"') and tok.endswith('"')) or (tok.startswith("'") and tok.endswith("'")):
            return tok[1:-1]
        if tok in variables:
            return variables[tok]
        return tok

    a, b = value(left), value(right)
    try:
        a, b = float(a), float(b)
    except (TypeError, ValueError):
        a, b = str(a), str(b)
    if op in ("==", "!=") and type(a) is not type(b):
        a, b = str(a), str(b)
    if ({isinstance(a, str), isinstance(b, str)} == {True, False}):
        a, b = str(a), str(b)
    return {
        "==": a == b,
        "!=": a != b,
        "<": a < b,
        "<=": a <= b,
        ">": a > b,
        ">=": a >= b,
    }[op]


def _lookup(token, variables):
    if token in variables:
        return variables[token]
    return token


class BreakLoop(Exception):
    pass


class ScriptRunner:
    def __init__(self, content, target_display=":2", stop_check=None, variables=None, logger=None):
        self.program = parse_script(content)
        self.target_display = target_display
        self.stop_check = stop_check
        self.variables = dict(variables or {})
        self.logger = logger
        self._x11 = None
        self.env = dict(**__import__("os").environ)
        self.env["DISPLAY"] = target_display

    def _open_input(self):
        """Prefer in-process XTest (no spawn per event); fall back to xdotool."""
        try:
            from afk_hub_x11 import X11Input
            self._x11 = X11Input(self.target_display)
        except Exception:
            self._x11 = None
            if self.logger:
                self.logger.warning("XTest tidak tersedia, fallback ke xdotool untuk display %s", self.target_display)

    def _stopped(self):
        return bool(self.stop_check and self.stop_check())

    def _run_xdotool(self, args):
        try:
            subprocess.run(["xdotool"] + args, env=self.env,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
        except Exception:
            if self.logger:
                self.logger.exception("xdotool gagal: %s", args)

    def _send(self, action, *args):
        if self._x11 is not None:
            getattr(self._x11, action)(*args)
            return
        if action == "click":
            button, x, y = args
            cmd = []
            if x is not None and y is not None:
                cmd += ["mousemove", str(x), str(y)]
            cmd += ["click", str(button)]
            self._run_xdotool(cmd)
        elif action == "move":
            self._run_xdotool(["mousemove", str(args[0]), str(args[1])])
        elif action == "key":
            self._run_xdotool(["key", str(args[0])])

    def _sleep(self, ms):
        deadline = time.monotonic() + ms / 1000.0
        while time.monotonic() < deadline:
            if self._stopped():
                return False
            time.sleep(min(0.05, max(0.0, deadline - time.monotonic())))
        return not self._stopped()

    def _exec_block(self, block):
        for inst in block:
            if self._stopped():
                return
            op = inst[0]
            if op == "CLICK":
                try:
                    self._send("click", "left", inst[1], inst[2])
                except Exception:
                    if self.logger:
                        self.logger.exception("Click gagal")
            elif op == "MOUSEMOVE":
                try:
                    self._send("move", inst[1], inst[2])
                except Exception:
                    if self.logger:
                        self.logger.exception("MouseMove gagal")
            elif op == "SLEEP":
                if not self._sleep(inst[1]):
                    return
            elif op == "SEND":
                _send_keys(inst[1], self._send, self.logger)
            elif op == "ASSIGN":
                self.variables[inst[1]] = _lookup(inst[2], self.variables)
            elif op == "IF":
                try:
                    cond = _eval_condition(inst[2], self.variables)
                except Exception:
                    cond = False
                if inst[1]:
                    cond = not cond
                if cond:
                    self._exec_block(inst[3])
            elif op == "LOOP":
                count, body = inst[1], inst[2]
                runs = 0
                while count is None or runs < count:
                    if self._stopped():
                        return
                    try:
                        self._exec_block(body)
                    except BreakLoop:
                        break
                    runs += 1
            elif op == "BREAK":
                raise BreakLoop()

    def run(self):
        self._open_input()
        try:
            self._exec_block(self.program)
        except BreakLoop:
            pass
        finally:
            if self._x11 is not None:
                self._x11.close()
                self._x11 = None


def run_ahk(script_content, target_display=":2", stop_check=None, logger=None):
    ScriptRunner(script_content, target_display, stop_check, logger=logger).run()


if __name__ == "__main__":
    if len(sys.argv) > 1:
        with open(sys.argv[1], "r", encoding="utf-8") as f:
            code = f.read()
        disp = sys.argv[2] if len(sys.argv) > 2 else ":2"
        run_ahk(code, disp)
