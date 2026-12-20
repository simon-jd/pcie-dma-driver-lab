#!/usr/bin/env python3
"""Re-evaluate the two TCG guests from a paired workflow ZIP without booting."""
import argparse
import json
from pathlib import Path
import re
import sys
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from run_vm import CLIENT_CASES, check_output

MODELS = {
    "serial": "ae9d1a71c0eaef1fd9f5c561b16881bd451ad320",
    "four": "a784c3a4a7a4e44ac2f99ccecb6095f6326134dd",
}


def hashes(archive, name, count):
    lines = archive.read(name).decode().splitlines()
    if len(lines) != count or not all(re.fullmatch(r"[0-9a-f]{64}  .+", s) for s in lines):
        raise ValueError(f"invalid checksum list in {name}")
    return [line[:64] for line in lines]


def check_guest(archive, arm):
    if archive.read(f"{arm}-commit.txt").decode().strip() != MODELS[arm]:
        raise ValueError(f"{arm}: unexpected revision")
    guest = hashes(archive, f"{arm}-guest.sha256", 3)
    run = json.loads(archive.read(f"{arm}/run.json"))
    settings = dict(kernel="kasan", accel="tcg", qemu="asan", iommu=True,
                    iothreads=0, mutant=None, kernel_sha256=guest[0], client_sha256=guest[1])
    for key, expected in settings.items():
        if run[key] != expected:
            raise ValueError(f"{arm}: unexpected {key}")
    serial = archive.read(f"{arm}/serial.log").decode()
    stderr = archive.read(f"{arm}/qemu-stderr.log").decode()
    problems, details = check_output(serial, stderr, True, kernel="kasan")
    if run.get("timed_out"):
        problems.append("timeout after 3600s")
    elif run["returncode"]:
        problems.append(f"QEMU exit status {run['returncode']}")
    cases = re.findall(r"kdc_test: PASS (\w+) \((\d+) ms\)", serial)
    elapsed = dict(cases)
    if len(cases) != len(elapsed) or (not problems and len(cases) != CLIENT_CASES):
        raise ValueError(f"{arm}: missing or duplicate client results")
    details.update(cases=[list(case) for case in cases], problems=problems, passed=not problems)
    for key, observed in details.items():
        if run[key] != observed:
            raise ValueError(f"{arm}: recorded {key} disagrees with logs")
    status = archive.read(f"{arm}-status.txt").decode().strip()
    if status != f"{arm} exit {int(bool(problems))}":
        raise ValueError(f"{arm}: exit code disagrees with logs")
    print(f"{arm} {len(cases)}/{CLIENT_CASES} client cases")
    print(archive.read(f"{arm}-usage.txt").decode().strip())
    for name in ("fault_injection", "removal_orderly", "removal_surprise"):
        print(name, elapsed[name] + " ms" if name in elapsed else "no pass recorded")
    for problem in problems:
        print(problem)
    return not problems


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", nargs="?", type=Path,
                        default=ROOT / "results/checksum/tcg-asan-pair.zip")
    with ZipFile(parser.parse_args().archive) as archive:
        if len(set(archive.namelist())) != len(archive.namelist()):
            raise ValueError("ambiguous duplicate archive member")
        if archive.read("serial-guest.sha256") != archive.read("four-guest.sha256"):
            raise ValueError("different guest kernel, client or initramfs")
        serial, four = (hashes(archive, f"{arm}-model.sha256", 2) for arm in MODELS)
        if any(a == b for a, b in zip(serial, four)):
            raise ValueError("model source and QEMU binary must each differ")
        outcomes = [check_guest(archive, arm) for arm in MODELS]
    return 0 if all(outcomes) else 1


if __name__ == "__main__":
    sys.exit(main())
