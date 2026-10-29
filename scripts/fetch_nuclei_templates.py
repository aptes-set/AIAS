"""下载 nuclei 官方模板 tarball 并解压到 /out（供镜像 COPY 固化）。"""
import io
import os
import tarfile
import urllib.request

URL = "https://github.com/projectdiscovery/nuclei-templates/archive/refs/heads/main.tar.gz"
OUT = os.environ.get("OUT", "/out")


def main() -> int:
    data = urllib.request.urlopen(URL, timeout=180).read()
    print("downloaded", len(data))
    tf = tarfile.open(fileobj=io.BytesIO(data), mode="r:gz")
    count = 0
    for member in tf.getmembers():
        parts = member.name.split("/", 1)
        if len(parts) < 2 or not parts[1]:
            continue
        member.name = parts[1]
        if member.name.startswith("..") or member.name.startswith("/"):
            continue
        tf.extract(member, OUT, filter="data")
        count += 1
    print("extracted", count)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
