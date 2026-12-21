#!/usr/bin/env bash
# Compare actual post-RA FEX IR from a prepared offline build and a patched copy.
set -euo pipefail
ulimit -c 0
root=$(cd "$(dirname "$0")/.." && pwd)
baseline=$(realpath "${1:-$root/build/fibers/lifetime-current}")
pass=FEXCore/Source/Interface/IR/Passes/RegisterAllocationPass.cpp
if [[ ! -f "$baseline/fexbuild/compile_commands.json" || ! -f "$baseline/fex-src/$pass" ]]; then
    printf 'Expected a prepared local FEX build with fex-src and fexbuild/compile_commands.json\n' >&2
    exit 2
fi
mkdir -p "$root/build/ra-trial"
work=$(mktemp -d "$root/build/ra-trial/test.XXXXXXXX")
printf 'Artifacts: %s\n' "$work"
mkdir -p "$work/$(dirname "$pass")"
cp -- "$baseline/fex-src/$pass" "$work/$pass"
patch --batch --forward --silent --fuzz=0 -p1 -d "$work" < "$root/patches/fex/ra-seen-storage.patch"
export TMPDIR="$work"
if [[ ${SANITIZE:-0} == 1 ]]; then
    # LeakSanitizer requires process tracing, which the workspace sandbox denies.
    export ASAN_OPTIONS="${ASAN_OPTIONS:+$ASAN_OPTIONS:}detect_leaks=0"
fi

cat > "$work/fixture.cpp" <<'CPP'
#include "Interface/IR/IREmitter.h"
#include "Interface/IR/Passes.h"
#include "Interface/IR/Passes/RegisterAllocationPass.h"
#include "Interface/IR/RegisterAllocationData.h"

#include <FEXCore/fextl/sstream.h>

#include <array>
#include <cstdio>
#include <cstdlib>
#include <ctime>
#include <memory>
#include <string_view>

namespace IR = FEXCore::IR;
using IR::Ref;
constexpr auto Q = IR::OpSize::i64Bit;
constexpr auto V = IR::OpSize::i128Bit;
constexpr auto W = IR::OpSize::i32Bit;
constexpr unsigned Scratch = offsetof(FEXCore::Core::CPUState, avx_high);

struct Shape {
  const char* Name;
  unsigned Slots;
  unsigned GuestInstructions;
  bool Wide {};
  bool Sparse {};
  bool MultipleBlocks {};
  bool StaticRA {};
};

constexpr Shape Shapes[] = {
  {"local-128", 128, 40}, {"wide-128", 128, 40, true},
  {"local-2048", 2048, 256}, {"wide-2048", 2048, 256, true},
  {"threshold-plus-one", 2049, 256}, {"ratio-boundary", 128, 4},
  {"ratio-below", 128, 3, false, true}, {"unknown-guests", 128, 0},
  {"sparse-32768", 32768, 16, false, true},
  {"multi-block-spills", 512, 120, true, false, true},
  {"static-ra", 128, 32, false, false, false, true},
};

