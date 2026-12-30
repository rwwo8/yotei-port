"""Set up, build and assemble the Yotei port on Windows.

  python scripts/yotei.py setup          clone AnyPS5 and Kyty at the base commits, apply patches/
  python scripts/yotei.py update         after git pull: apply the patches upstream\\ does not have yet
  python scripts/yotei.py build          build both (anyps5 or kyty after it builds only that one)
  python scripts/yotei.py game <dump>    make run\\ from your own decrypted dump (the dump is only read)

Then start run\\run.cmd. Tools are taken from PATH, or from toolchain\\{llvm,mingw64,glslang}\\bin and
toolchain\\ninja. YOTEI_VCVARS names vcvars64.bat if Visual Studio is not where vswhere finds it.
The run folder layout and forwarder shims follow AstroHybrid's make_run_hybrid.py (GPL-2.0).
"""
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import unwrap_self  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[1]
UP, BUILD, RUN, TOOLS = ROOT / "upstream", ROOT / "build", ROOT / "run", ROOT / "toolchain"
SOURCES = {
    "anyps5": ("https://github.com/boykopovar/AnyPS5.git", "319621ba2e"),
    "kyty": ("https://github.com/Jetsku/KytyPS5.git", "744705ee"),
}
SHIMS = ("libSceAgc.prx", "libSceAgcDriver.prx", "libSceVideoOut.prx")
# AnyPS5's HDR calls: libSceSystemService imports them from libSceAgcDriver, libAstroHybridHost exports them.
HOST_FORWARDS = {"libSceAgcDriver.prx": {"doCCHPPfxkI": "astrohybrid_host.AstroHybridHostHdr_nid_no_patch",
                                         "KMphJjTcNgk": "astrohybrid_host.AstroHybridNoteReportedToneMapPeak_nid_no_patch"}}

os.environ["PATH"] = os.pathsep.join([str(p) for p in (TOOLS / "mingw64/bin", TOOLS / "llvm/bin", TOOLS / "ninja", TOOLS / "glslang/bin")
                                      if p.is_dir()] + [os.environ["PATH"]])


def ca_bundle():
    """The CA bundle for the FFmpeg download in both CMake builds: CMake carries none, so borrow Git's."""
    roots = []
    git = shutil.which("git")
    if git:
        prefix = pathlib.Path(git).resolve().parent.parent
        roots += [prefix, prefix / "mingw64", prefix / "ucrt64"]
    roots += [pathlib.Path(r"C:\Program Files\Git") / sub for sub in ("mingw64", "ucrt64")]
    for root in roots:
        for relative in ("etc/ssl/certs/ca-bundle.crt", "ssl/certs/ca-bundle.crt"):
            bundle = root / relative
            if bundle.is_file():
                return bundle
    return None


if bundle := ca_bundle():
    os.environ.setdefault("SSL_CERT_FILE", str(bundle))


def run(*command, **options):
    print(">", *command, flush=True)
    subprocess.run([str(c) for c in command], check=True, **options)


def tool(name):
    found = shutil.which(name)
    if not found:
        sys.exit(f"{name} not found: add it to PATH or toolchain\\ (see CONTRIBUTING.md)")
    return pathlib.Path(found)


def upstream_git(name):
    return ("git", "-C", UP / name, "-c", "user.name=yotei", "-c", "user.email=yotei@localhost")


def patch_files(name):
    return sorted((ROOT / "patches" / name).glob("*.patch"))


def apply_patches(name, patches):
    """git am, undone as a whole if one patch does not apply."""
    try:
        run(*upstream_git(name), "am", "-q", *patches)
    except subprocess.CalledProcessError:
        subprocess.run([str(c) for c in (*upstream_git(name), "am", "--abort")])
        sys.exit(f"a patch in patches\\{name} does not apply to {UP / name}: nothing was changed there")


