"""Check release package identity, metadata and wheel repeatability."""
from pathlib import Path
import hashlib
import gzip
import os
import io
import sys
import zipfile
import tarfile
from email.parser import BytesParser

def normalize_sdist(path):
    # Set deterministic archive metadata while preserving file bytes and executable bits.
    # setuptools includes variable tar/gzip timestamps even with SOURCE_DATE_EPOCH.
    epoch=int(os.environ["SOURCE_DATE_EPOCH"])
    out=io.BytesIO()
    with tarfile.open(path,"r:gz") as source:
        with gzip.GzipFile(filename="",mode="wb",fileobj=out,mtime=epoch) as compressed:
            with tarfile.open(fileobj=compressed,mode="w",format=tarfile.PAX_FORMAT) as target:
                for member in sorted(source.getmembers(),key=lambda m:m.name):
                    if not (member.isdir() or member.isfile()):
                        raise ValueError("Unexpected sdist entry type.")
                    member.uid=member.gid=0
                    member.uname=member.gname=""
                    member.mtime=epoch
                    member.pax_headers={}
                    member.mode=0o755 if member.isdir() or member.mode&0o111 else 0o644
                    target.addfile(member,source.extractfile(member) if member.isfile() else None)
    path.write_bytes(out.getvalue())

def main():
    left,right=map(Path,sys.argv[1:3])
    for directory in (left,right):
        normalize_sdist(next(directory.glob('*.tar.gz')))
    files=sorted(left.iterdir())
    assert len(files)==2
    for file in files:
        other=right/file.name
        assert other.is_file(),file.name
        digest=hashlib.sha256(file.read_bytes()).hexdigest()
        assert digest==hashlib.sha256(other.read_bytes()).hexdigest(),f"Non-repeatable artifact: {file.name}"
        print(f"{digest}  {file.name}")
    wheel=next(left.glob("*.whl"))
    with zipfile.ZipFile(wheel) as archive:
        names=archive.namelist()
        metadata=BytesParser().parsebytes(archive.read(next(n for n in names if n.endswith(".dist-info/METADATA"))))
        assert metadata["Name"]=="git-insights"
        assert metadata["Version"]=="0.1.0"
        assert metadata["License-Expression"]=="MIT"
        assert all("extra ==" in dep for dep in metadata.get_all("Requires-Dist",[]))
        assert any(n.endswith("/licenses/LICENSE") for n in names)
        assert "git_insights/cli.py" in names
    with tarfile.open(next(left.glob("*.tar.gz"))) as archive:
        assert any(n.endswith("/LICENSE") for n in archive.getnames())

if __name__=="__main__":
    main()
