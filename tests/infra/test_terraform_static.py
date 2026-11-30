"""Static checks of the Terraform (Lesson 12.1) WITHOUT terraform or AWS: every file parses, every module call
passes exactly the variables the module declares (none unknown, no required one missing), every var.X is
declared, every module.M.out exists. `terraform validate` in CI checks the AWS resource schemas on top.
Run:  pip install python-hcl2==5.1.1 && python -m pytest tests/infra -q"""
import glob
import os
import re

import pytest

hcl2 = pytest.importorskip("hcl2")
FILES = sorted(glob.glob("infra/terraform/**/*.tf", recursive=True))


def _load(f):
    with open(f) as fh:
        return hcl2.load(fh)


def _vars(d):
    names, required = set(), set()
    for f in glob.glob(os.path.join(d, "*.tf")):
        for blk in _load(f).get("variable", []):
            for k, body in blk.items():
                names.add(k)
                if "default" not in body:
                    required.add(k)
    return names, required


def _outputs(d):
    return {k for f in glob.glob(os.path.join(d, "*.tf")) for blk in _load(f).get("output", []) for k in blk}


@pytest.mark.parametrize("f", FILES)
def test_parses_and_references(f):
    h = _load(f)
    text = open(f).read()
    declared, _ = _vars(os.path.dirname(f))
    assert set(re.findall(r"\bvar\.([a-z_0-9]+)", text)) <= declared
    sources = {}
    for blk in h.get("module", []):
        for name, body in blk.items():
            src = os.path.normpath(os.path.join(os.path.dirname(f), body["source"]))
            sources[name] = src
            names, required = _vars(src)
            args = set(body) - {"source"}
            assert not args - names, f"{name}: unknown arguments {args - names}"
            assert not required - args, f"{name}: missing {required - args}"
    for m, out in re.findall(r"module\.([a-z_]+)\.([a-z_]+)", text):
        assert out in _outputs(sources[m]), f"module.{m}.{out} is not an output"