def setup():
    for name, (url, base) in SOURCES.items():
        source = UP / name
        if source.exists():
            print(f"{source} exists: left as it is (`python scripts/yotei.py update` adds new patches)")
            continue
        run("git", "clone", "--filter=blob:none", "--no-checkout", url, source)
        git = upstream_git(name)
        run(*git, "checkout", "-q", "-b", "yotei", base)
        run(*git, "submodule", "update", "--init", "--recursive", "--jobs", "8")
        apply_patches(name, patch_files(name))


def update():
    """Apply the patches that came with a git pull.

    A patch and the commit made from it have the same `git patch-id`, whatever their number or hash. The commits
    on top of the base must be the first patches of patches/, in order; then only the rest is applied. Anything
    else (own commits, a patch that was changed or put in between) is reported and left alone.
    """
    def git_output(name, *command, data=None):
        return subprocess.run([str(c) for c in ("git", "-C", UP / name, *command)], input=data, stdout=subprocess.PIPE, check=True).stdout

    def patch_id(name, diff):
        return git_output(name, "patch-id", "--stable", data=diff).split()[:1]

    problems = []
    for name, (_, base) in SOURCES.items():
        source = UP / name
        if not source.is_dir():
            sys.exit(f"{source} not found: run `python scripts/yotei.py setup` first")
        if git_output(name, "status", "--porcelain", "--untracked-files=no", "--ignore-submodules=dirty").strip():
            problems.append(f"{source} has changes that are not committed: commit or undo them first")
            continue
        if subprocess.run([str(c) for c in ("git", "-C", source, "merge-base", "--is-ancestor", base, "HEAD")]).returncode:
            problems.append(f"{source} is not built on {base}: move it away and run setup again")
            continue
        commits = git_output(name, "rev-list", "--reverse", f"{base}..HEAD").decode().split()
        have = [patch_id(name, git_output(name, "diff-tree", "-p", "-M", commit)) for commit in commits]
        patches = patch_files(name)
        if have != [patch_id(name, patch.read_bytes()) for patch in patches[:len(have)]]:
            problems.append(f"{source} has commits that are not the first patches of patches\\{name}: save your own with"
                            " git format-patch, move the folder away and run setup again")
            continue
        missing = patches[len(have):]
        if missing:
            apply_patches(name, missing)
        print(f"{name}: {len(missing)} new, {len(patches)} applied")
    if problems:
        sys.exit("\n".join(problems))


def vcvars():
    if "YOTEI_VCVARS" in os.environ:
        return os.environ["YOTEI_VCVARS"]
    vswhere = pathlib.Path(os.environ["ProgramFiles(x86)"]) / "Microsoft Visual Studio/Installer/vswhere.exe"
    path = subprocess.run([str(vswhere), "-latest", "-products", "*", "-find", r"VC\Auxiliary\Build\vcvars64.bat"],
                          capture_output=True, text=True).stdout.strip() if vswhere.exists() else ""
    return path or sys.exit("vcvars64.bat not found: install the Visual Studio 2022 C++ build tools or set YOTEI_VCVARS")


def build_anyps5():
    run("cmake", "-S", UP / "anyps5", "-B", BUILD / "anyps5", "-G", "Ninja", "-DCMAKE_BUILD_TYPE=Release",
        f"-DCMAKE_C_COMPILER={tool('gcc').as_posix()}", f"-DCMAKE_CXX_COMPILER={tool('g++').as_posix()}",
        f"-DPython3_EXECUTABLE={pathlib.Path(sys.executable).as_posix()}")
    run("cmake", "--build", BUILD / "anyps5", "--target", "relinker", "libs")


def cmd_environment(bat):
    """The environment vcvars64.bat sets: a dict, and the value of PATH.

    `cmd /c set` prints names as stored, and Windows ignores case in them, so the variable is
    `Path` on some PCs and `PATH` on others; it is found without case. Hidden drive variables
    (`=C:=C:\\...`) have an empty name and are skipped. Exits if no PATH was set.
    """
    output = subprocess.run(f'cmd /s /c ""{bat}" >nul && set"', capture_output=True, text=True, check=True).stdout
    env, path = {}, None
    for line in output.splitlines():
        name, sep, value = line.partition("=")
        if not sep or not name:
            continue
        if name.upper() == "PATH":
            path = value
        else:
            env[name] = value
    if path is None:
        sys.exit(f"{bat} did not set PATH")
    return env, path


