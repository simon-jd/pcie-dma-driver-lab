#!/usr/bin/env python3
"""Check and time the model's actual x86 CRC32C routine, apart from KVM guest costs."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess as sp
import tempfile

BASE = "32bb3b65fd018cf24133af2b2bc1328c8dd767da"
FLAGS = ["-std=gnu11", "-O2", "-Wall", "-Wextra", "-Werror"]


def compile_model(sha, root):
    src = sp.check_output(["git", "show", f"{sha}:qemu/kdc_dma.c"], text=True)
    block = src.split("/* ---- CRC32C ---- */", 1)[1].split("#endif", 1)[0] + "#endif\n"
    (root / "device.h").write_text(block)
    exe = root / sha
    sp.run(["gcc", *FLAGS, "-I", root, Path(__file__).with_suffix(".c"), "-o", exe], check=True)
    sp.run([exe, "0", root / "unused"], check=True)
    return exe


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--baseline", default=BASE)
    cli.add_argument("--candidate", default="HEAD")
    cli.add_argument("--cpu", type=int, required=True)
    cli.add_argument("--baseline-only", action="store_true")
    args = cli.parse_args()
    os.sched_setaffinity(0, {args.cpu})
    cpu = next(l for l in Path("/proc/cpuinfo").read_text().splitlines() if l.startswith("model name"))
    print(json.dumps(dict(cpu=cpu.split(": ", 1)[1], core=args.cpu,
                          os=platform.freedesktop_os_release()["PRETTY_NAME"], kernel=platform.release(),
                          gcc=sp.check_output(["gcc", "--version"], text=True).splitlines()[0],
                          flags=FLAGS, seed=831)), flush=True)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        before = sp.check_output(["git", "rev-parse", args.baseline], text=True).strip()
        arms = [compile_model(before, root)]
        if not args.baseline_only:
            sha = sp.check_output(["git", "rev-parse", args.candidate], text=True).strip()
            if sha == before:
                raise ValueError("need distinct revisions")
            arms.append(compile_model(sha, root))
        expected = {}
        for pair in range(1 if args.baseline_only else 8):
            for length in (4096, 65536):
                for exe in (arms if pair % 2 == 0 else arms[::-1]):
                    out = root / "checksums"
                    row = json.loads(sp.check_output([exe, str(length), out]))
                    raw = out.read_bytes()
                    if raw != expected.setdefault(length, raw):
                        raise ValueError("different completion checksums")
                    print(json.dumps(dict(commit=exe.name, pair=pair, length=length,
                                          sha256=hashlib.sha256(raw).hexdigest(), **row)), flush=True)


if __name__ == "__main__":
    main()
