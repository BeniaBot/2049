"""Write the Windows version resource for 2049.exe (PyInstaller --version-file),
so the file's Properties > Details show the name, version and publisher.

    python tools/version_file.py <path to 2049.py> <out file>

The version is read from APP_VERSION in the given 2049.py (so a stamped
build tree gets its own number)."""
import re
import sys

src, out = sys.argv[1], sys.argv[2]
with open(src, encoding="utf-8") as f:
    ver = re.search(r'^APP_VERSION\s*=\s*"([0-9.]+)"', f.read(), re.M).group(1)
nums = (list(map(int, ver.split("."))) + [0, 0, 0, 0])[:4]
t = tuple(nums)
text = """VSVersionInfo(
  ffi=FixedFileInfo(filevers=%(t)s, prodvers=%(t)s, mask=0x3f, flags=0x0,
                    OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', 'BeniaBot'),
      StringStruct('FileDescription', '2049'),
      StringStruct('FileVersion', '%(v)s'),
      StringStruct('InternalName', '2049'),
      StringStruct('LegalCopyright', 'BeniaBot'),
      StringStruct('OriginalFilename', '2049.exe'),
      StringStruct('ProductName', '2049'),
      StringStruct('ProductVersion', '%(v)s')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
""" % {"t": repr(t), "v": ver}
with open(out, "w", encoding="utf-8") as f:
    f.write(text)
print("version file:", ver)
