ENTRY(_start)
__link_base = 0x30000000;
SECTIONS
{
  . = __link_base;
  .text : { *(.text.entry) *(.text*) }
  .rodata : { *(.rodata*) }
  .data : { *(.data*) }
  . = ALIGN(4);
  __data_end = .;
  .bss (NOLOAD) : { __bss_start = .; *(.bss*) *(COMMON) . = ALIGN(4); __bss_end = .; }
  . = ALIGN(16);
  . += 0x10000;
  __stack_top = .;
}
__image_size = __data_end - __link_base;
