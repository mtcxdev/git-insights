"""Check release package identity, metadata and wheel repeatability."""
from pathlib import Path
import hashlib
import sys
import zipfile
import tarfile
from email.parser import BytesParser

def main():
    left,right=map(Path,sys.argv[1:3])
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
