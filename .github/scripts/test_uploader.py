"""Исполняемый bundle с заменой обеих сетевых границ на синтетические ответы."""

import os
import subprocess
import tempfile
from pathlib import Path
from unittest.mock import patch

import deploy


def probe():
    assert deploy.checksum(deploy.ACTION) == deploy.DIGEST
    script = deploy.ACTION.read_text("utf8")
    call = "(0, import_undici.fetch)"
    assert script.count(call) == 2
    marker = "synthetic-cookie-body"
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "test.mjs"
        path.write_text(
            script.replace(
                call,
                '(()=>({ok:false,status:403,statusText:"Forbidden",'
                'text:async()=>"synthetic-cookie-body"}))',
            ),
            "utf8",
        )
        values = {
            "username": "synthetic-email",
            "password": "synthetic-password",
            "addon-id": "23",
            "title": "Test",
            "branches": "26.9.5-26.9.5",
            "addon-files": "test.zip",
            "description": "Test",
        }
        env = {
            "PATH": os.environ["PATH"],
            "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
            **{"INPUT_" + k.upper(): v for k, v in values.items()},
        }
        raw = subprocess.run(["node", str(path)], capture_output=True, env=env, check=False)
        assert raw.returncode and marker.encode() in raw.stdout + raw.stderr
        with (
            patch.object(deploy, "ACTION", path),
            patch.object(deploy, "DIGEST", deploy.checksum(path)),
        ):
            try:
                deploy.invoke(values)
            except RuntimeError as error:
                assert marker not in str(error)
            else:
                raise AssertionError("Ошибка HTTP принята за успех")


if __name__ == "__main__":
    probe()
