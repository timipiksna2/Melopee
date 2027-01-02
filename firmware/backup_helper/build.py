"""Builds backup_helper.uf2 with the compiler and chip headers of the Arduino RP2040 core."""
import os
import re
import struct
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).parent
RAM, FAMILY, PAGE = 0x20000000, 0xE48BFF56, 256


def newest(folder: Path) -> Path:
    """The highest version in it; as text, 5.9 would come after 5.10."""
    return max(folder.iterdir(), key=lambda p: [int(n) for n in re.findall(r"\d+", p.name)])


def uf2(data: bytes) -> bytes:
    data += bytes(-len(data) % PAGE)
    n = len(data) // PAGE
    return b"".join(struct.pack("<8I", 0x0A324655, 0x9E5D5157, 0x2000, RAM + i * PAGE, PAGE, i, n, FAMILY)
                    + data[i * PAGE:(i + 1) * PAGE] + bytes(476 - PAGE) + struct.pack("<I", 0x0AB16F30)
                    for i in range(n))


def main() -> None:
    core = Path(os.environ["LOCALAPPDATA"], "Arduino15/packages/rp2040")
    sdk, tools = newest(core / "hardware/rp2040") / "pico-sdk/src", newest(core / "tools/pqt-gcc") / "bin"
    out = Path(sys.argv[1] if len(sys.argv) > 1 else HERE / "build")
    out.mkdir(exist_ok=True)
    inc = [sdk / p / "include" for p in ("rp2040/hardware_regs", "rp2040/hardware_structs", "rp2040/pico_platform",
                                         "rp2_common/hardware_base", "rp2_common/pico_platform_compiler",
                                         "rp2_common/pico_platform_sections", "rp2_common/pico_platform_panic",
                                         "rp2_common/pico_platform_common", "common/pico_base_headers")]
    (out / "pico").mkdir(exist_ok=True)
    for name in ("config_autogen.h", "version.h"):  # the SDK's headers ask for these; nothing in them is needed
        (out / "pico" / name).write_text("")
    inc.append(out)
    subprocess.run([tools / "arm-none-eabi-gcc", "-mcpu=cortex-m0plus", "-mthumb", "-Os", "-ffreestanding", "-nostdlib",
                    "-fno-tree-loop-distribute-patterns", "-Wall", "-Wextra", "-Werror", "-DPICO_RP2040=1", "--param=min-pagesize=0",  # address 0 is the ROM here
                    "-DPICO_NO_FLASH=1", *(f"-I{p}" for p in inc), "-T", HERE / "helper.ld", HERE / "helper.c",
                    "-lgcc", "-Wl,--gc-sections,--no-warn-rwx-segments", "-o", out / "helper.elf"], check=True)
    subprocess.run([tools / "arm-none-eabi-objcopy", "-O", "binary", out / "helper.elf", out / "helper.bin"], check=True)
    data = (out / "helper.bin").read_bytes()
    (out / "backup_helper.uf2").write_bytes(uf2(data))
    print(f"backup_helper.uf2: {len(data)} bytes of program, in memory only")


if __name__ == "__main__":
    main()
