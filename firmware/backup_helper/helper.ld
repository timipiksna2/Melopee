/* Everything in memory; the chip's ROM starts a memory-only .uf2 at its lowest address. */
MEMORY { RAM (rwx) : ORIGIN = 0x20000000, LENGTH = 128K }
ENTRY(_entry)
SECTIONS {
  .all : { KEEP(*(.start)) *(.text*) *(.rodata*) *(.data*) . = ALIGN(4); } > RAM
  .bss (NOLOAD) : { __bss_start__ = .; *(.bss*) *(COMMON) . = ALIGN(4); __bss_end__ = .; } > RAM
  /DISCARD/ : { *(.ARM.exidx*) *(.comment) *(.ARM.attributes) }
}
