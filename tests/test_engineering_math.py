import unittest

from notebook_export.engineering_math import analyze, declarations, unit


class MathTests(unittest.TestCase):
    def test_explicit_units_and_bernoulli(self):
        units = declarations(r"$\phi$ is velocity potential. $p$ is pressure.", {r"\rho":"kg/m^3", "V":"m/s"})
        good, bad = analyze([r"p+\frac12\rho V^2=p_0", r"\phi+\frac{1}{2}\rho V^2=p_0"], units)
        self.assertFalse(good["issues"])
        self.assertIn("dimensions", good["checks"])
        self.assertIn("incompatible", str(bad["issues"]))
        self.assertFalse(analyze([r"\phi+p=q"])[0]["issues"])
        self.assertEqual(unit("Pa"), unit("kg/m/s^2"))

    def test_rearrangement_and_expansion(self):
        for expr in [r"F=ma\Rightarrow a=\frac{F}{m}", r"z=(x+y)^2=x^2+2xy+y^2"]:
            self.assertFalse(analyze([expr])[0]["issues"])
        for expr in [r"F=ma\Rightarrow a=Fm", r"z=(x+y)^2=x^2-2xy+y^2"]:
            self.assertTrue(analyze([expr])[0]["issues"])

    def test_numeric_and_units(self):
        rows = analyze([r"d=1\text{ km}", r"t=10\mathrm{s}", r"v=d/t", r"v=100\text{ m/s}"])
        self.assertFalse(any(r["issues"] for r in rows), rows)
        self.assertIn("substitution", rows[-1]["checks"])
        self.assertTrue(analyze(["x=3", "y=4", "z=x+y", "z=6"])[-1]["issues"])
        self.assertTrue(analyze([r"2\text{ m}+3\text{ s}=5\text{ m}"])[0]["issues"])

    def test_calculus(self):
        self.assertFalse(analyze([r"\int 3x^2\,dx=x^3+C"])[0]["issues"])
        self.assertTrue(analyze([r"\int x^2dx=x^2/2+C"])[0]["issues"])
        self.assertTrue(analyze([r"F=\int 2x\,dx", r"F=x^3+C"])[1]["issues"])

    def test_symbol_and_direction_changes(self):
        for a, b in [(r"V_1=2", "V_l=2"), ("r_0=3", "r=3"),
                     (r"\vec{V}=u", "V=u"), (r"\hat{i}=x", "i=x")]:
            self.assertTrue(analyze([a, b])[1]["issues"])
        self.assertFalse(analyze(["r_0=r", "r=r_0"])[1]["issues"])

    def test_reject_unsafe_or_unbounded(self):
        for expr in [r"x=\input{foo}", "x=1/0", "x=(a+b+c+d+e+f)^9", "x=2^{1000000}",
                     "x=" + "("*1000, "x=__import__('os')", r"x=\int_0^1 x\,dx"]:
            self.assertEqual(analyze([expr])[0]["status"], "unsupported", expr)

    def test_derivation_continuations(self):
        good = analyze([r"\frac{dp}{dr}=2r", r"p(r)=r^2+C"])
        self.assertIn("derivative to integral", good[1]["checks"])
        self.assertFalse(good[1]["issues"])
        bad = analyze([r"\frac{dp}{dr}=r^2", r"=r", r"p(r)=r^3+C"])
        self.assertTrue(bad[1]["issues"])
        self.assertTrue(bad[2]["issues"])
        self.assertTrue(analyze(["F=ma", "m=Fa"])[1]["issues"])
        self.assertFalse(analyze(["F=ma", "m=F/a"])[1]["issues"])

    def test_quantity_conversion_rounding_and_components(self):
        a, b = analyze([r"\dot{m}=7201\text{ kg/hr}\rightarrow\boxed{2.00\text{ kg/sec}}",
                        r"\dot{m}=7201\text{ kg/hr}\rightarrow\boxed{20.00\text{ kg/sec}}"])
        self.assertEqual(a["checks"], ["unit conversion"])
        self.assertFalse(a["issues"])
        self.assertTrue(b["issues"])
        rows = analyze([r"V_1=30\text{ kph }\hat{i}", r"V_2=10\text{ kph }\hat{i}",
                        r"W=V_1-V_2=40\text{ kph }\hat{i}"])
        self.assertIn("Numerical substitution", str(rows[2]["issues"]))

    def test_partial_dimensions_order_and_sign_reversal(self):
        units = {"q":"kg", "t":"s", "v":"m/s"}
        good, bad, order = analyze([
            r"\frac{\partial q}{\partial t}=2\mathrm{kg/s}",
            r"\frac{\partial^2 q}{\partial t^2}=v",
            r"\frac{\partial^{2} q}{\partial t}=b"], units)
        self.assertEqual(good["checks"], ["dimensions"])
        self.assertIn("incompatible", str(bad["issues"]))
        self.assertIn("order differs", str(order["issues"]))
        a = r"\frac{\partial T}{\partial y}=(T_2-T_1)/h"
        b = r"\frac{\partial T}{\partial y}=(T_1-T_2)/h=k"
        self.assertIn("opposite signs", str(analyze([a,b])[-1]["issues"]))
        self.assertFalse(analyze([a,b.replace("partial y","partial x")])[-1]["issues"])
        self.assertFalse(analyze([a,a])[-1]["issues"])
        self.assertIn("opposite signs", str(analyze([b,a])[-1]["issues"]))
        second = analyze([r"\frac{\partial^{2} q}{\partial t^2}=v"], units)[0]
        self.assertIn("incompatible", str(second["issues"]))
        bad = analyze([r"\frac{\partial^{2 q}{\partial t^2}=v"])[0]
        self.assertEqual(bad["status"],"unsupported")
