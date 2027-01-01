import json
import pathlib
import shutil
import sys
import time

if sys.argv[1] == "schema":
    print(json.dumps(json.loads(pathlib.Path("schema.json").read_text())))
    sys.exit()
manifest = json.load(sys.stdin)
if manifest["name"] == "full":
    sys.exit("port: no free port")
if manifest["name"] == "endless":
    time.sleep(60)
if manifest["name"] == "taken":
    sys.exit("name: is already served")
role = pathlib.Path(sys.argv[3]) / f"web-app-cst-{manifest['name']}"
if role.exists():
    if "--force" not in sys.argv:
        sys.exit(f"target: {role} exists")
    shutil.rmtree(role)
role.mkdir(parents=True)
(role / "manifest.json").write_text(json.dumps(manifest))
shutil.copy("release.txt", role)
print(role)
