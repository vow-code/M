#!/usr/bin/env python3
"""Vow v0: a tiny language with checked contracts and visible side effects."""
import copy, json, re, sys

class VowError(Exception):
    def __init__(self, kind, msg, line):
        super().__init__(f"line {line}: {kind} error: {msg}")
        self.kind, self.msg, self.line = kind, msg, line

TOKEN = re.compile(r'(?P<ws>[ \t\r]+|//[^\n]*)|(?P<nl>\n)|(?P<int>\d+)|(?P<str>"[^"\n]*")'
                   r'|(?P<name>[A-Za-z_]\w*)|(?P<op>->|==|!=|<=|>=|[-+*/<>=(){},:.])')
KEYWORDS = set("fn type uses requires ensures mut let var if else while return and or not true false".split())

def lex(src):
    out, line, pos = [], 1, 0
    while pos < len(src):
        m = TOKEN.match(src, pos)
        if not m:
            raise VowError("syntax", f"unexpected character {src[pos]!r}", line)
        kind, text, pos = m.lastgroup, m.group(), m.end()
        if kind == "nl":
            line += 1
        elif kind != "ws":
            if kind == "name" and text in KEYWORDS:
                kind = "kw"
            out.append((kind, text, line))
    out.append(("eof", "", line))
    return out

# ---------- parser: nodes are tuples (tag, line, ...) ----------
class Parser:
    LEVELS = [["or"], ["and"], ["==", "!=", "<", "<=", ">", ">="], ["+", "-"], ["*", "/"]]

    def __init__(self, src):
        self.t, self.i = lex(src), 0

    def peek(self): return self.t[self.i][1] if self.t[self.i][0] in ("op", "kw") else None
    def line(self): return self.t[self.i][2]

    def eat(self, text):
        if self.peek() == text:
            self.i += 1
            return True
        return False

    def need(self, text):
        if not self.eat(text):
            raise VowError("syntax", f"expected '{text}', found '{self.t[self.i][1]}'", self.line())

    def name(self):
        kind, text, line = self.t[self.i]
        if kind != "name":
            raise VowError("syntax", f"expected a name, found '{text}'", line)
        self.i += 1
        return text

    def seq(self, item, end):
        items = []
        while not self.eat(end):
            items.append(item())
            if not self.eat(","):
                self.need(end)
                break
        return items

    def field(self):
        n = self.name(); self.need(":")
        return (n, self.name())

    def param(self, muts):
        mutable = self.eat("mut")
        p = self.field()
        if mutable: muts.add(p[0])
        return p

    def program(self):
        types, fns = {}, {}
        while self.t[self.i][0] != "eof":
            line = self.line()
            if self.eat("type"):
                n = self.name(); self.need("{")
                table, value = types, self.seq(self.field, "}")
            else:
                self.need("fn")
                n = self.name(); self.need("(")
                muts = set()
                params = self.seq(lambda: self.param(muts), ")")
                ret = self.name() if self.eat("->") else None
                uses, req, ens = set(), [], []
                while True:
                    at = self.line()
                    if self.eat("uses"):
                        uses.add(self.name())
                        while self.eat(","): uses.add(self.name())
                    elif self.eat("requires"): req.append((at, self.expr()))
                    elif self.eat("ensures"): ens.append((at, self.expr()))
                    else: break
                table, value = fns, dict(line=line, params=params, muts=muts, ret=ret, uses=uses,
                                         requires=req, ensures=ens, body=self.block())
            if n in types or n in fns or n in BUILTINS:
                raise VowError("name", f"'{n}' is already defined", line)
            table[n] = value
        return types, fns

    def block(self):
        self.need("{")
        out = []
        while not self.eat("}"):
            out.append(self.statement())
        return out

    def statement(self):
        line = self.line()
        if self.peek() in ("let", "var"):
            kind = self.peek(); self.i += 1
            n = self.name(); self.need("=")
            return (kind, line, n, self.expr())
        if self.eat("if"):
            cond, then = self.expr(), self.block()
            other = []
            if self.eat("else"):
                other = [self.statement()] if self.peek() == "if" else self.block()
            return ("if", line, cond, then, other)
        if self.eat("while"):
            return ("while", line, self.expr(), self.block())
        if self.eat("return"):
            return ("return", line, None if self.peek() == "}" else self.expr())
        e = self.expr()
        if self.eat("="):
            if e[0] not in ("var_ref", "get"):
                raise VowError("syntax", "cannot assign to this expression", line)
            return ("assign", line, e, self.expr())
        return ("expr", line, e)

    def expr(self, level=0):
        if level == len(self.LEVELS):
            return self.unary()
        left = self.expr(level + 1)
        while self.peek() in self.LEVELS[level]:
            op, line = self.peek(), self.line(); self.i += 1
            left = ("bin", line, op, left, self.expr(level + 1))
        return left

    def unary(self):
        line = self.line()
        if self.eat("not"): return ("not", line, self.unary())
        if self.eat("-"): return ("bin", line, "-", ("lit", line, 0), self.unary())
        e = self.atom()
        while self.eat("."):
            e = ("get", line, e, self.name())
        return e

    def atom(self):
        kind, text, line = self.t[self.i]
        if self.eat("("):
            e = self.expr(); self.need(")")
            return e
        if self.eat("true"): return ("lit", line, True)
        if self.eat("false"): return ("lit", line, False)
        if kind == "int": self.i += 1; return ("lit", line, int(text))
        if kind == "str": self.i += 1; return ("lit", line, text[1:-1])
        n = self.name()
        if self.eat("("):
            return ("call", line, n, self.seq(self.expr, ")"))
        return ("var_ref", line, n)