def build_kyty():
    clang, bat = tool("clang-cl"), vcvars()
    shutil.which("glslangValidator") or tool("glslang")
    env, path = cmd_environment(bat)
    env |= {"PATH": f"{clang.parent}{os.pathsep}{path}", "YOTEI_LLVM_BIN": str(clang.parent), "YOTEI_VCVARS": bat}
    # WinLibs ships ccache and Kyty enables it; ccache then gives back the SDL3 precompiled header from an older
    # build (it still carries the old SDL_build_config.h time) and clang-cl rejects it after a rebuild. Empty
    # launchers turn ccache off (see Kyty's CMakeLists.txt).
    run("cmake", "-S", UP / "kyty", "-B", BUILD / "kyty", "-G", "Ninja", "-DCMAKE_BUILD_TYPE=Release",
        f"-DCMAKE_C_COMPILER={clang.as_posix()}", f"-DCMAKE_CXX_COMPILER={clang.as_posix()}", "-DKYTY_BUILD_LAUNCHER=OFF",
        "-DCMAKE_C_COMPILER_LAUNCHER=", "-DCMAKE_CXX_COMPILER_LAUNCHER=",
        f"-DPython3_EXECUTABLE={pathlib.Path(sys.executable).as_posix()}", env=env)
    run("cmake", "--build", BUILD / "kyty", "--target", "kyty_emulator", env=env)
    run(sys.executable, "tools/hybrid/build_kyty_gpu.py", BUILD / "kyty", BUILD / "kyty_gpu", cwd=UP / "kyty", env=env)


def build_shim(library, nids):
    """A forwarder DLL: every NID of the library resolves to kyty_gpu.dll."""
    work = BUILD / "shims"
    work.mkdir(exist_ok=True)
    empty, obj, definition = work / "empty.c", work / "empty.obj", work / (library + ".def")
    empty.write_text("int yotei_shim;\n", encoding="ascii")
    run(tool("clang-cl"), "/nologo", "/c", f"/Fo{obj}", empty)
    exports = {n: f"kyty_gpu.{n}" for n in nids} | HOST_FORWARDS.get(library, {})
    definition.write_text(f"LIBRARY {library}\nEXPORTS\n" + "".join(f'    "{n}" = {t}\n' for n, t in exports.items()), encoding="ascii")
    run(tool("lld-link"), "/NOLOGO", "/DLL", "/NOENTRY", "/MACHINE:X64", f"/DEF:{definition}",
        f"/OUT:{RUN / 'libs' / library}", f"/IMPLIB:{work / (library + '.lib')}", obj)


def kyty_preset():
    """Write run\\kyty-preset.cmd from Kyty's tools/u59-preset.json: run.cmd applies it when YOTEI_KYTY_PRESET=1."""
    settings = json.loads((UP / "kyty/tools/u59-preset.json").read_text(encoding="utf-8"))
    for name, value in settings.items():
        if not re.fullmatch(r"(KYTY|TRACY)_[A-Z0-9_]+", name) or not re.fullmatch(r"[A-Za-z0-9_.,:+-]*", value):
            sys.exit(f"u59-preset.json: unexpected setting {name}={value}")
    lines = ["@echo off", "rem Made from Kyty's tools/u59-preset.json by scripts/yotei.py game."]
    lines += [f'set "{name}={value}"' for name, value in settings.items()] + ["echo Kyty preset applied: %d settings" % len(settings)]
    (RUN / "kyty-preset.cmd").write_text("\n".join(lines) + "\n", encoding="ascii", newline="\r\n")


