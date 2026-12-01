"""측정용 사본 경로 환경 변수 (12-01 P3 수집) — 비우면 운영 경로, 주면 그 경로."""
import os
import subprocess
import sys


def _val(env: dict) -> str:
    code = "from core.config import agent_config as c; print(c.RAW_DATA_QUEUE_DIR); print(c.CHROMA_WRITE_LOCK_PATH)"
    e = {k: v for k, v in os.environ.items() if k not in ("MINI_RAW_DATA_DIR", "MINI_CHROMA_LOCK_PATH")} | env
    return subprocess.run([sys.executable, "-c", code], env=e, capture_output=True, text=True, check=True).stdout.splitlines()


def test_default_and_override(tmp_path):
    d = _val({})
    assert d[0].endswith("raw_data_queue") and d[1].endswith(".chroma_write.lock")
    o = _val({"MINI_RAW_DATA_DIR": str(tmp_path / "raw"), "MINI_CHROMA_LOCK_PATH": str(tmp_path / "x.lock")})
    assert o == [str((tmp_path / "raw").resolve()), str(tmp_path / "x.lock")]