# ---------- static checks: run before any code does ----------
BUILTINS = {"print": (1, {"Console"}), "db_save": (1, {"Database"}), "old": (1, set())}

def walk(node):
    if isinstance(node, tuple):
        if len(node) > 1 and isinstance(node[0], str) and isinstance(node[1], int):
            yield node
        for child in node: yield from walk(child)
    elif isinstance(node, list):
        for child in node: yield from walk(child)

def check(types, fns):
    errors = []
    known = {"Int", "Str", "Bool"} | set(types)
    for name, fields in types.items():
        for _, t in fields:
            if t not in known: errors.append(VowError("type", f"unknown type '{t}' in {name}", 1))
    for name, f in fns.items():
        for t in [t for _, t in f["params"]] + ([f["ret"]] if f["ret"] else []):
            if t not in known: errors.append(VowError("type", f"unknown type '{t}'", f["line"]))
        readonly = {p for p, _ in f["params"]} - f["muts"]
        for node in walk(f["body"]):
            if node[0] != "assign" or node[2][0] != "get": continue
            root = node[2]
            while root[0] == "get": root = root[2]
            if root[0] == "var_ref" and root[2] in readonly:
                errors.append(VowError("mutation", f"{name} changes '{root[2]}'; declare it 'mut {root[2]}'", node[1]))
        sections = [(f["body"], f["uses"], "body"),
                    ([e for _, e in f["requires"]], set(), "requires"),
                    ([e for _, e in f["ensures"]], set(), "ensures")]
        for code, allowed, where in sections:
            for node in walk(code):
                if node[0] != "call": continue
                _, line, callee, args = node
                if callee in fns: arity, effects = len(fns[callee]["params"]), fns[callee]["uses"]
                elif callee in types: arity, effects = len(types[callee]), set()
                elif callee in BUILTINS: arity, effects = BUILTINS[callee]
                else:
                    errors.append(VowError("name", f"unknown function '{callee}'", line)); continue
                if len(args) != arity:
                    errors.append(VowError("type", f"'{callee}' takes {arity} argument(s), got {len(args)}", line))
                if where != "body" and callee in fns and fns[callee]["muts"]:
                    errors.append(VowError("mutation", f"contracts cannot call '{callee}', it changes its arguments", line))
                if callee == "old" and where != "ensures":
                    errors.append(VowError("name", "old() is only allowed in ensures", line))
                for eff in sorted(effects - allowed):
                    fix = f"add 'uses {eff}' to {name}" if where == "body" else "contracts must be side-effect free"
                    errors.append(VowError("effect", f"'{callee}' uses {eff}; {fix}", line))
    if "main" not in fns:
        errors.append(VowError("name", "no 'main' function", 1))
    elif fns["main"]["params"]:
        errors.append(VowError("type", "'main' takes no parameters", fns["main"]["line"]))
    return errors

