#!/usr/bin/env bash
# A2 — run the regression suite under Python 3.12 in a Linux environment.
#
# WSL has no pip and no passwordless sudo, so the dependencies come from two
# staging directories installed from the development machine as cp312 manylinux
# wheels: build/pkg (what the Lambda package ships) and a scratch directory with
# the test-only extras the checkpoints need but Lambda does not (httpx, boto3,
# lightgbm, scikit-learn, matplotlib, huggingface_hub).
#
# Artefacts are written to a COPY of data/, so a Linux run cannot disturb the
# artefacts whose bytes A1 verified against S3.
#
#   bash scripts/a2_linux_suite.sh <scratch-dir>
set -u

ROOT="/mnt/c/Users/KIIT/Desktop/AI_Proj/Winterhacks"
SCRATCH="${1:?usage: a2_linux_suite.sh <scratch-dir>}"
EXTRA="${SCRATCH}/testextra"
DATA="/tmp/gtdata"

rm -rf "${DATA}"
mkdir -p "${DATA}"
cp "${ROOT}"/data/*.parquet "${DATA}/"

export PYTHONPATH="${ROOT}/build/pkg:${EXTRA}"
export GATETIME_DATA="${DATA}"
cd "${ROOT}" || exit 1

echo "python: $(python3.12 -V 2>&1)"
python3.12 - <<'PY'
import numpy, pandas, pyarrow, sys
print("pandas", pandas.__version__, "numpy", numpy.__version__,
      "pyarrow", pyarrow.__version__, "on", sys.version.split()[0])
PY

fail=0
for s in 00_setup_check 11_checkpoint_T1 12_checkpoint_T2_1 13_checkpoint_T2_2 \
         14_checkpoint_T2_3 15_checkpoint_T2_4 16_checkpoint_T3 \
         17_checkpoint_A1 18_checkpoint_A2; do
    out="$(python3.12 "scripts/${s}.py" 2>&1)"
    code=$?
    fails="$(printf '%s' "${out}" | grep -c '\[FAIL\]')"
    printf '%-24s exit=%s fails=%s\n' "${s}" "${code}" "${fails}"
    if [ "${code}" != "0" ] || [ "${fails}" != "0" ]; then
        fail=1
        printf '%s\n' "${out}" | grep -E '\[FAIL\]|Error|Traceback' | head -6
    fi
done

echo
if [ "${fail}" = "0" ]; then
    echo "LINUX SUITE GREEN under python3.12"
else
    echo "LINUX SUITE HAS FAILURES"
fi
exit "${fail}"
