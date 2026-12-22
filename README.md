# iflash2zune
<img width="465" height="430" alt="image" src="https://github.com/user-attachments/assets/b2dc6c66-b8e0-431d-a64e-54db92121a5e" />

Firmware patch & tooling to make `FC1307A` microSD-to-ZIF adapters (generic
dual-TF / `iFlash85` boards) work in the **Microsoft Zune 120. It should also work in the Zune 30 but I haven't tested one yet.**.

**Status: verified working on Zune 120 hardware.** With
`fc1307_patched_ata_90fix.bin` and a microSD card, EBoot passes
disk initialization, leaves the Error 5 screen, reaches recovery
(“Connect to your PC”), and the Zune can be restored from a PC using local
firmware hosting.

PLEASE READ ALL OF THE INSTRUCTIONS.

---

## Ready-to-flash image

- File: **`fc1307_patched_ata_90fix.bin`**
- Size: **524,288 bytes (512 KiB)**
- SHA-256:
  `dd8db5995f238a67ff2068443a0ae1971878a9cd47f933709309eac5cd0cc2ca`
- Tested hardware: Zune 120 (Draco), FC1307A dual-TF adapter running
  `iFlash85`, BoyaMicro `BY25D40ESOIG` (512 KiB, TSSOP-8, 3.3 V), microSD in
  **TF1**.

  This should work with any ZIF to MicroSD boards in this style (though I'd suspect it works with all of them)
  <img width="480" alt="image" src="https://github.com/user-attachments/assets/51c53746-1260-4901-9fd2-80af5f0dc7e7" />


### What it fixes

1. **ATA IDENTIFY Word 255 integrity** — fills the required `0xA5` signature
   low byte and computes the 512-byte checksum to `0x00`.
2. **IDENTIFY string-overflow corruption** — fixes two missing NUL
   terminators that corrupted Word 47 high byte and Word 49 (`0x0E00`,
   LBA=1, DMA=0).
3. **Word 82 feature bit** — sets the OS-driver-required bit 3
   (Word 82 = `0x8809`).
4. **EXECUTE DEVICE DIAGNOSTIC (`0x90`) completion** — patches the FC1307A
   `0x90` handler at `0x91AB` (`30 59 31` → `80 2D 00`) so it returns the
   normal master-ready status instead of taking the slave/PDIAG path that
   caused EBoot to time out before `0xEF`/`0xEC` and show Error 5.
5. All four 16 KiB bank checksums are recalculated.

---

## Required steps

### 1. Flash the SPI flash chip

The adapter flash is a **BoyaMicro `BY25D40ESOIG`** — 4 Mbit / 512 KiB, 3.3 V,
**TSSOP-8 0.65 mm**. Use a 3.3 V SPI NOR programmer that supports 25-series
4 Mbit (512 KiB) devices. Whichever programmer you use, you will need a
**TSSOP-8 0.65 mm** breakout/socket/adapter or fine wires; standard 1.27 mm
SOP-8 clips do not fit this package.

1. Power off and desolder the SPI flash chip (in-circuit reads are unreliable
   because the FC1307A back-powers from the programmer).
2. In your programmer software, select the matching device (e.g. `BY25D40ESO`,
   `BY25D40`, `W25Q40`, `GD25Q40`, or generic 25-series 4 Mbit/512 KiB SPI NOR)
   and verify the chip ID is `68 40 13`.
3. Load the full **512 KiB** `fc1307_patched_ata_90fix.bin`, then run
   **Erase + Program + Verify**.
4. Read back and confirm SHA-256 matches
   `dd8db5995f238a67ff2068443a0ae1971878a9cd47f933709309eac5cd0cc2ca`.
5. Solder the chip back with correct pin-1 orientation.

#### Programmer options

Any 3.3 V, 25-series SPI NOR programmer with 4 Mbit support should work. Examples:

- **Budget — CH341A:** use a true 3.3 V / green-PCB version (or apply the 3.3 V
  logic-level mod); avoid unmodified black-PCB units that drive 5 V on the SPI
  lines.
- **Mid-range — XGecu T48 (TL866-3G):** reliable 3.3 V support; still requires a
  0.65 mm TSSOP-8 breakout/socket/leads because the bundled SOP-8 adapters are
  1.27 mm pitch.
- **Higher-end — XGecu T56 or TL866II Plus:** both support this chip class and
  voltage; same TSSOP-8 0.65 mm adapter requirement.

Do not use a 1.8 V programmer/adapter or drive the SPI lines at 5 V; the
`BY25D40ESOIG` is a 3.3 V part.

### 2. Install and boot the Zune

1. Put the microSD card in **TF1**.
2. Use the original orange Zune ZIF fle, with the
   adapter insulated from the metal cage. See photo below for correct orientation.
3. Boot the Zune 120. Error 5 should no longer appear; it should reach
   **“Connect to your PC”** recovery.

   <img width="360" alt="image" src="https://github.com/user-attachments/assets/9a9bc676-2073-4eef-a3e7-3a361785f3ea" />


### 3. Restore firmware from a PC

- Follow the normal Zune restoration steps with the Zune community servers.

---

## Optional: Prepare the microSD card

Further testing showed that preformatting the card is **not required** — the
Zune works with the card as-is. This step is optional: preformatting skips the
fragile FormatHardDrive path and lets EBoot go straight to recovery.

With the card in a USB reader, open **Admin PowerShell** in the repository
root and run:

```powershell
Get-Disk
python .\tools\prepare_zune_card.py <card_disk_number> --write --yes
```

Expected layout written by the script: MBR `E9 FD FF` + `55 AA`; partition 1 at
LBA 64 (307,200 sectors); partition 2 at LBA 307,264 (rest of card); both FAT32
type `0x0B`.

Back up any card data first — this rewrites the MBR/filesystem metadata. Do not
let Windows “Initialize/Format” the card afterward.

---

## Hardware requirements / caveats

- Supported adapter firmware: **`iFlash85` only** (the release bin is built for
  that firmware).
- Flash chip: `BY25D40ESOIG` (BY25D40 family, 4 Mbit/512 KiB, 3.3 V, TSSOP-8).
  Do not use a 1.8 V chip.
- Stock Zune capacity ceiling is 128 GiB (IDENTIFY words 60–61); capacities
  above that require a separate OS-side LBA48 patch.
- Zune 120 (Draco) is hardware-verified. Zune 30 (Keel) has similar ATA gates
  but is not verified with this image.
- Opening the Zune and desoldering/flashing the TSSOP-8 chip carry risk of
  hardware damage. Keep a backup of your own original dump.

---

## Repository contents

- `fc1307_patched_ata_90fix.bin` — ready-to-flash 512 KiB firmware image.
- `tools/prepare_zune_card.py` — optional: writes the Zune-compatible MBR +
  FAT32 card layout (Windows/Linux; destructive to existing card metadata).
- `README.md` — these instructions.

---

## Why iFlash / FC1307A boards fail on a Zune

Zune BC 120 EBoot and the Windows CE ATA driver enforce strict checks on the
`IDENTIFY DEVICE (0xEC)` response, then use `0x90`, `0xEF`, `0xEC`, `0xC6`,
`0xB0`, and `0xC4` during disk initialization. Stock `iFlash85` fails the
IDENTIFY checksum/word gates, and on the Zune's direct-PATA bus the stock
`0x90` EXECUTE DEVICE DIAGNOSTIC handler can report slave/BSY-like status or
wait on PDIAG, causing EBoot to time out before `0xEF` and display Error 5.

Thanks to the exposed, unencrypted 3.3 V SPI NOR flash, the firmware can be
dumped, patched, and flashed back.

---

## Upstream projects & references

This work builds on prior research and tooling from the retro-storage, iPod,
console-modding, and Zune communities:

- **MCtek** — `FC1307A` firmware revision table, Rev 1.5/3.72 analysis, IOP
  bypass and C/H/S patches:
  https://zenn.dev/mctek/articles/306d1afc153c0b?locale=en
- **Adam Mnemonic (`amnemonic/fc1307-tools`)** — `FC1307A` over-ATA dump/write
  utilities and Rev 3.72 8051 disassembly:
  https://github.com/amnemonic/fc1307-tools
- **uyjulian** — `FC1307A` 8051 Ghidra reverse-engineering notes and ATA
  dispatch table:
  https://gist.github.com/uyjulian/4611fa6c234fb2bbde21fb65747bab95
  (pinout notes: https://gist.github.com/uyjulian/738b778a4e2a81b257fad1469dcb2d8c)
- **pcm720 (`pcm720/fc1307-tools`)** & **DanielFergisz
  (`DanielFergisz/FC1307A-PSX-DVR`)** — `FC1307A` 8051 patching
  implementations:
  https://github.com/pcm720/fc1307-tools/tree/sce-security ·
  https://github.com/DanielFergisz/FC1307A-PSX-DVR
- **João Pedro Gonçalves (Secure Base)** — `BY25D40` / `FC1307A` SPI flashing
  walkthrough and adapter teardown:
  https://securebase.substack.com/p/the-wonder-world-of-ipod-storage
- **Adam K / Internet Archive (`sd2ide_fc1307a_fw`)** — stock `FC1307A`
  firmware archive and schematic:
  https://archive.org/details/sd2ide_fc1307a_fw
- **KeithJackal (`KeithJackal/z2h-zif-flex`)** — reverse-engineered Zune
  80/120 39-pin→40-pin HDD ZIF flex:
  https://github.com/KeithJackal/z2h-zif-flex
- **Zune local firmware restore / offline update projects:**
  - **ZuneDev/ZuneModdingHelper** and **zunes/ZuneModdingFirmwareWebServer** —
    local firmware update/hosting tooling:
    https://github.com/zunes/ZuneModdingFirmwareWebServer
  - **simulacra10/zunefirmware-upgrade** — local hosts redirect + web server
    with baseline CABs:
    https://github.com/simulacra10/zunefirmware-upgrade
  - **Casper.im — Zune Firmware Recovery**:
    https://casper.im/zune-recovery
  - **Scott Hanselman — Updating the firmware on your Zune without Microsoft**:
    https://www.hanselman.com/blog/how-to-update-the-firmware-on-your-zune-without-microsoft-dammit
  - **Mad Mod Labs** — Zune local firmware restore guide:
    https://madmodlabs.com/2024/04/29/how-i-built-a-super-microsoft-zune
  - **Wye Oak Mobile Device Repair** — Zune 120 128 GB ZIF SSD upgrade and
    ribbon orientation reference:
    https://www.youtube.com/watch?v=tWBmX6y4Ep8
- **ZuneFirmware / `atrainn/zoon`** — Draco/Keel `EBoot.bin` and
  `pmc_atapi_mx32.dll` disassembly and analysis.

---

## License / affiliation

Not affiliated with Microsoft, BoyaMicro, Dxingtek/KTC, iFlash, or any
programmer vendor or ZuneDev. Use at your own risk. No original vendor ROM dump is included; the
released binary is a patched image provided for convenience.
