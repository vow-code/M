#!/usr/bin/env python3
"""Vow v0: a tiny language with checked contracts and visible side effects."""
import copy, json, operator, re, sys

class VowError(Exception):
    def __init__(self, kind, msg, line):
        super().__init__(f"line {line}: {kind} error: {msg}")
        self.kind, self.msg, self.line = kind, msg, line

TOKEN = re.compile(r'(?P<ws>[ \t\r]+|//[^\n]*)|(?P<nl>\n)|(?P<int>\d+)|(?P<str>"[^"\n]*")'
                   r'|(?P<name>[A-Za-z_]\w*)|(?P<op>->|==|!=|<=|>=|[-+*/<>=(){},:.\[\]])')
KEYWORDS = set("fn type uses requires ensures mut let var if else while for in return and or not true false".split())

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

    def type_name(self):
        n = self.name()
        if n != "List":
            return n
        self.need("[")
        inner = self.type_name(); self.need("]")
        return f"List[{inner}]"

    def field(self):
        n = self.name(); self.need(":")
        return (n, self.type_name())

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
                ret = self.type_name() if self.eat("->") else None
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
            n = self.name()
            declared = self.type_name() if self.eat(":") else None
            self.need("=")
            return (kind, line, n, self.expr(), declared)
        if self.eat("for"):
            n = self.name(); self.need("in")
            return ("for", line, n, self.expr(), self.block())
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
        while self.peek() in (".", "["):
            if self.eat("."):
                e = ("get", line, e, self.name())
            else:
                self.need("[")
                e = ("index", line, e, self.expr()); self.need("]")
        return e

    def atom(self):
        kind, text, line = self.t[self.i]
        if self.eat("("):
            e = self.expr(); self.need(")")
            return e
        if self.eat("["):
            return ("list", line, self.seq(self.expr, "]"))
        if self.eat("true"): return ("lit", line, True)
        if self.eat("false"): return ("lit", line, False)
        if kind == "int": self.i += 1; return ("lit", line, int(text))
        if kind == "str": self.i += 1; return ("lit", line, text[1:-1])
        n = self.name()
        if self.eat("("):
            return ("call", line, n, self.seq(self.expr, ")"))
        return ("var_ref", line, n)

# ---------- static checks: run before any code does ----------
BUILTINS = {"len": (1, set()), "range": (1, set()), "print": (1, {"Console"}), "db_save": (1, {"Database"}), "old": (1, set())}

def walk(node):
    if isinstance(node, tuple):
        if len(node) > 1 and isinstance(node[0], str) and isinstance(node[1], int):
            yield node
        for child in node: yield from walk(child)
    elif isinstance(node, list):
        for child in node: yield from walk(child)