def entitlements_note():
    """Warn when the add-on entitlement file is missing.

    AnyPS5 reads the add-on labels the dump owns from anyps5-entitlements.ini
    beside the executable (or ANYPS5_ENTITLEMENTS). Without the file the game
    stays on the loading spinner because its entitlement check finds nothing.
    """
    ini = RUN / "anyps5-entitlements.ini"
    if ini.is_file() or os.environ.get("ANYPS5_ENTITLEMENTS"):
        return
    print(f"note: {ini} is missing. If the game stays on the loading spinner, it is waiting for an"
          " add-on entitlement: put the add-on labels your dump owns in that file, one per line (see CONTRIBUTING.md).")


def game(dump):
    dump = pathlib.Path(dump).resolve()
    if not (dump / "eboot.bin").is_file():
        sys.exit(f"not a game dump (no eboot.bin): {dump}")
    missing = [p for p in (BUILD / "anyps5/core/relinker/relinker.exe", BUILD / "kyty_gpu/kyty_gpu.dll") if not p.is_file()]
    if missing:
        sys.exit(f"{missing[0]} not found: run `python scripts/yotei.py build` first")
    if RUN == dump or dump in RUN.parents or RUN in dump.parents:
        sys.exit("the run folder must not overlap the dump")
    (RUN / "libs").mkdir(parents=True, exist_ok=True)
    app0 = RUN / "app0"
    if not os.path.lexists(app0):
        # Low label first, junction second: the label must never reach the dump.
        run("icacls", RUN, "/grant", f"{os.environ['USERNAME']}:(OI)(CI)F", "/q")
        run("icacls", RUN, "/setintegritylevel", "(OI)(CI)low", "/q")
        run("cmd", "/c", "mklink", "/J", app0, dump)
    elif app0.resolve() != dump:
        sys.exit(f"{app0} points at another dump: {app0.resolve()}")
    elf = BUILD / "eboot.elf"
    elf.write_bytes(unwrap_self.unwrap((dump / "eboot.bin").read_bytes())[0])
    exe = RUN / "GhostOfYotei.exe"
    run(BUILD / "anyps5/core/relinker/relinker.exe", "--windows", "--windows-gui", "--to-intel", "--registry",
        "--sce-module-path", dump, elf, exe)
    libs = BUILD / "anyps5/core/libs/libs"
    for item in libs.glob("*.prx"):
        if item.name not in SHIMS:
            shutil.copyfile(item, RUN / "libs" / item.name)
    shutil.copyfile(libs / "libAstroHybridHost.prx", RUN / "astrohybrid_host.dll")
    shutil.copyfile(BUILD / "kyty_gpu/kyty_gpu.dll", RUN / "kyty_gpu.dll")
    for name in ("libgcc_s_seh-1.dll", "libstdc++-6.dll", "libwinpthread-1.dll"):
        shutil.copyfile(tool("gcc").parent / name, RUN / name)  # beside the exe: copies on PATH must lose
    nids = re.findall(r'KYTY_GPU_NID\(\d+, "([^"]+)", "([^"]+)"', (UP / "kyty/src/hybrid/kytyGpuNids.inc").read_text(encoding="utf-8"))
    for library in SHIMS:
        build_shim(library, [nid for nid, owner in nids if owner == library])
    shutil.copyfile(ROOT / "scripts/run.cmd", RUN / "run.cmd")
    kyty_preset()
    run("icacls", exe, "/setintegritylevel", "low", "/q")
    entitlements_note()
    print(f"ready: {RUN / 'run.cmd'}")


if __name__ == "__main__":
    match sys.argv[1:]:
        case ["setup"]:
            setup()
        case ["update"]:
            update()
        case ["build"]:
            build_anyps5()
            build_kyty()
        case ["build", "anyps5"]:
            build_anyps5()
        case ["build", "kyty"]:
            build_kyty()
        case ["game", dump]:
            game(dump)
        case _:
            sys.exit(__doc__)
