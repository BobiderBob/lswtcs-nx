// uamtest: compiles every GLSL stage of sdmc:/uamtest/in.bin with uam built for the Switch (lsw_uam_compile) and writes
// each DKSH and its time to sdmc:/uamtest/out.bin. uam_pack.py makes in.bin and checks out.bin against the host uam.
// The compiles run on a thread with an 8 MB stack: Mesa's GLSL front end recurses deeply on large shaders.
#include <switch.h>
#include <cstdio>
#include <cstdint>
#include <cstring>
#include <cstdarg>
#include <vector>
#include "lsw_uam.h"

static std::vector<uint8_t> g_in;
static FILE* g_out;
static FILE* g_log;
static unsigned g_count, g_ok;
static uint64_t g_ticks;

static void logf(const char* fmt, ...) __attribute__((format(printf, 1, 2)));
static void logf(const char* fmt, ...) {
    va_list a;
    va_start(a, fmt); vprintf(fmt, a); va_end(a);
    va_start(a, fmt); vfprintf(g_log, fmt, a); va_end(a);
    fflush(g_log);
    consoleUpdate(nullptr);
}

static void work(void*) {
    const uint8_t* p = g_in.data() + 8;
    std::vector<uint8_t> dksh;
    std::vector<char> glsl;
    for (unsigned i = 0; i < g_count; i++) {
        uint8_t stage = p[0];
        uint32_t len;
        memcpy(&len, p + 17, 4);
        glsl.assign(p + 21, p + 21 + len);
        glsl.push_back(0);
        dksh.clear();
        uint64_t t0 = armGetSystemTick();
        bool ok = lsw_uam_compile(stage, glsl.data(), dksh);
        uint64_t t = armGetSystemTick() - t0;
        g_ticks += t;
        uint32_t us = uint32_t(armTicksToNs(t) / 1000), n = ok ? uint32_t(dksh.size()) : 0;
        uint8_t okb = ok;
        fwrite(p, 1, 17, g_out);   // stage and hash
        fwrite(&okb, 1, 1, g_out);
        fwrite(&us, 4, 1, g_out);
        fwrite(&n, 4, 1, g_out);
        if (n) fwrite(dksh.data(), 1, n, g_out);
        g_ok += ok;
        if (!ok || i % 50 == 0) logf("%u/%u %.16s %s %u us\n", i + 1, g_count, (const char*)p + 1, ok ? "ok" : "FAILED", us);
        p += 21 + len;
    }
}

int main() {
    consoleInit(nullptr);
    g_log = fopen("sdmc:/uamtest/log.txt", "w");
    FILE* f = fopen("sdmc:/uamtest/in.bin", "rb");
    if (!g_log || !f) { printf("sdmc:/uamtest/in.bin missing\n"); consoleUpdate(nullptr); svcSleepThread(5000000000ull); consoleExit(nullptr); return 1; }
    fseek(f, 0, SEEK_END); g_in.resize(ftell(f)); fseek(f, 0, SEEK_SET);
    fread(g_in.data(), 1, g_in.size(), f); fclose(f);
    if (g_in.size() < 8 || memcmp(g_in.data(), "LUAI", 4)) { logf("in.bin: bad header\n"); return 1; }
    memcpy(&g_count, g_in.data() + 4, 4);
    g_out = fopen("sdmc:/uamtest/out.bin", "wb");
    fwrite("LUAO", 1, 4, g_out);
    fwrite(&g_count, 4, 1, g_out);
    logf("uamtest: %u stages\n", g_count);
    Thread t;
    if (R_FAILED(threadCreate(&t, work, nullptr, nullptr, 8 << 20, 0x2C, -2))) { logf("threadCreate failed\n"); return 1; }
    threadStart(&t);
    threadWaitForExit(&t);
    threadClose(&t);
    fclose(g_out);
    logf("done: %u of %u compiled, %.1f s of compile time\n", g_ok, g_count, armTicksToNs(g_ticks) / 1e9);
    FILE* d = fopen("sdmc:/uamtest/done.txt", "w");
    if (d) { fprintf(d, "%u %u\n", g_ok, g_count); fclose(d); }
    fclose(g_log);
    svcSleepThread(2000000000ull);
    consoleExit(nullptr);
    return 0;
}