void Generate(IR::IREmitter& Emit, const Shape& Case, unsigned Seed) {
  Emit.ReownOrClaimBuffer();
  auto Header = Emit._IRHeader(Emit.Invalid(), 0, 0, Case.GuestInstructions, 0);
  Ref Entry = Emit.CreateCodeNode(true, 0);
  Header.first->Blocks = Emit.ViewIR().WrapNode(Entry);
  Emit.SetCurrentCodeBlock(Entry);
  if (Case.MultipleBlocks) {
    Ref Work = Emit.CreateNewCodeBlockAfter(Entry);
    Emit._Jump(Work);
    Emit.SetCurrentCodeBlock(Work);
  }

  std::array<Ref, 24> LiveGPR {};
  std::array<Ref, 12> LiveFPR {};
  Ref Value = Emit._LoadContextGPR(Q, Scratch);
  if (Case.Wide) {
    for (unsigned Index = 0; Index < LiveGPR.size(); ++Index) {
      LiveGPR[Index] = Emit._LoadContextGPR(Q, Scratch + 8 * (1 + Index));
    }
    for (unsigned Index = 0; Index < LiveFPR.size(); ++Index) {
      LiveFPR[Index] = Emit._LoadContextFPR(V, Scratch + 16 * Index);
    }
  }

  const unsigned Tail = 3 + (Case.Wide ? (LiveGPR.size() + LiveFPR.size()) * 2 : 0) + (Case.StaticRA ? 4 : 0);
  while (Emit.ViewIR().GetSSACount() < Case.Slots - Tail) {
    if (Case.Sparse) {
      auto Previous = Emit.GetWriteCursor();
      Emit.RemovePostRA(Emit._Dummy());
      Emit.SetWriteCursor(Previous);
    } else {
      Value = Emit._Xor(Q, Value, Value);
    }
  }
  if (Case.Wide) {
    for (unsigned Index = 0; Index < LiveGPR.size(); ++Index) {
      Ref Operand = LiveGPR[(Seed + Index) % LiveGPR.size()];
      Value = Emit._Add(Q, Value, Operand);
      Emit._StoreContextGPR(Q, Operand, Scratch + 8 * Index);
    }
    for (unsigned Index = 0; Index < LiveFPR.size(); ++Index) {
      Ref Operand = LiveFPR[(Seed + Index) % LiveFPR.size()];
      Emit._StoreContextFPR(V, Emit._VAdd(V, W, Operand, Operand), Scratch + 16 * Index);
    }
  }
  if (Case.StaticRA) {
    Ref Fixed = Emit._LoadRegister(0, IR::RegClass::GPR, Q);
    Value = Emit._Add(Q, Value, Fixed);
    const auto Store = Emit._StoreRegister(Value, Q);
    Store.Node->Reg = IR::PhysicalRegister(IR::RegClass::GPRFixed, 0).Raw;
    Value = Emit._LoadRegister(0, IR::RegClass::GPR, Q);
  }
  Emit._StoreContextGPR(Q, Value, Scratch);
  Emit._ExitFunction(Q, Emit._InlineConstant(8), IR::BranchHint::None, Emit.Invalid(), Emit.Invalid());
  if (Emit.ViewIR().GetSSACount() != Case.Slots) {
    std::fprintf(stderr, "%s: expected %u SSA slots, created %zu\n", Case.Name, Case.Slots, Emit.ViewIR().GetSSACount());
    std::abort();
  }
}

uint64_t ThreadNanos() {
  timespec Time;
  if (clock_gettime(CLOCK_THREAD_CPUTIME_ID, &Time) != 0) {
    std::abort();
  }
  return uint64_t(Time.tv_sec) * 1'000'000'000 + Time.tv_nsec;
}

int main(int argc, char** argv) {
  LogMan::Throw::InstallHandler([](const char* Message) { std::fprintf(stderr, "%s\n", Message); });
  const bool Benchmark = argc == 2 && std::string_view(argv[1]) == "bench";
  if (argc != 1 && !Benchmark) {
    return 1;
  }
  auto Pass = IR::CreateRegisterAllocationPass(nullptr);
  auto& Allocator = static_cast<IR::RegisterAllocationPass&>(*Pass);
  Allocator.AddRegisters(IR::RegClass::Invalid, 0);
  Allocator.AddRegisters(IR::RegClass::GPR, 8);
  Allocator.AddRegisters(IR::RegClass::GPRFixed, 18);
  Allocator.AddRegisters(IR::RegClass::FPR, 6);
  Allocator.AddRegisters(IR::RegClass::FPRFixed, 16);
  Allocator.AddRegisters(IR::RegClass::Complex, 0);
  Allocator.SetNumPairRegs(4);
  FEXCore::Utils::PooledAllocatorMalloc Pool;

  if (!Benchmark) {
    IR::IREmitter Emit(Pool, false);
    // Alternate storage types across subsequent invocations of the same pass.
    for (unsigned Seed = 0; Seed < 12; ++Seed) {
      for (auto& Case : Shapes) {
        Generate(Emit, Case, Seed);
        Pass->Run(&Emit);
        auto View = Emit.ViewIR();
        unsigned GPRSpills = 0;
        unsigned FPRSpills = 0;
        unsigned Fills = 0;
        for (auto [Block, BlockOp] : View.GetBlocks()) {
          for (auto [Node, Op] : View.GetCode(Block)) {
            if (Op->Op == IR::OP_SPILLREGISTER) {
              auto Spill = Op->C<IR::IROp_SpillRegister>();
              GPRSpills += Spill->Class == IR::RegClass::GPR;
              FPRSpills += Spill->Class == IR::RegClass::FPR;
            }
            Fills += Op->Op == IR::OP_FILLREGISTER;
          }
        }
        if (!View.GetHeader()->PostRA || (Case.Wide && (!GPRSpills || !FPRSpills || !Fills || !View.GetHeader()->SpillSlots))) {
          std::fprintf(stderr, "%s: expected post-RA IR, with spills and fills for wide cases\n", Case.Name);
          return 2;
        }
        fextl::ostringstream Dump;
        IR::Dump(&Dump, &View);
        std::printf("%s/%u slots=%u gpr-spills=%u fpr-spills=%u fills=%u spill-slots=%u\n%s\n",
                    Case.Name, Seed, Case.Slots, GPRSpills, FPRSpills, Fills, View.GetHeader()->SpillSlots,
                    Dump.str().c_str());
        // The human-readable dump omits the raw operand kill flags.
        for (auto [Block, BlockOp] : View.GetBlocks()) {
          for (auto [Node, Op] : View.GetCode(Block)) {
            const unsigned Arguments = IR::GetRAArgs(Op->Op);
            unsigned Kills = 0;
            for (unsigned Index = 0; Index < Arguments; ++Index) {
              Kills |= unsigned(Op->Args[Index].HasKill()) << Index;
            }
            std::printf("%x,", Kills);
          }
          std::puts("");
        }
        Emit.DelayedDisownBuffer();
      }
    }
    return 0;
  }

  constexpr unsigned Batch = 12;
  std::array<std::unique_ptr<IR::IREmitter>, Batch> Emitters;
  for (auto& Emit : Emitters) {
    Emit = std::make_unique<IR::IREmitter>(Pool, false);
  }
  for (auto& Case : Shapes) {
    if (Case.StaticRA) {
      continue;
    }
    const unsigned Rounds = Case.Slots > 4096 ? 64 : 512;
    uint64_t Elapsed = 0;
    for (unsigned Round = 0; Round < Rounds + 32; ++Round) {
      for (unsigned Index = 0; Index < Batch; ++Index) {
        Generate(*Emitters[Index], Case, Round + Index);
      }
      const uint64_t Start = ThreadNanos();
      for (auto& Emit : Emitters) {
        Pass->Run(Emit.get());
      }
      const uint64_t End = ThreadNanos();
      for (auto& Emit : Emitters) {
        Emit->DelayedDisownBuffer();
      }
      if (Round >= 32) {
        Elapsed += End - Start;
      }
    }
    std::printf("%s,%u,%.3f\n", Case.Name, Batch * Rounds, double(Elapsed) / (Batch * Rounds));
  }
}
CPP