class Checker:
    """Works out the type of every expression before the program runs."""
    def __init__(self, types, fns):
        self.types, self.fns, self.errors = types, fns, []

    def error(self, kind, msg, line):
        self.errors.append(VowError(kind, msg, line))

    def require(self, expr, want, what, scope):
        got = self.infer(expr, scope, want)
        if got and want and got != want:
            self.error("type", f"{what} must be {want}, got {got}", expr[1])

    def known(self, t, line):
        while t.startswith("List["):
            t = t[5:-1]
        if t not in {"Int", "Str", "Bool"} and t not in self.types:
            self.error("type", f"unknown type '{t}'", line)

    def run(self):
        for name, fields in self.types.items():
            if len(dict(fields)) != len(fields): self.error("name", f"{name} repeats a field", 1)
            for _, t in fields: self.known(t, 1)
        for name, f in self.fns.items():
            self.function(name, f)
        if "main" not in self.fns:
            self.error("name", "no 'main' function", 1)
        elif self.fns["main"]["params"]:
            self.error("type", "'main' takes no parameters", self.fns["main"]["line"])
        return self.errors

    def function(self, name, f):
        self.name, self.fn = name, f
        for t in [t for _, t in f["params"]] + ([f["ret"]] if f["ret"] else []):
            self.known(t, f["line"])
        if len(dict(f["params"])) != len(f["params"]):
            self.error("name", f"{name} repeats a parameter", f["line"])
        scope = {p: (t, False) for p, t in f["params"]}   # name -> (type, is_var)
        self.where, self.allowed = "requires", set()
        for at, cond in f["requires"]: self.require(cond, "Bool", "requires", scope)
        self.where, self.allowed = "body", f["uses"]
        self.block(f["body"], scope)
        if f["ret"] and not self.returns(f["body"]):
            self.error("type", f"{name} must return {f['ret']} on every path", f["line"])
        self.where, self.allowed = "ensures", set()
        post = dict(scope)
        if f["ret"]: post["result"] = (f["ret"], False)
        for at, cond in f["ensures"]: self.require(cond, "Bool", "ensures", post)

    def returns(self, stmts):
        return any(s[0] == "return" or (s[0] == "if" and self.returns(s[3]) and self.returns(s[4]))
                   for s in stmts)

    def block(self, stmts, outer):
        scope = dict(outer)
        for s in stmts:
            tag, line = s[0], s[1]
            if tag in ("let", "var"):
                if s[2] in scope: self.error("name", f"'{s[2]}' is already defined", line)
                declared = s[4]
                if declared:
                    self.known(declared, line)
                    self.require(s[3], declared, s[2], scope)
                scope[s[2]] = (declared or self.infer(s[3], scope), tag == "var")
            elif tag == "for":
                if s[2] in scope: self.error("name", f"'{s[2]}' is already defined", line)
                t = self.infer(s[3], scope)
                if t and not t.startswith("List["):
                    self.error("type", f"'for' needs a List, got {t}", line)
                    t = None
                self.block(s[4], {**scope, s[2]: (t and t[5:-1], False)})
            elif tag == "assign":
                self.assign(s[2], s[3], scope, line)
            elif tag == "if":
                self.require(s[2], "Bool", "if condition", scope)
                self.block(s[3], scope); self.block(s[4], scope)
            elif tag == "while":
                self.require(s[2], "Bool", "while condition", scope)
                self.block(s[3], scope)
            elif tag == "return":
                want = self.fn["ret"]
                if s[2] is None:
                    if want: self.error("type", f"{self.name} must return {want}", line)
                elif not want:
                    self.error("type", f"{self.name} declares no return type", line)
                else:
                    self.require(s[2], want, f"return value of {self.name}", scope)
            else:
                self.infer(s[2], scope, void_ok=True)

    def assign(self, target, value, scope, line):
        if target[0] == "var_ref":
            n = target[2]
            if n not in scope or not scope[n][1]:
                self.error("name", f"'{n}' is not a 'var', so it cannot change", line)
            self.require(value, scope.get(n, (None,))[0], n, scope)
            return
        self.require(value, self.infer(target, scope), target[3], scope)
        root = target
        while root[0] in ("get", "index"): root = root[2]
        readonly = {p for p, _ in self.fn["params"]} - self.fn["muts"]
        if root[0] == "var_ref" and root[2] in readonly:
            self.error("mutation", f"{self.name} changes '{root[2]}'; declare it 'mut {root[2]}'", line)

    def infer(self, e, scope, want=None, void_ok=False):
        """Return the type of e, or None if it is already known to be wrong."""
        tag, line = e[0], e[1]
        if tag == "lit": return {int: "Int", str: "Str", bool: "Bool"}[type(e[2])]
        if tag == "var_ref":
            if e[2] not in scope:
                self.error("name", f"unknown name '{e[2]}'", line); return None
            return scope[e[2]][0]
        if tag == "get":
            t = self.infer(e[2], scope)
            if t is None: return None
            fields = dict(self.types.get(t, []))
            if e[3] not in fields:
                self.error("type", f"{t} has no field '{e[3]}'", line); return None
            return fields[e[3]]
        if tag == "list":
            item = want[5:-1] if want and want.startswith("List[") else None
            for x in e[2]:
                if item: self.require(x, item, "list item", scope)
                else: item = self.infer(x, scope)
            if not item:
                if not e[2]: self.error("type", "cannot tell the type of [], write it as 'let x: List[Int] = []'", line)
                return None
            return f"List[{item}]"
        if tag == "index":
            t = self.infer(e[2], scope)
            self.require(e[3], "Int", "list index", scope)
            if t and not t.startswith("List["):
                self.error("type", f"cannot index {t}", line); return None
            return t and t[5:-1]
        if tag == "not":
            self.require(e[2], "Bool", "'not' operand", scope); return "Bool"
        if tag == "call":
            return self.call(e, scope, void_ok)
        op, left, right = e[2], e[3], e[4]
        if op in ("and", "or"):
            self.require(left, "Bool", f"'{op}' operand", scope)
            self.require(right, "Bool", f"'{op}' operand", scope)
            return "Bool"
        t = self.infer(left, scope, want if op == "+" else None)
        if op in ("==", "!="):
            self.require(right, t, f"right side of '{op}'", scope); return "Bool"
        joinable = t == "Str" or (t or "").startswith("List[")
        operand = t if op == "+" and joinable else "Int"
        if t and t != operand:
            self.error("type", f"left side of '{op}' must be {operand}, got {t}", line)
        self.require(right, operand, f"right side of '{op}'", scope)
        return "Bool" if op in ("<", "<=", ">", ">=") else operand

    def call(self, e, scope, void_ok):
        _, line, callee, args = e
        params, result, effects = None, None, set()
        if callee in self.fns:
            f = self.fns[callee]
            params, result, effects = [t for _, t in f["params"]], f["ret"], f["uses"]
            if self.where != "body" and f["muts"]:
                self.error("mutation", f"contracts cannot call '{callee}', it changes its arguments", line)
        elif callee in self.types:
            params, result = [t for _, t in self.types[callee]], callee
        elif callee in BUILTINS:
            arity, effects = BUILTINS[callee]
            params = [None] * arity
        else:
            self.error("name", f"unknown function '{callee}'", line)
            return None
        if len(args) != len(params):
            self.error("type", f"'{callee}' takes {len(params)} argument(s), got {len(args)}", line)
            return result
        got = [self.require(a, t, f"argument {i + 1} of {callee}", scope) if t else self.infer(a, scope)
               for i, (a, t) in enumerate(zip(args, params))]
        if callee == "range":
            if got[0] and got[0] != "Int": self.error("type", f"range needs an Int, got {got[0]}", line)
            return "List[Int]"
        if callee == "len":
            if got[0] and got[0] != "Str" and not got[0].startswith("List["):
                self.error("type", f"len needs a List or Str, got {got[0]}", line)
            return "Int"
        if callee == "old":
            if self.where != "ensures": self.error("name", "old() is only allowed in ensures", line)
            return got[0]
        for eff in sorted(effects - self.allowed):
            fix = f"add 'uses {eff}' to {self.name}" if self.where == "body" else "contracts must be side-effect free"
            self.error("effect", f"'{callee}' uses {eff}; {fix}", line)
        if result is None and not void_ok:
            self.error("type", f"'{callee}' returns no value", line)
        return result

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
    if isinstance(v, tuple): return tuple(read_only(x) for x in v)
    return Record(v.type, v.fields, True) if isinstance(v, Record) else v

