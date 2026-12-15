"""Исполняемая сборка загрузчика с заменой обеих сетевых границ на синтетические ответы."""

import json
import os
import subprocess
import tempfile
from pathlib import Path
from unittest.mock import patch

import deploy
import package_addon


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
            "branches": deploy.branches(),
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

        upload_denied = """((url,req)=>{
          if(url.endsWith('/login')) return {
            ok:true,headers:new import_undici.Headers({'set-cookie':'ankiweb=test-cookie'}),
            bytes:async()=>new Uint8Array([8,1])};
          if(!req.headers.cookie.includes('ankiweb=test-cookie')||
             !req.headers.referer.endsWith('?id=23')) throw Error('ID');
          return {ok:false,status:403,statusText:"Forbidden",
                  text:async()=>"synthetic-upload-body",
                  bytes:async()=>new Uint8Array([8,23])}})"""
        values["addon-files"] = str(path)
        path.write_text(script.replace(call, upload_denied), "utf8")
        with (
            patch.object(deploy, "ACTION", path),
            patch.object(deploy, "DIGEST", deploy.checksum(path)),
        ):
            try:
                deploy.invoke(values)
            except RuntimeError as error:
                assert "synthetic-upload-body" not in str(error)
            else:
                raise AssertionError("Ошибка загрузки принята за успех")

        # Синтетические ответы Protobuf проходят через штатный код разбора, включая cookie.
        fake = """((url,req)=>{
          if(url.endsWith('/login')) return {
            ok:true,headers:new import_undici.Headers({'set-cookie':'ankiweb=test-cookie'}),
            bytes:async()=>new Uint8Array([8,1])};
          if(!req.headers.cookie.includes('ankiweb=test-cookie')||
             !req.headers.referer.endsWith('?id=23')) throw Error('ID');
          const branches=fromBinary(UploadAddonRequestSchema,req.body).info.branches;
          const limits=branches.map(b=>[b.minVersion,b.maxVersion]);
          if(JSON.stringify(limits)!=="EXPECTED") throw Error("Диапазон AnkiWeb");
          return {ok:true,bytes:async()=>new Uint8Array([8,23])}})"""
        fake = fake.replace("EXPECTED", json.dumps([package_addon.bounds()], separators=(",", ":")))
        values["addon-files"] = str(path)
        for returned in (23, 24):
            path.write_text(script.replace(call, fake.replace("[8,23]", f"[8,{returned}]")), "utf8")
            with (
                patch.object(deploy, "ACTION", path),
                patch.object(deploy, "DIGEST", deploy.checksum(path)),
            ):
                if returned == 23:
                    deploy.invoke(values)
                else:
                    try:
                        deploy.invoke(values)
                    except RuntimeError:
                        continue
                    raise AssertionError("Чужой ID принят за успех")


if __name__ == "__main__":
    probe()
