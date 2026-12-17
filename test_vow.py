import unittest
from vow import run_source

def run(src):
    out = []
    return [e.kind for e in run_source(src, out.append)], out

class VowTests(unittest.TestCase):
    def test_runs(self):
        self.assertEqual(run('fn main() uses Console { var i = 0 while i < 3 { i = i + 1 } print(i) }'), ([], ["3"]))

    def test_hidden_effect_rejected_before_running(self):
        kinds, out = run('fn f(n: Str) -> Str { db_save(n) return n } fn main() uses Console { print("x") }')
        self.assertEqual((kinds, out), (["effect"], []))

    def test_effects_propagate(self):
        self.assertEqual(run('fn a() uses Console { print(1) } fn main() { a() }')[0], ["effect"])

    def test_requires(self):
        self.assertEqual(run('fn f(x: Int) requires x > 0 { } fn main() { f(0) }')[0], ["contract"])

    def test_ensures_with_old(self):
        src = 'type B { v: Int } fn f(mut b: B) ensures b.v == old(b.v) { b.v = b.v + 1 } fn main() { f(B(1)) }'
        self.assertEqual(run(src)[0], ["contract"])

    def test_missing_return(self):
        self.assertEqual(run('fn f() -> Int { } fn main() { f() }')[0], ["type"])

    def test_let_is_immutable(self):
        self.assertEqual(run('fn main() { let x = 1 x = 2 }')[0], ["name"])

    def test_bool_is_not_int(self):
        self.assertEqual(run('fn main() { let x = true + 1 }')[0], ["type"])

    def test_var_updates_inside_if(self):
        self.assertEqual(run('fn main() uses Console { var x = 1 if true { x = 2 } print(x) }')[1], ["2"])

    def test_mut_required_before_running(self):
        src = 'type B { v: Int } fn f(b: B) { b.v = 2 } fn main() uses Console { print(1) }'
        self.assertEqual(run(src), (["mutation"], []))

    def test_mut_changes_callers_record(self):
        src = 'type B { v: Int } fn f(mut b: B) { b.v = 2 } fn main() uses Console { let b = B(1) f(b) print(b.v) }'
        self.assertEqual(run(src), ([], ["2"]))

    def test_alias_cannot_bypass_mut(self):
        src = 'type B { v: Int } fn f(b: B) { let c = b c.v = 2 } fn main() { f(B(1)) }'
        self.assertEqual(run(src)[0], ["mutation"])

    def test_nested_record_is_read_only(self):
        src = ('type B { v: Int } type C { b: B } fn g(mut b: B) { b.v = 2 } '
               'fn f(c: C) { g(c.b) } fn main() { f(C(B(1))) }')
        self.assertEqual(run(src)[0], ["mutation"])

if __name__ == "__main__":
    unittest.main()
