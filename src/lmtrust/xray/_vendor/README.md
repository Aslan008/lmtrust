# Vendored xray

This directory contains the xray profiler from the `Hray/xray-proto`
prototype (original files: `xray.py`, `xray_report.py`, `xray_types.py`,
`xray_cpp.py`, `xray_cpp_win.py`, `xray_prof.c`, `xray_win_sampler.c`).

It is kept byte-for-byte as the prototype produced it so the profiler's
measurements and its self-contained HTML report stay reproducible.  LMTrust
does not import these modules; `lmtrust.xray` launches `xray.py` as a child
process with a Python 3.12+ interpreter.  That keeps xray's `sys.monitoring`
hooks and `atexit` handling out of the LMTrust process and lets LMTrust keep
its Python 3.10 floor.

If the prototype is updated, replace the files here and re-run the bridge
tests (`tests/test_xray_bridge.py`).  The C sources are package data: they are
compiled on demand by xray for C/C++ targets.