def show(v):
    if isinstance(v, tuple): return "[" + ", ".join(show(x) for x in v) + "]"
    return ("true" if v else "false") if type(v) is bool else str(v)

class Interp:
    def __init__(self, types, fns, out=print):
        self.types, self.fns, self.out = types, fns, out

    def call(self, name, args, line):
        if name == "len": return len(args[0])
        if name == "range": return tuple(range(args[0]))
        if name == "print": self.out(show(args[0])); return None
        if name == "db_save": self.out(f"[db] saved {show(args[0])}"); return None
        if name in self.types:
            return Record(name, {f: a for (f, _), a in zip(self.types[name], args)})
        f = self.fns[name]
        env = {}
        for (p, _), a in zip(f["params"], args):
            if p not in f["muts"]:
                a = read_only(a)
            elif isinstance(a, Record) and a.readonly:
                raise VowError("mutation", f"{name} needs to change '{p}', but the caller only has read access", line)
            env[p] = (a, False)
        for at, cond in f["requires"]:
            if not self.eval(cond, env):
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
        for at, cond in f["ensures"]:
            post = {**entry, "result": (result, False)}
            if not self.eval(cond, post, olds):
                raise VowError("contract", f"ensures failed in {name}", at)
        return result

    def run(self, stmts, env):
        for s in stmts:
            tag, line = s[0], s[1]
            if tag in ("let", "var"):
                env[s[2]] = (self.eval(s[3], env), tag == "var")
            elif tag == "assign":
                target, value = s[2], self.eval(s[3], env)
                if target[0] == "var_ref":
                    env[target[2]] = (value, True)
                else:
                    record = self.eval(target[2], env)
                    if record.readonly:
                        raise VowError("mutation", f"this {record.type} is read-only here", line)
                    record.fields[target[3]] = value
            elif tag == "if":
                self.block(s[3] if self.eval(s[2], env) else s[4], env)
            elif tag == "while":
                while self.eval(s[2], env):
                    self.block(s[3], env)
            elif tag == "for":
                for item in self.eval(s[3], env):
                    child = {**env, s[2]: (item, False)}
                    try:
                        self.run(s[4], child)
                    finally:
                        for k in env: env[k] = child[k]
            elif tag == "return":
                raise Return(None if s[2] is None else self.eval(s[2], env))
            else:
                self.eval(s[2], env)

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
        if tag == "var_ref": return env[e[2]][0]
        if tag == "get":
            r = ev(e[2])
            v = r.fields[e[3]]
            return read_only(v) if r.readonly else v
        if tag == "list": return tuple(ev(x) for x in e[2])
        if tag == "index":
            items, i = ev(e[2]), ev(e[3])
            if not 0 <= i < len(items):
                raise VowError("index", f"index {i} is outside a list of length {len(items)}", line)
            return items[i]
        if tag == "not": return not ev(e[2])
        if tag == "call":
            if e[2] == "old": return olds[id(e)]
            return self.call(e[2], [ev(a) for a in e[3]], line)
        op, a = e[2], ev(e[3])
        if op == "and": return a and ev(e[4])
        if op == "or": return a or ev(e[4])
        b = ev(e[4])
        if op == "/":
            if b == 0: raise VowError("math", "division by zero", line)
            return a // b
        return OPERATORS[op](a, b)

OPERATORS = {"+": operator.add, "-": operator.sub, "*": operator.mul, "==": operator.eq, "!=": operator.ne,
             "<": operator.lt, "<=": operator.le, ">": operator.gt, ">=": operator.ge}

def run_source(src, out=print):
    """Return a list of errors; empty means the program ran cleanly."""
    try:
        types, fns = Parser(src).program()
        errors = Checker(types, fns).run()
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
