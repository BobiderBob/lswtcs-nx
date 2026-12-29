# Switch 2 port — learnings (knowledge handoff)

Everything verified or learned while assessing and starting a native Switch 2 port of
lswtcs-nx (LEGO Star Wars: The Complete Saga; XenonRecomp PPC→ARM64 + custom runtime,
PM4 recorder, OpenGL replay). The code work from that session was removed on request;
this file is the durable knowledge so the project can be redone in a fresh session
without re-learning the hard-won parts.

Date of the underlying work: 2026-12-28. Hardware: a real Switch 2 console.

---

## 0. TL;DR / quick start to redo

- **Route:** libounce (libnx-compatible runtime) + OunceVK (NVK+Zink, gives OpenGL through
  Vulkan). Chosen over drako3d. Route A (running the Switch 1 NRO unchanged on Switch 2) is
  **void** — Switch 2 needs a native port (Route B).
- **The graphics stack is proven on real hardware.** Desktop GL 4.3-core context works through
  OunceVK's EGL; a triangle presented 448 frames. This was the hardest thing to establish and
  it is now a known-good baseline.
- **The one fatal trap:** never call `consoleInit` while OunceVK is live (see §2). It claims the
  whole GSV root and every later GPU open fails with `0x200F3`.
- **Build toolchain:** libounce ships a CMake toolchain file (`$DEVKITPRO/libounce/cmake/Switch2.cmake`)
  that sets `NINTENDO_SWITCH2`. The existing `source/switch/CMakeLists.txt` can be retargeted with a
  few `if(NINTENDO_SWITCH2)` branches (§5, §8).
- **The full game build is a separate, large pipeline** (XenonRecomp generator + xenia-canary +
  game code generation) that this repo does not carry; see §10. A probe NRO (no game code) is the
  fast way to validate the platform layer on hardware.

---

## 1. Goal and status at the end of the session

Goal: run lswtcs-nx natively on Switch 2. Status reached:

- Graphics gate **PASSED on real hardware** (probe v5): EGL desktop 4.3-core context, Zink/NVK,
  sustained presentation, shader cache. See §3.
- A CMake retarget of `source/switch/` + platform-layer guards was written and passed offline
  gates (compile + undefined-symbol audit against libounce/OunceVK), then **removed on request**.
  The approach is summarised in §8 so it can be redone quickly.
- **Not done:** the full game build (needs the game pipeline, §10), any console run of the actual
  game, H1 (title/menu) and H2 (bounded gameplay) acceptance.

Per AGENTS.md: H1 = title/menu, H2 = bounded gameplay (not full-port acceptance). Use `unknown`
for unestimated repair effort.

---

## 2. CRITICAL: `consoleInit` blocks OunceVK on Switch 2 (GSV root conflict)

This cost the most time and is the single most important learning.

**Symptom:** every GPU open after `consoleInit` fails with `0x200F3` — the probe's manual GSV root
commands (1102/497/301), `gsvOpenGpu`, and OunceVK's `eglInitialize` (which then yields `0x3001`).
`nvOpen` and `vkCreateInstance` still succeed, so it looks like a driver/GPU problem. It is not.

**Root cause (code-verified in libounce):**
`consoleInit(NULL)` → `getDefaultConsoleRenderer` → the **software** console renderer
(`console_sw.c`) creates its framebuffer **immediately** → `framebufferCreate` (Switch 2 path in
`display/framebuffer.c`) → `cpuwinGet`/`cpuwinCreateImages` → `cpuwinOpen` → `_cpuwinAcquireSession`
→ `_cpuwinOpenGpu` (`switch2/display/cpu_window.c`). That single call claims the **entire GSV root**:
sync session, frame registration (root cmds 115/1101/1102), GPU main session (497), worker, client
and the VI2 layer (301). Every later open on the same root is refused.

`0x200F3` = GSV-root "resource not available / already in use" result family (cf.
`GSV_RESULT_ROOT_BUSY = 0x280f3` in `switch2/services/gsv.c`). `default_window.c` documents the same
family for a second `gsvOpenNvServices` on one root.

**Why the official sample works:** the ounce-devkit `gles-triangle` sample only does `freopen` +
pad init; it **never calls `consoleInit`**, so the GSV root stays free and OunceVK opens cleanly.

