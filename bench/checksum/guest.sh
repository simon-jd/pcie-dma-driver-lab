#!/usr/bin/env bash
# Fresh paired boots of the same kernel and benchmark client, changing only the model.
set -euo pipefail
cd "$(dirname "$0")/../.."
out=$(realpath -m "${1:-checksum-boots}")
[[ ! -e "$out" ]] || { echo "use a new output directory" >&2; exit 1; }
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
git clone --quiet --no-hardlinks --no-checkout . "$tmp/lab"
cd "$tmp/lab"
git checkout --quiet --detach ae9d1a71c0eaef1fd9f5c561b16881bd451ad320
python3 scripts/fetch_kernel.py
python3 scripts/build_kernel.py --variant perf --jobs 4
python3 scripts/build_qemu.py --flavor release --jobs 4
python3 scripts/snapshot_build.py serial
git checkout --quiet --detach 56c8d976be4e968c5b62c4a66e636a0bf959a860
python3 scripts/build_qemu.py --flavor release --jobs 4
python3 scripts/snapshot_build.py four
taskset -c "${ALLOWED:-8-11,24-25,27}" python3 scripts/run_bench.py \
    --plan bench/crc.plan --builds serial,four --rounds 6 --configs noiommu \
    --vcpus "${VCPUS:-24,8,10}" --main-cpu "${MAIN_CPU:-25}" \
    --watch-cpus "${WATCH_CPUS:-8-11,24-25}" --out "$out"
python3 scripts/bench_compare.py "$out" --base serial --new four --config noiommu \
    --target zc64k-qd1,zc64k-qd8-batch