python3 - "$baseline" "$work" "$pass" <<'PYTHON'
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys

baseline, work, pass_path = map(Path, sys.argv[1:])
source = baseline / 'fex-src'
commands = json.loads((baseline / 'fexbuild/compile_commands.json').read_text())
entry = next(command for command in commands if command['file'].endswith(str(pass_path)))
includes = [flag for flag in shlex.split(entry['command']) if flag.startswith('-I')]
flags = [
    os.environ.get('CXX', 'clang++'), '-std=gnu++20', '-O3', '-DNDEBUG',
    '-DASSERTIONS_ENABLED=1', '-DARCHITECTURE_x86_64=1',
    '-DFEXCORE_HAS_PRESERVE_ALL_ATTR=0', '-DFEXCORE_PRESERVE_ALL_ATTR=',
    '-DJIT_ARM64', '-mcx16', '-fno-exceptions', '-fno-strict-aliasing',
    '-ffunction-sections', '-fdata-sections', '-Wno-deprecated-enum-enum-conversion',
    *includes,
]
if os.environ.get('SANITIZE') == '1':
    flags += ['-O1', '-g', '-fsanitize=address,undefined', '-fno-sanitize-recover=all']
core = source / 'FEXCore/Source'
common = {
    'fixture': work / 'fixture.cpp',
    'emitter': core / 'Interface/IR/IREmitter.cpp',
    'dump': core / 'Interface/IR/IRDumper.cpp',
    'cpuid': core / 'Interface/Core/CPUID.cpp',
    'hooks': core / 'Utils/AllocatorHooks.cpp',
    'log': core / 'Utils/LogManager.cpp',
    'assert': core / 'Utils/ForcedAssert.cpp',
    'fmt': source / 'External/fmt/src/format.cc',
}
variants = {'baseline': source / pass_path, 'candidate': work / pass_path}


def compile_object(unit):
    name, path = unit
    subprocess.run([*flags, '-c', path, '-o', work / (name + '.o')], check=True)


with ThreadPoolExecutor(max_workers=4) as executor:
    list(executor.map(compile_object, {**common, **variants}.items()))
for variant in variants:
    objects = [work / (name + '.o') for name in [*common, variant]]
    subprocess.run([*flags, '-Wl,--gc-sections', '-pthread', *objects, '-o', work / variant], check=True)
PYTHON

for variant in baseline candidate; do
    "$work/$variant" > "$work/$variant.ir"
done
cmp "$work/baseline.ir" "$work/candidate.ir"
printf 'Matching post-RA IR, kill flags and spill counts for %s cases\n' "$(grep -c 'gpr-spills=' "$work/baseline.ir")"