# ---------- interpreter ----------
class Record:
    def __init__(self, type_name, fields, readonly=False):
        self.type, self.fields, self.readonly = type_name, fields, readonly
    def __eq__(self, o): return isinstance(o, Record) and (self.type, self.fields) == (o.type, o.fields)
    def __str__(self): return f"{self.type}({', '.join(f'{k}: {show(v)}' for k, v in self.fields.items())})"

class Return(Exception):
    def __init__(self, value): self.value = value

def read_only(v):
    """A view of the same record that cannot be used to change it."""
    return Record(v.type, v.fields, True) if isinstance(v, Record) else v

def show(v):
    return ("true" if v else "false") if type(v) is bool else str(v)

def type_of(v):
    if isinstance(v, Record): return v.type
    return {int: "Int", str: "Str", bool: "Bool", type(None): "nothing"}[type(v)]

def expect(v, t, what, line):
    if type_of(v) != t:
        raise VowError("type", f"{what} must be {t}, got {type_of(v)}", line)
    return v

class Interp:
    def __init__(self, types, fns, out=print):
        self.types, self.fns, self.out = types, fns, out

    def call(self, name, args, line):
        if name == "print": self.out(show(args[0])); return None
        if name == "db_save": self.out(f"[db] saved {show(args[0])}"); return None
        if name in self.types:
            return Record(name, {f: expect(a, t, f"{name}.{f}", line)
                                 for (f, t), a in zip(self.types[name], args)})
        f = self.fns[name]
        env = {}
        for (p, t), a in zip(f["params"], args):
            expect(a, t, f"argument '{p}' of {name}", line)
            if p not in f["muts"]:
                a = read_only(a)
            elif isinstance(a, Record) and a.readonly:
                raise VowError("mutation", f"{name} needs to change '{p}', but the caller only has read access", line)
            env[p] = (a, False)
        for at, cond in f["requires"]:
            if not expect(self.eval(cond, env), "Bool", "requires", at):
                raise VowError("contract", f"requires failed in {name} (called from line {line})", at)
        # snapshot every old(...) before the body can change anything
        olds = {id(n): copy.deepcopy(self.eval(n[3][0], env))
                for _, e in f["ensures"] for n in walk(e) if n[0] == "call" and n[2] == "old"}
        entry = dict(env)
        result = None
        try:
            self.run(f["body"], dict(env))
        except Return as r:
            result = r.value
        if f["ret"]: expect(result, f["ret"], f"return value of {name}", f["line"])
        elif result is not None: raise VowError("type", f"{name} declares no return type", f["line"])
        for at, cond in f["ensures"]:
            post = {**entry, "result": (result, False)}
            if not expect(self.eval(cond, post, olds), "Bool", "ensures", at):
                raise VowError("contract", f"ensures failed in {name}", at)
        return result

    def run(self, stmts, env):
        local = set()
        inner = env
        for s in stmts:
            tag, line = s[0], s[1]
            if tag in ("let", "var"):
                if s[2] in inner: raise VowError("name", f"'{s[2]}' is already defined", line)
                value = self.eval(s[3], inner)
                if value is None: raise VowError("type", "there is no value to bind", line)
                inner[s[2]] = (value, tag == "var"); local.add(s[2])
            elif tag == "assign":
                target, value = s[2], self.eval(s[3], inner)
                if target[0] == "var_ref":
                    n = target[2]
                    if n not in inner or not inner[n][1]:
                        raise VowError("name", f"'{n}' is not a 'var', so it cannot change", line)
                    expect(value, type_of(inner[n][0]), n, line)
                    inner[n] = (value, True)
                else:
                    record = self.eval(target[2], inner)
                    self.eval(target, inner)  # field must exist
                    if record.readonly:
                        raise VowError("mutation", f"this {record.type} is read-only here", line)
                    expect(value, type_of(record.fields[target[3]]), target[3], line)
                    record.fields[target[3]] = value
            elif tag == "if":
                branch = s[3] if expect(self.eval(s[2], inner), "Bool", "if condition", line) else s[4]
                self.block(branch, inner)
            elif tag == "while":
                while expect(self.eval(s[2], inner), "Bool", "while condition", line):
                    self.block(s[3], inner)
            elif tag == "return":
                raise Return(None if s[2] is None else self.eval(s[2], inner))
            else:
                self.eval(s[2], inner)

    def block(self, stmts, env):
        """Run a nested block: new names stay inside, changes to outer vars stay."""
        child = dict(env)
        try:
            self.run(stmts, child)
        finally:
            for k in env: env[k] = child[k]

    def eval(self, e, env, olds=None):
        tag, line = e[0], e[1]
        ev = lambda x: self.eval(x, env, olds)
        if tag == "lit": return e[2]
        if tag == "var_ref":
            if e[2] not in env: raise VowError("name", f"unknown name '{e[2]}'", line)
            return env[e[2]][0]
        if tag == "get":
            r = ev(e[2])
            if not isinstance(r, Record) or e[3] not in r.fields:
                raise VowError("type", f"{type_of(r)} has no field '{e[3]}'", line)
            v = r.fields[e[3]]
            return read_only(v) if r.readonly else v
        if tag == "not": return not expect(ev(e[2]), "Bool", "'not' operand", line)
        if tag == "call":
            if e[2] == "old": return olds[id(e)]
            return self.call(e[2], [ev(a) for a in e[3]], line)
        op, a = e[2], ev(e[3])
        if op in ("and", "or"):
            expect(a, "Bool", f"'{op}' operand", line)
            if a == (op == "or"): return a
            return expect(ev(e[4]), "Bool", f"'{op}' operand", line)
        b = ev(e[4])
        if op in ("==", "!="):
            expect(b, type_of(a), f"right side of '{op}'", line)
            return (a == b) == (op == "==")
        want = "Str" if op == "+" and type_of(a) == "Str" else "Int"
        expect(a, want, f"left side of '{op}'", line); expect(b, want, f"right side of '{op}'", line)
        if op == "/":
            if b == 0: raise VowError("math", "division by zero", line)
            return a // b
        return {"+": lambda: a + b, "-": lambda: a - b, "*": lambda: a * b, "<": lambda: a < b,
                "<=": lambda: a <= b, ">": lambda: a > b, ">=": lambda: a >= b}[op]()

def run_source(src, out=print):
    """Return a list of errors; empty means the program ran cleanly."""
    try:
        types, fns = Parser(src).program()
        errors = check(types, fns)
        if errors: return errors
        Interp(types, fns, out).call("main", [], fns["main"]["line"])
    except VowError as e:
        return [e]
    except RecursionError:
        return [VowError("runtime", "recursion is too deep", 0)]
    return []

if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if a != "--json"]
    if len(args) != 1:
        sys.exit("usage: python3 vow.py program.vow [--json]")
    with open(args[0], encoding="utf-8") as fh:
        errors = run_source(fh.read())
    for e in errors:
        print(json.dumps({"line": e.line, "kind": e.kind, "message": e.msg})
              if "--json" in sys.argv else e, file=sys.stderr)
    sys.exit(1 if errors else 0)
