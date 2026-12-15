# Edits to devkitPro's uam 1.1.0 (zlib licence; Mesa parts MIT) for building it into the Switch NRO.
# Altered source, marked as such in each changed file. Idempotent by tag: running it twice changes nothing.
#   1. meson.build: the mako version check without distutils (gone in Python 3.12).
#   2. compiler_iface: OutputDkshToMemory, the DKSH written to a byte vector instead of a file.
# Usage: python uam_edits.py <uam source dir>
import sys, pathlib

TAG = 'lswtcs-nx'
root = pathlib.Path(sys.argv[1])

def edit(rel, old, new, tag):
    p = root / rel
    s = p.read_bytes().decode()
    if tag in s:
        return
    if old not in s:
        sys.exit(f'{rel}: text to replace not found')
    p.write_bytes(s.replace(old, new, 1).encode())

edit('meson.build',
     'from distutils.version import StrictVersion\nimport mako\nassert StrictVersion(mako.__version__) > StrictVersion("0.8.0")',
     '# Altered for lswtcs-nx: no distutils in Python 3.12.\nimport mako\nassert tuple(int(x) for x in mako.__version__.split(".")[:2]) > (0, 8)',
     'Altered for lswtcs-nx')

edit('source/compiler_iface.h',
     '\tvoid OutputDksh(const char* dkshFile);\n',
     '\tvoid OutputDksh(const char* dkshFile);\n'
     '\t// Altered for lswtcs-nx: the same bytes as OutputDksh, into memory.\n'
     '\tvoid OutputDkshToMemory(std::vector<uint8_t>& out);\n',
     'OutputDkshToMemory')
edit('source/compiler_iface.h', '#include <string.h>\n', '#include <string.h>\n#include <stdint.h>\n#include <vector>\n', '#include <vector>')

edit('source/compiler_iface.cpp',
     'void DekoCompiler::OutputRawCode(const char* rawFile)\n',
     '''// Altered for lswtcs-nx: OutputDksh's layout, written to a byte vector.
void DekoCompiler::OutputDkshToMemory(std::vector<uint8_t>& out)
{
	DkshHeader hdr = {};
	hdr.magic        = DKSH_MAGIC;
	hdr.header_sz    = sizeof(DkshHeader);
	hdr.control_sz   = Align256(sizeof(DkshHeader) + sizeof(DkshProgramHeader));
	hdr.code_sz      = Align256((m_stage != pipeline_stage_compute ? 0x80 : 0x00) + m_codeSize) + Align256(m_dataSize);
	hdr.programs_off = sizeof(DkshHeader);
	hdr.num_programs = 1;

	out.clear();
	auto put = [&out](const void* p, size_t n) { const uint8_t* b = (const uint8_t*)p; out.insert(out.end(), b, b + n); };
	auto align = [&out]() { out.resize(Align256(out.size()), 0); };
	put(&hdr, sizeof(hdr));
	put(&m_dkph, sizeof(m_dkph));
	align();
	if (m_stage != pipeline_stage_compute)
	{
		static const char s_padding[s_shaderStartOffset] = "lol nvidia why did you make us waste space here";
		put(s_padding, sizeof(s_padding));
		put(&m_nvsh, sizeof(m_nvsh));
	}
	put(m_code, m_codeSize);
	align();
	if (m_dataSize)
	{
		put(m_data, m_dataSize);
		align();
	}
}

void DekoCompiler::OutputRawCode(const char* rawFile)
''',
     'OutputDkshToMemory')
#   3. lsw_uam.cpp / lsw_uam.h: a small API for the NRO that hides Mesa's headers. uam keeps a global GL context
#      (glsl_frontend.cpp), so compiles are serialised by a mutex.
API_H = '''// Added for lswtcs-nx (not part of uam): GLSL -> DKSH in memory, for the deko3d renderer.
#pragma once
#include <cstdint>
#include <vector>
// stage: 0 vertex, 1 tess control, 2 tess eval, 3 geometry, 4 fragment, 5 compute (uam's pipeline_stage order).
// Thread-safe (one compile at a time). Returns false when the GLSL does not compile; uam prints why to stderr.
bool lsw_uam_compile(int stage, const char* glsl, std::vector<uint8_t>& dksh);
'''
API_CPP = '''// Added for lswtcs-nx (not part of uam).
#include "compiler_iface.h"
#include "lsw_uam.h"
#include <mutex>
bool lsw_uam_compile(int stage, const char* glsl, std::vector<uint8_t>& dksh)
{
	static std::mutex m;
	std::lock_guard<std::mutex> lock(m);
	if (stage < (int)pipeline_stage_vertex || stage > (int)pipeline_stage_compute) return false;
	DekoCompiler compiler{(pipeline_stage)stage};
	if (!compiler.CompileGlsl(glsl)) return false;
	compiler.OutputDkshToMemory(dksh);
	return true;
}
'''
for rel, text in (('source/lsw_uam.h', API_H), ('source/lsw_uam.cpp', API_CPP)):
    (root / rel).write_bytes(text.encode())
edit('source/meson.build', "\t'compiler_iface.cpp',\n", "\t'compiler_iface.cpp',\n\t'lsw_uam.cpp', # Altered for lswtcs-nx\n", 'lsw_uam.cpp')
print('uam edits applied')
