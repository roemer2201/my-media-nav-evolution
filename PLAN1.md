# Media Nav Evolution 9.1.3 development and test lab

Keep the lab outside the offline packaging tools. Work on local copies only.
Do not commit firmware, third-party sources, SDKs or generated executables.
The [device approval boundary](docs/plan.md) stays in place.

1. Check the Windows CE NK image, load its records into emulated MIPS32 LE
   memory and trace startup up to the first unsupported operation or a budget.
   Identify the missing hardware from observations. A stopped trace must be
   distinguishable from a successful OS boot.
2. Run the Bluetooth code under controlled inputs. Compare original and BT5
   against the same buffer sequence, without changing the source. Separate
   simulated audio events from real latency and driver measurements.
3. Build an original C application and run the resulting MIPS Windows CE PE
   in a small user-mode lab with explicit API substitutes and an interactive
   display. Provide firmware-free tests and a reproducible Linux setup.
4. Check against the documented 9.1.3 artifacts when available, record the
   actual limits and describe how to reproduce the checks locally.

KVM on an x86 host cannot run these MIPS instructions natively. Neither the
[QEMU MIPS machines](https://www.qemu.org/docs/master/system/target-mips.html)
nor the [CERF device list](https://cerf.cx/devices/) identify this LG board.
A complete virtual head unit needs the board's boot contract and device
models, including interrupts, timers, storage, display, input and MICOM.