**Consequence for the port:** the Switch 2 build must not use libnx/libounce's software console while
OunceVK is active. Replace `consoleInit`/`consoleUpdate`/`consoleExit` (in
`source/switch/source/m0_main.cpp` and `platform_switch.cpp`'s `lsw_switch_fatal_screen`) with
SD-file logging (like the sample's `freopen`) or the project's own logging. Guard with
`#ifndef __SWITCH2__` / `#ifdef __SWITCH2__`.

---

## 3. Verified graphics stack (real Switch 2, probe v5)

Console facts: firmware **23.0.1** (the only jailbroken version), current kaiHEN, **6 cores**
(CoreMask `0x3F`), **12 GiB** heap region, handheld mode, NVK model **0x808**, nv
`pointer_buffer_size` 32768, sync capacity=31 generation=1.

Installed packages in `ounce-devkit`: libounce **20261127-1**, ouncevk **20261123.1-1**,
libkaihen **20261201.1-1**. Upstream HEAD `ce81049` = release 20261127 (no newer GSV fix); ouncevk
up to date.

What probe v5 proved (mirroring `gl_backend.cpp`'s exact EGL sequence, no consoleInit):

- `eglInitialize` + `eglBindAPI(EGL_OPENGL_API)` + **4.3-core context OK**. Zink reports
  `GL_VERSION: 4.6 (Core Profile) Mesa 26.2.2`, GLSL 4.60. GLES 3.2 also works (the sample).
- `GL_RENDERER: zink Vulkan 1.4(Switch 2 GPU (NVK model 0x808) (MESA_NVK))`.
- **All 18 entry points** `gl_backend.cpp` loads are present (0 missing), including
  `glClipControl`, `glBufferStorage`, `glGetTextureImage`, `glGetGraphicsResetStatus`.
- `EGL_KHR_surfaceless_context: yes`; a **shared surfaceless worker context works** (shader-compile
  workers viable). EGL_EXTENSIONS also lists `EGL_MESA_configless_context`,
  `EGL_EXT_create_context_robustness`, `EGL_KHR_create_context`, `EGL_KHR_no_config_context`.
- Shader compile + link OK; triangle compiled (`#version 330 core`); **448 frames presented**
  (~7.5 s at 60 Hz) until `+`. VI2 output proven continuously.
- Shader cache works: `sdmc:/config/ouncevk/shader-cache/` (399 entries, 730 KiB).
- One query gap, **not** a functional limit: `GL_MAX_SHADER_STORAGE_BLOCK_SIZE` reads `0` because
  this Zink build does not implement the query (no counterpart in `zink_screen.c`). NVK sets
  `maxPerStageDescriptorStorageBuffers = NVK_MAX_DESCRIPTORS` (`nvk_physical_device.c`) and Zink
  supports storage buffers; the backend only prints the value. Real SSBO use (`g_shm` via
  `glBindBufferRange`) must be verified in runtime testing.
- `GL_MAX_TEXTURE_SIZE: 16384`, UBO offset alignment 64.

OunceVK/Mesa log their failure reasons to **stderr**; capture it (`freopen` stderr to an SD file)
with `MESA_LOG_LEVEL=debug` before any EGL call. The sample's stderr showed
`native copy channel`, `native ZCULL`, `WARNING: NVK is not a conformant Vulkan implementation`.

---

## 4. Probe history (v1–v5) — what each run established

- **v1–v2:** first GPU-open diagnosis; `eglInitialize` → `0x3001`.
- **v3:** ran EGL first after `consoleInit`/`svcGetInfo`/`audout`/`hid`; isolated the failure to GSV
  root cmd 1102 (`0x200F3`); cmd 115 accepted every frame mode (permitted = requested), 1101 OK;
  `gsvOpenGpu` also `0x200F3`; `nvOpen` and `vkCreateInstance` OK. (But v3 still called consoleInit,
  so it blocked itself — the diagnosis was correct, the cause was self-inflicted.)
- **v4:** clean GSV diagnosis **before** EGL + gles-triangle **control sample**. The control sample
  (unmodified official sample, same container stack) **fully initialized GL** — decisive: the
  environment, firmware, kaiHEN and loader are all fine; the failure is probe-process-specific.
- **v5:** mirrors the backend's exact desktop-GL EGL sequence with **no consoleInit and no manual GSV
  dispatches** → everything passed (§3). This is the run that closed the graphics gate.

Lesson: the control sample (official, minimal, no console) is the fastest way to separate
"environment broken" from "my process state broken". Build it first next time.

---

## 5. Build system: libounce + OunceVK toolchain

- **CMake toolchain:** `$DEVKITPRO/libounce/cmake/Switch2.cmake`. Use with
  `cmake -DCMAKE_TOOLCHAIN_FILE=$DEVKITPRO/libounce/cmake/Switch2.cmake`. It:
  - sets `CMAKE_SYSTEM_NAME=NintendoSwitch` and `NINTENDO_SWITCH=1`, and **`NINTENDO_SWITCH2=1`**
    (also `NINTENDO_SWITCH2`), so projects can branch on Switch 2 exactly as they do for Switch;
  - sets `NX_ROOT=$DEVKITPRO/libounce` (so `-lnx` links libounce), default icon and linker specs
    are libounce's;
  - puts **Switch 2 portlibs first**, then Switch 1 portlibs, then NX_ROOT — so `-lEGL`/`-lvulkan`
    resolve to OunceVK, while C-library-only libs can still come from Switch 1 portlibs;
  - `Platform/NintendoSwitch.cmake` (libounce's, inserted before devkitPro's) adds `__SWITCH2__`
    and the Switch 2 portlibs to compile/link flags;
  - `-DOUNCE_SHARED=ON` builds dynamically against `libounce.so` (not needed for a static NRO).
- **CPU flags:** `$DEVKITPRO/libounce/switch2_cpu.mk` is the single source:
  `SWITCH2_CPU := -mcpu=cortex-a78c+crypto`. The Switch 2 CPU has **Cortex-A78C** cores; AES/SHA are
  optional, `+crypto` enables them (as devkitPro's Switch 1 flags do). Switch 1 flags
  (`-march=armv8-a+crc+crypto -mtune=cortex-a57`) still build working code for the older CPU.
- **Makefile route (probes):** `include $(DEVKITPRO)/libounce/switch2_rules` instead of libnx's
  `switch_rules`. It sets `LIBNX:=libounce`, defines `__SWITCH2__`, `SWITCH2_CPU`, puts
  `PORTLIBS_SWITCH2` ahead of Switch 1 portlibs. `ARCH := $(SWITCH2_CPU) -mtp=soft -fPIE`,
  `LIBS := -lEGL -lnx`.
- **portlibs/switch2 contents:** `libEGL.a`, `libglapi.a`, `libGLESv2.a`, `libouncevk.a`,
  `libouncevk-gl.a`, `libvulkan.a`, `libdrm_nouveau.a`, `libkaihen.a`, `libkaihen_plugin.a`,
  `kaihen-jit.o`; headers `EGL/`, `GL/`, `GLES*/`, `KHR/`, `vulkan/`, `ouncevk/`, `kaihen*`.
  pkgconfig: `egl.pc`, `gl.pc`, `glapi.pc`, `glesv2.pc`, `vulkan.pc`, `libdrm_nouveau.pc`.
- **libounce libs:** `libounce.a` (31 MB), `libounce_core.a` (29 MB), `libounce_malloc.a`,
  `libnxd.a`, plus `lib/shared/*.so` (libounce.so.1, libc.so, libpthread.so, libstdc++.so …) for
  dynamic linking. `include/switch2/` has Switch 2 extras (e.g. `memory/heap.h`, `runtime/dynlink.h`).
- **Toolchain is present in the `ounce-devkit` container** (cmake 3.31.6, ninja 1.11.1, devkitA64,
  libounce, portlibs switch+switch2). Build with:
  `podman run --rm -v "$PWD:/p:z" -w /p ounce-devkit bash -c 'make ...'` — **SELinux `:z` is required**.

---

## 6. Library / symbol discoveries (linking)

These cost real debugging time; record them so a redo does not rediscover them:

- **`-lnx` resolves to libounce:** `libnx.a` is a linker script `INPUT(libounce.a)`.
- **`-lEGL` resolves to OunceVK:** `portlibs/switch2/lib/libEGL.a` is a linker script
  `INPUT(-louncevk-gl -lstdc++ -lm)`. The real EGL implementation is in `libouncevk-gl.a`
  (`eglInitialize` etc. are defined there, confirmed with nm).
- **POSIX/pthread/libc base is in `libsysbase.a`, not `libc.a`:** devkitA64's
  `aarch64-none-elf/lib/libc.a` is **minimal** (~4334 symbols; no `pthread_create`, `readdir`,
  `mkdir`, `fake_heap_start`, `__getreent`). Those live in
  `aarch64-none-elf/lib/a78c/libsysbase.a` (the `-mcpu=cortex-a78c` multilib). A symbol audit must
  include `libsysbase.a` or it will report false "missing" symbols.
- **Undefined-symbol audit method** (used by `tools/switch2-buildcheck/run.sh`, now removed): compile
  each platform source to an object, `nm --undefined-only` all objects, `nm --defined-only` over
  `{libounce.a, libounce_core.a, libounce_malloc.a, a78c/libsysbase.a, a78c/libc.a, a78c/libm.a,
  a78c/libstdc++.a, libouncevk-gl.a, libglad.a, libz.a, libgcc*.a}`, `comm -23`. Filter symbols the
  runtime/game code provides (`lsw_*`, `PPC*`, `g_*`, `dbg_*`, `lswtcs_*`, `__real_*` wrap artifacts,
  C++ internals). Result for the platform layer: **0 unresolved**.
- **libounce service headers present:** `audout.h`, `hid.h`, `sm.h`, `ns.h`, `fs.h`, `acc.h`,
  `nv.h`, `apm.h`, `psm.h`, `clkrst.h`, `pcv.h`, `set.h`; `fsdev*` lives under
  `runtime/devices/fs_dev.h` (not `services/fsdev.h`). **Missing** from libounce: `setsys.h`,
  `gsv.h` (gsv is internal; setsys is not used by the port) and `pmhdr.h`. The port does not need
  setsys/pmhdr/gsv headers directly.
- **glad:** `portlibs/switch/lib/libglad.a` + `include/glad/glad.h` (switch-glad stops at GL 4.3;
  `glClipControl`/`glBufferStorage`/etc. come from EGL). It resolves through OunceVK's
  `eglGetProcAddress`. There is no switch2-specific glad; the Switch 1 one is used via the overlay.

---

## 7. Compiler-flag pitfalls

- **Use `-std=gnu++20`, not strict `-std=c++20`.** Strict ANSI hides the newlib POSIX declarations
  (`setenv`, `sbrk`, `ftruncate`, …) because they are behind `__BSD_VISIBLE`/`__POSIX_VISIBLE` in
  `sys/config.h`, which `gnu++*` enables and strict `c++*` (defining `__STRICT_ANSI__`) does not.
  CMake's `CMAKE_CXX_EXTENSIONS` defaults to ON → `gnu++20`, so the real build is fine; only a
  hand-rolled check with `-std=c++20` hits this. Symptom: `'setenv' was not declared in this scope;
  did you mean 'getenv'?`.
- **CRLF line endings:** the repo's C sources use **CRLF**. A Python text-mode read/write rewrites
  them to LF and produces a whole-file diff (one edit showed as +1065/−1055). Edit in **binary mode**
  (`open(p,'rb')`, replace `old.replace('\n','\r\n')`) or use an editor that preserves CRLF. Verify
  with `file <path>` ("with CRLF line terminators") and `git diff --numstat` (should be small).
- **`tipcDispatch*` macros** (libnx/libounce IPC) take `&(_in)`/`&(_out)` — literals will not compile;
  use lvalues.
- Game code compiles at `-O3` (`LSW_GAME_O3`); runtime at `-O2`. `-g1` (line tables only) on unity
  batches — full `-g` on 20-file units costs several GB each.

---

## 8. Switch 2 platform constraints (the retarget approach, code now removed)

The retarget that passed offline gates (recreate from this):

- **`source/switch/CMakeLists.txt`:** branch on `NINTENDO_SWITCH2`:
  - `LSW_ARCH_FLAGS` → `-mcpu=cortex-a78c+crypto` (else Switch 1 flags).
  - Renderer sources: drop `mesa_shim.cpp` and `bo_check.cpp` (no nouveau DRM in the process);
    keep `gl_backend.cpp`, `sd_pack.cpp`, `sd_io.cpp`. Define `LSW_NO_BO_CHECK=1`.
  - Link libs: `glad EGL z` (OunceVK EGL + glad loader + zlib for sd_pack). No `glapi`, no
    `drm_nouveau`, no rebuilt-Mesa cache libs.
  - Drop the nouveau/disk-cache `--wrap=` link options and the `LSW_MESA_DISK_CACHE_WRAP` block on
    Switch 2. Keep the fs/pthread/exit/malloc wraps (libounce's libc is newlib-based, same names).
  - `nx_generate_nacp` / `nx_create_nro` work unchanged under the libounce toolchain (verified with a
    hello-world NRO that linked `-lEGL`, initialized EGL, and produced NACP+NRO).
- **`platform_switch.cpp`:** guard `consoleInit`/`consoleUpdate`/`consoleExit` in
  `lsw_switch_fatal_screen` with `#ifndef __SWITCH2__` (message goes to the SD log instead). Guard the
  `lsw_bo_check_*` decls/calls with `#if !defined(LSW_DEKO_BACKEND) && !defined(LSW_NO_BO_CHECK)`.
- **`m0_main.cpp`:** same console guards (a `CONSOLE_UPDATE()` macro that is empty under
  `__SWITCH2__`).
- **`gl_backend.cpp`:**
  - `enable_glthread()` must **return early under `__SWITCH2__`** — switch-mesa's glthread internals
    (`_glapi_get_context`, `_glapi_get_dispatch`, `_glapi_set_dispatch`, `_mesa_get_dispatch`,
    `_mesa_glthread_init`) do not exist in OunceVK; Zink runs its own worker threads. `GLPIPE` stays
    off (render thread issues GL directly, like `LSWTCS_GLTHREAD=0` on Switch 1).
  - The switch-mesa patch symbols `lsw_nvc0_cb_dedupe`, `lsw_nvc0_zcull`, `lsw_nvc0_rt_compress`,
    `lsw_nvc0_zcull_*`, `lsw_nvc0_cb_*` and `lsw_glthread_call` are **defined locally** under
    `__SWITCH2__` (flags/counters stay zero; `lsw_glthread_call` runs the job inline) so the env-flag,
    log and bench/AB paths stay linkable.
  - Guard the `lsw_bo_check_progress` decl/call with `#ifndef LSW_NO_BO_CHECK`.
- **Offline gate tool** (`tools/switch2-buildcheck/run.sh`, removed): compiles all 13 Switch platform
  sources with the Switch 2 flags (`-fsyntax-only`, then object compile) and runs the undefined-symbol
  audit (§6). 13 sources: platform_switch, win32_switch, lsw_input_script, null_backends, linux_shim,
  log_async, hw_monitor, hw_profiler, gl_backend, sd_pack, sd_io, audio_switch, save_switch.
  (`m0_main.cpp` needs generated game headers; `deko_*` is the inactive Deko track.) A stub
  `xxhash.h` was needed only for the offline check (real one comes from xenia-canary's
  third_party/xxhash). **Recreate this tool** — it is the cheapest way to validate platform changes
  without the game tree.

Note: `source/switch/uam/test/source/main.cpp` also calls `consoleUpdate` — a standalone test NRO,
not part of the main build; guard it too if it is ever built for Switch 2.

---

## 9. Audio / input / save services on Switch 2

- **Audio:** the port uses `audout` (`audio_switch.cpp`: `audoutInitialize`,
  `audoutStartAudioOut`, `audoutAppendAudioOutBuffer`, `audoutGetReleasedAudioOutBuffer`,
  `audoutWaitPlayFinish`, `audoutGetSampleRate`/`GetPcmFormat`/`GetChannelCount`). `audout.h` is
  present in libounce. **Not yet hardware-tested** — verify on the first console run.
- **Input:** `hid`/`pad` (`padConfigureInput`, `padInitializeDefault`/`Any`, `padUpdate`,
  `padGetButtonsDown`), `appletMainLoop`, `appletGetOperationMode`, `appletGetFocusState` — present.
- **Save:** `fsdev` (`fsdevMountSaveData`, `fsdevGetDeviceFileSystem`, `fsdevCommitDevice`,
  `fsdevUnmountDevice`) via `runtime/devices/fs_dev.h`; `fs` for SD. Present.
- **HW monitor:** `hw_monitor.cpp` uses `apm` (performance config), `psm` (battery), `clkrst`/`pcv`
  (clock rates), `nvIoctl`. All headers present in libounce.
- **Account:** `acc`/`account*` present.

---

## 10. Full game build pipeline (NOT in this repo — needed to build the actual game NRO)

The repo carries the port sources but **not** the recompiled game code or the generator
dependencies. To build `lswtcs.nro` (the game) you must, per `docs/BUILDING.md`:

1. **Obtain + pin dependencies** (fetch separately; review before running):
   - `hedge-dev/XenonRecomp` @ `ddd128bcca99fe8bfbb99bea583c972351fa6ace` (the generator).
     **Build requirement: CMake ≥ 3.20 and Clang ≥ 18** (clang-cl on Windows; plain clang on Linux).
     It does **not** require building all of LLVM from source — only a Clang 18+ toolchain. This made
     the "pod build" estimate drop from "a day (LLVM source build)" to "install clang + clones".
   - `xenia-canary/xenia-canary` @ `09dbe2cd3605dbbb51a4ab38b5c40df4f7d968a8` → `source/xenia-canary`,
     then apply `source/patches/xenia-canary.patch` once at its root. Relevant submodules: FFmpeg,
     fmt, glslang, xxhash, utfcpp, cxxopts, DirectX-Headers (manifests keep exact gitlinks).
   - `KhronosGroup/SPIRV-Cross` @ `f11ba9f0b21ba8fc15153d50a2a1ae31ab1cf8f7` → `source/SPIRV-Cross`.
   - SIMDe @ `a532a12ca9bbdc5e6547eb602e6256b71a5377d4` → headers under `source/simde/simde/`.
   - **Two generator states — do not mix:** `source/patches/XenonRecomp.patch` (current edits, not
     qualified against this game patch) vs `provenance/generator-reference.patch` (the historical
     folded-baseline route). The reference generator was built with LLVM20.1.8/clang-cl + VS2022;
     MSVC alone and LLVM18 were not suitable. A baseline hash check decides which matches.
2. **Get `default.xex`:** the game ISO is a **7.8 GB XISO** (single `.iso` inside a zip at
   `/home/admin/projects/lswtcs-nx/LEGO Star Wars - The Complete Saga (USA, Europe) …(Rev 1).zip`;
   ISO header starts with zeros = XISO). Extract `default.xex` with 7z/extract-xiso. Verify against
   `provenance/expected-inputs.json`: Xbox360 USA/Europe Rev1, title `4C4107D7`, entry `0x8229E618`,
   SHA256 `c6152578061348e96500f6b6c07732cb4d3af36b9cb7bf461f900220e03436f0` (also a constant in
   `platform_switch.cpp`). No XEX is supplied by the repo.
3. **Generate game code:** put `default.xex` under `source/Convert 360/LSWTCS/`; use
   `lswtcs_locals.toml` (register-local options the reference output expects); run the built
   XenonRecomp with absolute paths to the toml and to `XenonUtils/ppc_context.h` → `output_locals_raw`;
   `python source/switch/tools/fold_recomp_output.py <output_locals_raw>` → folded baseline; check it,
   copy to `output/`.
4. **Apply the cumulative game patch + fills:**
   `python tools/generated_output.py apply "source/Convert 360/LSWTCS/output"` then `check target`;
   `python workspace-tools/fill_tcs360_movie_ops.py <output>` (VMX ops, log84);
   `python workspace-tools/tune_tcs360_context.py` and `--fold-fast` (quiet float compares + no region
   table, log91 — changes `ppc_context.h`, so **every game unit recompiles, ~25 min with 2 jobs**);
   then `python tools/gen_native_reverb.py` from `source/`.
5. **Build:** `source/switch/CMakeLists.txt` with `RECOMP_OUTPUT` pointing at the generated output.
   Game code at `-O3`, unity batches of 20. PGO/LTO/hot-order options exist but are off by default.
6. **Runtime game data** lives on the SD at `sdmc:/lswtcs/`: `default.xex`, `game.DAT` (2546542496
   bytes), `game1.DAT` (2508887880), `Movies/`, `audio/`. (Older cards: `image.bin`, `pristine.bin`,
   `xex_header.bin`.) The NRO does **not** embed game data.

**Effort reality:** the first full build is a complete recompile (game code + runtime + xenia-derived
libs); subsequent builds are incremental. On the collaborator's PC this is the normal workflow (the
logs reference 150 incremental runs). Establishing the generator + clones + first build from scratch in
the pod was estimated at **several hours to a day**, with the risk that the generator (only validated
with clang-cl/MSVC) misbehaves on Linux. **The collaborator chose to build locally on their PC** rather
than have the pod establish the whole pipeline.

---

## 11. GitHub / release mechanics

- **Remote:** `git@github.com:BobiderBob/lswtcs-nx.git` (SSH, key `~/.ssh/id_ed25519`) for push;
  `origin` is configured as HTTPS but **there is no HTTPS token** in this environment (no `gh`, no
  `~/.netrc`, no credential helper, no `GITHUB_TOKEN`). `git ls-remote` over HTTPS works only because
  the repo is **public** (anonymous read). Push/pull writes use SSH.
- **Releases cannot be created over SSH.** GitHub releases are API-only (need a token) or web UI.
  The collaborator chose to create the release via the **web UI**. A tag can be pushed over SSH
  (`git push <url> <tag>`), but the release object + asset upload needs the web UI or a token.
- The repo is **public** — a release asset (the NRO) would be publicly downloadable. The NRO contains
  the recompiled game code but **no game data** (data is on the SD). This is the collaborator's call.
- `*.nro` is gitignored — commit one with `git add -f`.
- Work happens in the **worktree** `/home/admin/.local/share/opencode/worktree/070f9a/switch2`
  (branch `feat/switch2-native-port`); the **main checkout** `/home/admin/projects/lswtcs-nx`
  (branch `main` @ `189a706`) must stay untouched. `main` is checked out in the main worktree, so it
  cannot be checked out again in the linked worktree.

---

## 12. Machine / container facts

- Host: 8 cores, 11 GB RAM (~10 GB available), 43 GB free disk (`/`), Linux (Fedora).
- Build container: `localhost/ounce-devkit:latest` (~2.98 GB) — devkitA64 + libounce + ouncevk +
  portlibs(switch, switch2) + cmake 3.31.6 + ninja 1.11.1. Run with
  `podman run --rm -v "$PWD:/p:z" -w /p ounce-devkit bash -c '...'` (**`:z` for SELinux**).
  **No clang in the container** (relevant only if the generator is ever built there — §10).
- AGENTS.md compile rule: **maximum two compilation jobs, start with one.**
- AGENTS.md data rule: do **not** share game data / full generated output / saves / keys / shader
  packs / SDK binaries / personal paths. The game ISO and generated output stay local; the NRO is a
  build artifact, not game data.

---

## 13. Open questions / next steps for the redo

1. **H1 (title/menu) and H2 (bounded gameplay) are untested** — nothing has run the actual game on
   Switch 2. First console run should watch for: `[BOOT]` marks through "render thread ready", title
   screen, then bounded gameplay. Audio (audout) is the least-proven service.
2. **SSBO reality check:** `GL_MAX_SHADER_STORAGE_BLOCK_SIZE` reads 0 (Zink query gap). Confirm real
   SSBO use (`g_shm`, `glBindBufferRange`) works at runtime, not just the query.
3. **glthread/Zink threading:** the retarget disables switch-mesa glthread and runs GLPIPE inline.
   Measure whether Zink's own threads give comparable render-thread behaviour; the Switch 1 glthread
   win (render thread 22.8→15.1 ms) may not transfer.
4. **The fatal-screen path** on Switch 2 logs to SD and waits for `+` with no on-screen text — confirm
   this is acceptable (no visible error screen) or find a Switch 2-safe way to show it.
5. **Recreate `tools/switch2-buildcheck/`** (compile + symbol audit, §6/§8) as the standing offline
   gate for platform changes.
6. Decide who builds the game NRO: collaborator's PC (chosen) vs establishing the generator pipeline
   in the pod (§10). Either way the platform-layer retarget (§8) is the prerequisite.

---

## 14. Removed work (for reference — recoverable from reflog for a while)

The session's 8 commits on `feat/switch2-native-port` were `6242e87..398737b`:
assessment doc, probe v1–v5 (+ built NROs), graphics-gate doc, and the retarget
(CMake `NINTENDO_SWITCH2` branches, platform console guards, gl_backend glthread/nvc0 guards,
`tools/switch2-buildcheck/`). They were removed from the branch on request
(`git reset --hard 189a706`); the remote was reset by the collaborator. The knowledge is in §2–§10;
the code is reproducible from there.
