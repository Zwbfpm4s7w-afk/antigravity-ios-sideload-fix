#!/usr/bin/env python3
"""
Antigravity iOS Sideload Login Fix Patcher

Fixes the Google sign-in error (`code=14: The account's details could not be loaded.`)
when sideloading Antigravity for iOS (`com.google.Antigravity`) with a personal Apple ID
or third-party signing certificate.

Instead of hardcoding version-specific offsets, this script parses the ARM64 Mach-O
Objective-C metadata (`__objc_classlist`) inside `Payload/Antigravity.app/Antigravity`
to dynamically locate the 7 Google SSO Keychain methods and patch them to use the app's
private Keychain space (no shared Keychain Access Group entitlement required).

Zero external dependencies — Python 3.8+ standard library only.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import plistlib
import struct
import sys
import zipfile
from dataclasses import dataclass
from pathlib import Path


TARGET_BINARY_IN_IPA = "Payload/Antigravity.app/Antigravity"
TARGET_INFO_PLIST_IN_IPA = "Payload/Antigravity.app/Info.plist"
MH_MAGIC_64 = 0xFEEDFACF
LC_SYMTAB = 0x2
LC_DYSYMTAB = 0xB
LC_SEGMENT_64 = 0x19

SIDELOAD_INFO_PLIST_PATCHES = {
    "LSSupportsOpeningDocumentsInPlace": True,
    "UIFileSharingEnabled": True,
}

# ARM64 little-endian instruction sequences
MOV_W0_1_RET = struct.pack("<II", 0x52800020, 0xD65F03C0)  # mov w0, #1 ; ret
MOV_X0_0_RET = struct.pack("<II", 0xD2800000, 0xD65F03C0)  # mov x0, #0 ; ret
RET_ONLY = struct.pack("<I", 0xD65F03C0)                   # ret

TARGET_BUNDLE_ID = b"com.google.Antigravity"


def encode_adrp_add_ret(func_vm: int, target_vm: int) -> bytes:
    """Encode ARM64: ADRP x0, page(target); ADD x0, x0, #off(target); RET."""
    pc_page = func_vm & ~0xFFF
    tgt_page = target_vm & ~0xFFF
    page_diff = (tgt_page - pc_page) >> 12
    if not (-(1 << 20) <= page_diff < (1 << 20)):
        raise ValueError(f"ADRP target out of range: 0x{func_vm:X} -> 0x{target_vm:X}")
    immlo = page_diff & 0x3
    immhi = (page_diff >> 2) & 0x7FFFF
    adrp = 0x90000000 | (immlo << 29) | (immhi << 5) | 0
    add = 0x91000000 | ((target_vm & 0xFFF) << 10)
    return struct.pack("<III", adrp, add, 0xD65F03C0)


def encode_bl(from_vm: int, target_vm: int) -> bytes:
    """Encode ARM64 BL instruction from `from_vm` to `target_vm`."""
    diff = (target_vm - from_vm) >> 2
    if not (-(1 << 25) <= diff < (1 << 25)):
        raise ValueError(f"BL target out of range: 0x{from_vm:X} -> 0x{target_vm:X}")
    return struct.pack("<I", 0x94000000 | (diff & 0x03FFFFFF))


def apply_bundle_id_spoof_patches(
    raw_bin: bytearray,
    methods: dict[str, int],
    verify_only: bool = False,
) -> tuple[int, int]:
    """
    Redirect in-binary `[[NSBundle mainBundle] bundleIdentifier]` calls and
    Google SSO/GPC bundle ID helpers to return the constant CFString
    `@"com.google.Antigravity"`. System frameworks (UIKit / DocumentManager /
    FileProvider) keep seeing the real signed CFBundleIdentifier so the file
    picker works when re-signed with a different Bundle ID.
    """
    (ncmds,) = struct.unpack_from("<I", raw_bin, 16)
    off = 32
    sections: dict[tuple[str, str], tuple[int, int, int]] = {}
    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from("<II", raw_bin, off)
        if cmd == LC_SEGMENT_64:
            segname = raw_bin[off + 8 : off + 24].split(b"\x00", 1)[0].decode("latin1")
            (nsects,) = struct.unpack_from("<I", raw_bin, off + 64)
            soff = off + 72
            for _ in range(nsects):
                sectname = raw_bin[soff : soff + 16].split(b"\x00", 1)[0].decode("latin1")
                addr, size, foff = struct.unpack_from("<QQI", raw_bin, soff + 32)
                sections[(segname, sectname)] = (addr, size, foff)
                soff += 80
        off += cmdsize

    cf_vm: int | None = None
    if ("__DATA_CONST", "__cfstring") in sections:
        addr, size, foff = sections[("__DATA_CONST", "__cfstring")]
        for i in range(0, size, 32):
            _, _, ptr, slen = struct.unpack_from("<QQQQ", raw_bin, foff + i)
            str_foff = ptr & 0xFFFFFFFF
            if (
                slen == len(TARGET_BUNDLE_ID)
                and str_foff + slen <= len(raw_bin)
                and bytes(raw_bin[str_foff : str_foff + slen]) == TARGET_BUNDLE_ID
            ):
                cf_vm = addr + i
                break

    if cf_vm is None:
        raise ValueError("Could not locate CFString @'com.google.Antigravity' in __cfstring.")

    gpc_off = methods.get("+[GPCDeviceInfo bundleId]")
    fcd_off = methods.get("+[FCDRPCAuthorizerUtils addBundleIDToHTTPHeaders:]")
    sso_init_off = methods.get("-[SSOConfiguration initWithClientID:supportedAccountServices:]")
    if gpc_off is None or fcd_off is None or sso_init_off is None:
        raise ValueError("Missing required Bundle ID helper ObjC methods.")

    # Extract objc_msgSend$mainBundle and objc_msgSend$bundleIdentifier stub VMs
    bls: list[int] = []
    for d in range(0, 0x70, 4):
        w = struct.unpack_from("<I", raw_bin, fcd_off + d)[0]
        if (w & 0xFC000000) == 0x94000000:
            imm = w & 0x03FFFFFF
            if imm & (1 << 25):
                imm -= 1 << 26
            bls.append(0x100000000 + fcd_off + d + (imm << 2))
    if len(bls) < 7:
        raise ValueError("Unexpected instruction layout in +[FCDRPCAuthorizerUtils addBundleIDToHTTPHeaders:].")

    main_bundle_vm = bls[4]
    bundle_id_vm = bls[6]

    text_vm, text_size, text_foff = sections[("__TEXT", "__text")]
    gpc_vm = text_vm + (gpc_off - text_foff)
    gpc_patch = encode_adrp_add_ret(gpc_vm, cf_vm)

    # Find all `BL mainBundle` -> `BL bundleIdentifier` pairs within 24 bytes in __TEXT,__text
    bl_sites: list[int] = []
    last_mb = -999
    for i in range(0, text_size, 4):
        foff_cur = text_foff + i
        w = struct.unpack_from("<I", raw_bin, foff_cur)[0]
        if (w & 0xFC000000) == 0x94000000:
            imm = w & 0x03FFFFFF
            if imm & (1 << 25):
                imm -= 1 << 26
            tgt = text_vm + i + (imm << 2)
            if tgt == main_bundle_vm:
                last_mb = foff_cur
            elif tgt == bundle_id_vm and (foff_cur - last_mb) <= 24:
                bl_sites.append(foff_cur)

    # Also include SSOConfiguration initWithClientID:supportedAccountServices: bundleIdentifier call
    for d in range(0, 0x200, 4):
        foff_cur = sso_init_off + d
        w = struct.unpack_from("<I", raw_bin, foff_cur)[0]
        if (w & 0xFC000000) == 0x94000000:
            imm = w & 0x03FFFFFF
            if imm & (1 << 25):
                imm -= 1 << 26
            if (0x100000000 + foff_cur + (imm << 2)) == bundle_id_vm:
                if foff_cur not in bl_sites:
                    bl_sites.append(foff_cur)
                break

    applied = 0
    already = 0

    # 1. Patch +[GPCDeviceInfo bundleId] to return constant CFString @"com.google.Antigravity"
    if bytes(raw_bin[gpc_off : gpc_off + len(gpc_patch)]) == gpc_patch:
        already += 1
    elif not verify_only:
        raw_bin[gpc_off : gpc_off + len(gpc_patch)] = gpc_patch
        applied += 1

    # 2. Redirect all in-binary mainBundle.bundleIdentifier call sites to +[GPCDeviceInfo bundleId]
    for foff_cur in bl_sites:
        cur_vm = text_vm + (foff_cur - text_foff)
        bl_bytes = encode_bl(cur_vm, gpc_vm)
        if bytes(raw_bin[foff_cur : foff_cur + 4]) == bl_bytes:
            already += 1
        elif not verify_only:
            raw_bin[foff_cur : foff_cur + 4] = bl_bytes
            applied += 1

    print(
        f"[*] Bundle ID spoof patch: CFString @ 0x{cf_vm:X}, helper +[GPCDeviceInfo bundleId] @ 0x{gpc_off:08X}, "
        f"{len(bl_sites)} mainBundle.bundleIdentifier call site(s) ({applied} patched, {already} already)."
    )
    return applied, already


def apply_docpicker_ascopy_patch(
    raw_bin: bytearray,
    verify_only: bool = False,
) -> tuple[int, int]:
    """
    Inject a small position-independent ARM64 startup initializer into the trailing
    zero padding of `__TEXT` (and 16 bytes of `__DATA` tail BSS) via `__TEXT,__init_offsets`.
    At launch it hooks `-[UIDocumentPickerViewController initForOpeningContentTypes:asCopy:]`
    and `-[UIDocumentPickerViewController initForOpeningContentTypes:]` so `asCopy` is always
    `YES`. This lets the iOS file picker work even when the signed `application-identifier`
    does not match `CFBundleIdentifier` (`com.google.Antigravity`).
    """
    (ncmds,) = struct.unpack_from("<I", raw_bin, 16)
    off = 32
    symtab = None
    dysymtab = None
    stubs_sect = None
    init_sect = None
    text_seg = None
    text_max_end = 0
    data_seg = None
    data_max_vm = 0

    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from("<II", raw_bin, off)
        if cmd == LC_SEGMENT_64:
            segname = raw_bin[off + 8 : off + 24].split(b"\x00", 1)[0].decode("latin1")
            vmaddr, vmsize, fileoff, filesize = struct.unpack_from("<QQQQ", raw_bin, off + 24)
            (nsects,) = struct.unpack_from("<I", raw_bin, off + 64)
            if segname == "__TEXT":
                text_seg = (vmaddr, vmsize, fileoff, filesize)
            elif segname == "__DATA":
                data_seg = (vmaddr, vmsize, fileoff, filesize)
            soff = off + 72
            for _ in range(nsects):
                sectname = raw_bin[soff : soff + 16].split(b"\x00", 1)[0].decode("latin1")
                addr, size, foff, _, _, _, _, res1, res2 = struct.unpack_from("<QQIIIIIII", raw_bin, soff + 32)
                if segname == "__TEXT":
                    if foff + size > text_max_end:
                        text_max_end = foff + size
                    if sectname == "__stubs":
                        stubs_sect = (addr, size, foff, res1, res2)
                    elif sectname == "__init_offsets":
                        init_sect = (addr, size, foff)
                elif segname == "__DATA":
                    if addr + size > data_max_vm:
                        data_max_vm = addr + size
                soff += 80
        elif cmd == LC_SYMTAB:
            symtab = struct.unpack_from("<IIII", raw_bin, off + 8)
        elif cmd == LC_DYSYMTAB:
            dysymtab = struct.unpack_from("<18I", raw_bin, off + 8)
        off += cmdsize

    if not (text_seg and data_seg and stubs_sect and init_sect and symtab and dysymtab):
        raise ValueError("Missing required Mach-O segments/tables for DocumentPicker asCopy hook.")

    text_vm, _, text_foff, text_fsize = text_seg
    data_vm, data_vmsize, _, _ = data_seg
    cave_foff = (text_max_end + 0xFFF) & ~0xFFF
    cave_size = 0x300
    if cave_foff + cave_size > text_foff + text_fsize:
        raise ValueError("Insufficient trailing zero padding in __TEXT for DocumentPicker hook.")
    cave_va = text_vm + (cave_foff - text_foff)

    bss_va = (data_max_vm + 0xFFF) & ~0xFFF
    if bss_va + 0x10 > data_vm + data_vmsize:
        raise ValueError("Insufficient trailing BSS space in __DATA for DocumentPicker hook.")
    g_orig_imp = bss_va
    g_sel_ascopy = bss_va + 8

    # Resolve required ObjC runtime + dlsym stubs
    symoff, nsyms, stroff, _ = symtab
    indirectsymoff = dysymtab[12]
    stubs_addr, stubs_size, _, stubs_idx, stubs_stride = stubs_sect
    needed = {
        "_dlsym",
        "_objc_getClass",
        "_class_getInstanceMethod",
        "_method_getImplementation",
        "_method_setImplementation",
    }
    stubs: dict[str, int] = {}
    for k in range(stubs_size // stubs_stride):
        sym_idx = struct.unpack_from("<I", raw_bin, indirectsymoff + (stubs_idx + k) * 4)[0]
        if sym_idx >= nsyms:
            continue
        n_strx = struct.unpack_from("<I", raw_bin, symoff + sym_idx * 16)[0]
        end = raw_bin.find(b"\x00", stroff + n_strx)
        if end == -1:
            continue
        name = raw_bin[stroff + n_strx : end].decode("latin1", "ignore")
        if name in needed:
            stubs[name] = stubs_addr + k * stubs_stride

    missing_stubs = needed - stubs.keys()
    if missing_stubs:
        raise ValueError(f"Missing required runtime stubs: {sorted(missing_stubs)}")

    _, init_size, init_foff = init_sect
    last_init_foff = init_foff + init_size - 4
    cur_init_rel = struct.unpack_from("<I", raw_bin, last_init_foff)[0]

    fn_hook_ascopy = cave_va + 0x000
    fn_hook_open = cave_va + 0x020
    fn_init = cave_va + 0x050
    str_sel_reg = cave_va + 0x200
    str_uidoc = cave_va + 0x220
    str_sel_ascopy = cave_va + 0x240
    str_sel_open = cave_va + 0x270

    # Idempotency check
    if text_vm + cur_init_rel == fn_init and bytes(raw_bin[cave_foff + 0x200 : cave_foff + 0x211]) == b"sel_registerName\x00":
        print(f"[*] DocumentPicker asCopy hook: ALREADY @ 0x{cave_va:X}")
        return 0, 1

    if not all(b == 0 for b in raw_bin[cave_foff : cave_foff + cave_size]):
        raise ValueError(f"__TEXT cave at 0x{cave_foff:X} is not zero-filled.")

    orig_init_va = text_vm + cur_init_rel

    def enc_adrp(rd: int, pc: int, target: int) -> int:
        imm = ((target & ~0xFFF) - (pc & ~0xFFF)) >> 12
        if not (-(1 << 20) <= imm < (1 << 20)):
            raise ValueError(f"ADRP out of range: 0x{pc:X} -> 0x{target:X}")
        return (1 << 31) | ((imm & 0x3) << 29) | (0x10 << 24) | (((imm >> 2) & 0x7FFFF) << 5) | rd

    def enc_add_imm(rd: int, rn: int, imm12: int) -> int:
        return 0x91000000 | (imm12 << 10) | (rn << 5) | rd

    def enc_ldr_uoff64(rt: int, rn: int, offset: int) -> int:
        return 0xF9400000 | ((offset // 8) << 10) | (rn << 5) | rt

    def enc_str_uoff64(rt: int, rn: int, offset: int) -> int:
        return 0xF9000000 | ((offset // 8) << 10) | (rn << 5) | rt

    def enc_b(pc: int, target: int, link: bool = False) -> int:
        imm26 = (target - pc) >> 2
        if not (-(1 << 25) <= imm26 < (1 << 25)):
            raise ValueError(f"B/BL out of range: 0x{pc:X} -> 0x{target:X}")
        return (0x94000000 if link else 0x14000000) | (imm26 & 0x03FFFFFF)

    def enc_cbz(rt: int, pc: int, target: int) -> int:
        imm19 = (target - pc) >> 2
        return 0xB4000000 | ((imm19 & 0x7FFFF) << 5) | rt

    def enc_mov_reg64(rd: int, rm: int) -> int:
        return 0xAA0003E0 | (rm << 16) | rd

    def enc_movz_w(rd: int, imm16: int) -> int:
        return 0x52800000 | (imm16 << 5) | rd

    def enc_movn_x(rd: int, imm16: int) -> int:
        return 0x92800000 | (imm16 << 5) | rd

    buf = bytearray(cave_size)

    def put_insns(va: int, insns: list[int]) -> None:
        base_off = va - cave_va
        for idx, w in enumerate(insns):
            struct.pack_into("<I", buf, base_off + idx * 4, w)

    def put_str(va: int, s: bytes) -> None:
        base_off = va - cave_va
        buf[base_off : base_off + len(s) + 1] = s + b"\x00"

    put_str(str_sel_reg, b"sel_registerName")
    put_str(str_uidoc, b"UIDocumentPickerViewController")
    put_str(str_sel_ascopy, b"initForOpeningContentTypes:asCopy:")
    put_str(str_sel_open, b"initForOpeningContentTypes:")

    # Hook 1: -[UIDocumentPickerViewController initForOpeningContentTypes:asCopy:]
    put_insns(
        fn_hook_ascopy,
        [
            enc_movz_w(3, 1),
            enc_adrp(16, fn_hook_ascopy + 4, g_orig_imp),
            enc_ldr_uoff64(16, 16, g_orig_imp & 0xFFF),
            0xD61F0200,  # br x16
        ],
    )

    # Hook 2: -[UIDocumentPickerViewController initForOpeningContentTypes:]
    put_insns(
        fn_hook_open,
        [
            enc_adrp(16, fn_hook_open + 0, g_sel_ascopy),
            enc_ldr_uoff64(1, 16, g_sel_ascopy & 0xFFF),
            enc_movz_w(3, 1),
            enc_adrp(16, fn_hook_open + 12, g_orig_imp),
            enc_ldr_uoff64(16, 16, g_orig_imp & 0xFFF),
            0xD61F0200,  # br x16
        ],
    )

    # Startup initializer wrapper
    def assemble_init(done_va: int) -> tuple[list[int], int]:
        insns: list[int] = []

        def cur_pc() -> int:
            return fn_init + len(insns) * 4

        insns.extend([0xA9BC7BFD, 0x910003FD, 0xA90153F3, 0xA9025BF5, 0xA90363F7])

        # x19 = dlsym(RTLD_DEFAULT (-2), "sel_registerName")
        insns.append(enc_movn_x(0, 1))
        insns.append(enc_adrp(1, cur_pc(), str_sel_reg))
        insns.append(enc_add_imm(1, 1, str_sel_reg & 0xFFF))
        insns.append(enc_b(cur_pc(), stubs["_dlsym"], link=True))
        insns.append(enc_cbz(0, cur_pc(), done_va))
        insns.append(enc_mov_reg64(19, 0))

        # x20 = objc_getClass("UIDocumentPickerViewController")
        insns.append(enc_adrp(0, cur_pc(), str_uidoc))
        insns.append(enc_add_imm(0, 0, str_uidoc & 0xFFF))
        insns.append(enc_b(cur_pc(), stubs["_objc_getClass"], link=True))
        insns.append(enc_cbz(0, cur_pc(), done_va))
        insns.append(enc_mov_reg64(20, 0))

        # x21 = sel_registerName("initForOpeningContentTypes:asCopy:")
        insns.append(enc_adrp(0, cur_pc(), str_sel_ascopy))
        insns.append(enc_add_imm(0, 0, str_sel_ascopy & 0xFFF))
        insns.append(0xD63F0260)  # blr x19
        insns.append(enc_cbz(0, cur_pc(), done_va))
        insns.append(enc_mov_reg64(21, 0))
        insns.append(enc_adrp(16, cur_pc(), g_sel_ascopy))
        insns.append(enc_str_uoff64(21, 16, g_sel_ascopy & 0xFFF))

        # x22 = class_getInstanceMethod(x20, x21)
        insns.append(enc_mov_reg64(0, 20))
        insns.append(enc_mov_reg64(1, 21))
        insns.append(enc_b(cur_pc(), stubs["_class_getInstanceMethod"], link=True))
        insns.append(enc_cbz(0, cur_pc(), done_va))
        insns.append(enc_mov_reg64(22, 0))

        # g_orig_imp = method_getImplementation(x22)
        insns.append(enc_mov_reg64(0, 22))
        insns.append(enc_b(cur_pc(), stubs["_method_getImplementation"], link=True))
        insns.append(enc_cbz(0, cur_pc(), done_va))
        insns.append(enc_adrp(16, cur_pc(), g_orig_imp))
        insns.append(enc_str_uoff64(0, 16, g_orig_imp & 0xFFF))

        # method_setImplementation(x22, fn_hook_ascopy)
        insns.append(enc_mov_reg64(0, 22))
        insns.append(enc_adrp(1, cur_pc(), fn_hook_ascopy))
        insns.append(enc_add_imm(1, 1, fn_hook_ascopy & 0xFFF))
        insns.append(enc_b(cur_pc(), stubs["_method_setImplementation"], link=True))

        # x0 = sel_registerName("initForOpeningContentTypes:")
        insns.append(enc_adrp(0, cur_pc(), str_sel_open))
        insns.append(enc_add_imm(0, 0, str_sel_open & 0xFFF))
        insns.append(0xD63F0260)  # blr x19
        insns.append(enc_cbz(0, cur_pc(), done_va))

        # x0 = class_getInstanceMethod(x20, x0)
        insns.append(enc_mov_reg64(1, 0))
        insns.append(enc_mov_reg64(0, 20))
        insns.append(enc_b(cur_pc(), stubs["_class_getInstanceMethod"], link=True))
        insns.append(enc_cbz(0, cur_pc(), done_va))

        # method_setImplementation(x0, fn_hook_open)
        insns.append(enc_adrp(1, cur_pc(), fn_hook_open))
        insns.append(enc_add_imm(1, 1, fn_hook_open & 0xFFF))
        insns.append(enc_b(cur_pc(), stubs["_method_setImplementation"], link=True))

        actual_done_va = cur_pc()
        insns.extend([0xA94363F7, 0xA9425BF5, 0xA94153F3, 0xA8C47BFD])
        insns.append(enc_b(cur_pc(), orig_init_va, link=False))
        return insns, actual_done_va

    _, done_va = assemble_init(fn_init)
    fn_c, _ = assemble_init(done_va)
    put_insns(fn_init, fn_c)

    if not verify_only:
        raw_bin[cave_foff : cave_foff + cave_size] = buf
        struct.pack_into("<I", raw_bin, last_init_foff, fn_init - text_vm)

    tag = "FOUND" if verify_only else "PATCHED"
    print(
        f"[*] DocumentPicker asCopy hook: {tag} @ cave 0x{cave_va:X}, bss 0x{bss_va:X}, "
        f"init_offset 0x{last_init_foff:X} (orig 0x{orig_init_va:X})"
    )
    return (0, 0) if verify_only else (1, 0)


@dataclass(frozen=True)
class MethodPatch:
    symbol: str
    patch_bytes: bytes
    asm: str
    description: str


# 7 Objective-C methods in Google SSO / Folsom Keychain helpers
METHOD_PATCHES: tuple[MethodPatch, ...] = (
    MethodPatch(
        symbol="+[SSOKeychainHelper usePrivateKeychain]",
        patch_bytes=MOV_W0_1_RET,
        asm="mov w0, #1; ret",
        description="Always report private Keychain mode as enabled",
    ),
    MethodPatch(
        symbol="+[SSOKeychainHelper setUsePrivateKeychain:]",
        patch_bytes=RET_ONLY,
        asm="ret",
        description="Ignore attempts to disable private Keychain mode",
    ),
    MethodPatch(
        symbol="+[SSOKeychainHelper accessGroup]",
        patch_bytes=MOV_X0_0_RET,
        asm="mov x0, #0; ret",
        description="Return nil for Keychain kSecAttrAccessGroup",
    ),
    MethodPatch(
        symbol="+[SSOKeychainHelper sharedAccessGroup]",
        patch_bytes=MOV_X0_0_RET,
        asm="mov x0, #0; ret",
        description="Return nil for shared Keychain Access Group",
    ),
    MethodPatch(
        symbol="-[SSOConfiguration usePrivateKeychain]",
        patch_bytes=MOV_W0_1_RET,
        asm="mov w0, #1; ret",
        description="Force SSOConfiguration to use private Keychain",
    ),
    MethodPatch(
        symbol="-[SSOConfiguration setUsePrivateKeychain:]",
        patch_bytes=RET_ONLY,
        asm="ret",
        description="Ignore attempts to override SSOConfiguration private Keychain flag",
    ),
    MethodPatch(
        symbol="-[SSOFolsomKeychainUtils sharedAccessGroup]",
        patch_bytes=MOV_X0_0_RET,
        asm="mov x0, #0; ret",
        description="Return nil for Folsom shared Keychain Access Group",
    ),
)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def parse_objc_methods(data: bytes) -> dict[str, int]:
    """
    Parse 64-bit ARM64 Mach-O `__objc_classlist` sections and return a mapping:
        '+[ClassName selector:]' / '-[ClassName selector:]' -> file_offset
    """
    if len(data) < 32:
        raise ValueError("Binary is too small to be a valid Mach-O file.")

    (magic,) = struct.unpack_from("<I", data, 0)
    if magic != MH_MAGIC_64:
        raise ValueError(
            f"Unsupported Mach-O magic 0x{magic:08X} (expected thin ARM64 0x{MH_MAGIC_64:08X}). "
            "Make sure the IPA is decrypted."
        )

    (ncmds,) = struct.unpack_from("<I", data, 16)
    offset = 32
    segments: list[tuple[int, int, int, int, str]] = []
    sections: dict[tuple[str, str], tuple[int, int, int]] = {}

    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from("<II", data, offset)
        if cmd == LC_SEGMENT_64:
            segname = data[offset + 8 : offset + 24].split(b"\x00", 1)[0].decode("latin1")
            vmaddr, vmsize, fileoff, filesize = struct.unpack_from("<QQQQ", data, offset + 24)
            segments.append((vmaddr, vmsize, fileoff, filesize, segname))
            (nsects,) = struct.unpack_from("<I", data, offset + 64)
            soff = offset + 72
            for _ in range(nsects):
                sectname = data[soff : soff + 16].split(b"\x00", 1)[0].decode("latin1")
                addr, size, foff = struct.unpack_from("<QQI", data, soff + 32)
                sections[(segname, sectname)] = (addr, size, foff)
                soff += 80
        offset += cmdsize

    def vm2off(vm: int) -> int | None:
        # Strip chained-fixups / PAC high bits
        vm = vm & 0x0000FFFFFFFFFFFF
        if vm < 0x100000000:
            vm += 0x100000000
        for vmaddr, vmsize, fileoff, _, _ in segments:
            if vmaddr <= vm < vmaddr + vmsize:
                return fileoff + (vm - vmaddr)
        return None

    def read_cstr(vm: int) -> str | None:
        fo = vm2off(vm)
        if fo is None or fo >= len(data):
            return None
        end = data.find(b"\x00", fo)
        if end == -1:
            return None
        return data[fo:end].decode("latin1", "ignore")

    methods: dict[str, int] = {}

    for segname in ("__DATA_CONST", "__DATA"):
        key = (segname, "__objc_classlist")
        if key not in sections:
            continue
        _, size, foff = sections[key]
        for i in range(0, size, 8):
            cls_vm = struct.unpack_from("<Q", data, foff + i)[0]
            cls_off = vm2off(cls_vm)
            if cls_off is None:
                continue
            ro_vm = struct.unpack_from("<Q", data, cls_off + 32)[0] & ~7
            ro_off = vm2off(ro_vm)
            if ro_off is None:
                continue
            cname = read_cstr(struct.unpack_from("<Q", data, ro_off + 24)[0])
            if not cname:
                continue

            meta_off = vm2off(struct.unpack_from("<Q", data, cls_off)[0])
            for kind, ptr_off in (("-", cls_off), ("+", meta_off)):
                if ptr_off is None:
                    continue
                r_off = vm2off(struct.unpack_from("<Q", data, ptr_off + 32)[0] & ~7)
                if r_off is None:
                    continue
                mp = struct.unpack_from("<Q", data, r_off + 32)[0]
                if not mp:
                    continue
                mo = vm2off(mp)
                if mo is None:
                    continue
                entsize_and_flags, count = struct.unpack_from("<II", data, mo)
                is_relative = bool(entsize_and_flags & 0x80000000)
                is_direct_sel = bool(entsize_and_flags & 0x40000000)
                entsize = entsize_and_flags & 0xFFFF
                for j in range(count):
                    eo = mo + 8 + j * entsize
                    if is_relative:
                        rel_name, _, rel_imp = struct.unpack_from("<iii", data, eo)
                        target_off = eo + rel_name
                        if is_direct_sel:
                            end = data.find(b"\x00", target_off)
                            mname = data[target_off:end].decode("latin1", "ignore")
                        else:
                            mname = read_cstr(struct.unpack_from("<Q", data, target_off)[0])
                        imp_off = eo + 8 + rel_imp
                    else:
                        sel_ptr, _, imp_ptr = struct.unpack_from("<QQQ", data, eo)
                        mname = read_cstr(sel_ptr)
                        imp_off = vm2off(imp_ptr)
                    if mname and imp_off is not None and 0 < imp_off < len(data):
                        methods[f"{kind}[{cname} {mname}]"] = imp_off

    return methods


def patch_ipa(
    input_ipa: Path,
    output_ipa: Path | None,
    verify_only: bool = False,
    keep_signature: bool = False,
) -> int:
    if not input_ipa.is_file():
        print(f"[ERROR] Input IPA not found: {input_ipa}", file=sys.stderr)
        return 1

    print(f"[*] Reading IPA: {input_ipa}")
    with zipfile.ZipFile(input_ipa, "r") as zin:
        if TARGET_BINARY_IN_IPA not in zin.namelist():
            print(
                f"[ERROR] Could not find '{TARGET_BINARY_IN_IPA}' inside IPA.",
                file=sys.stderr,
            )
            return 1

        raw_bin = bytearray(zin.read(TARGET_BINARY_IN_IPA))
        print(f"[*] Target binary size: {len(raw_bin):,} bytes")
        print(f"[*] Original SHA-256:   {sha256_bytes(raw_bin)}")

        print("[*] Scanning ARM64 Mach-O Objective-C method table...")
        methods = parse_objc_methods(raw_bin)
        print(f"[*] Indexed {len(methods):,} Objective-C methods.")

        missing = [p.symbol for p in METHOD_PATCHES if p.symbol not in methods]
        if missing:
            print("[ERROR] Required Objective-C method(s) not found:", file=sys.stderr)
            for sym in missing:
                print(f"  - {sym}", file=sys.stderr)
            return 1

        applied = 0
        already = 0
        resolved: list[tuple[MethodPatch, int]] = []

        for idx, p in enumerate(METHOD_PATCHES, start=1):
            off = methods[p.symbol]
            resolved.append((p, off))
            end = off + len(p.patch_bytes)
            current = bytes(raw_bin[off:end])

            if current == p.patch_bytes:
                already += 1
                tag = "ALREADY"
            elif verify_only:
                tag = "FOUND  "
            else:
                raw_bin[off:end] = p.patch_bytes
                applied += 1
                tag = "PATCHED"

            print(
                f"  [{idx}/{len(METHOD_PATCHES)}] {tag} @ 0x{off:08X}  "
                f"{current.hex()} -> {p.patch_bytes.hex()}  ({p.asm})  {p.symbol}"
            )

        bid_applied, bid_already = apply_bundle_id_spoof_patches(
            raw_bin, methods, verify_only=verify_only
        )
        applied += bid_applied
        already += bid_already

        dp_applied, dp_already = apply_docpicker_ascopy_patch(
            raw_bin, verify_only=verify_only
        )
        applied += dp_applied
        already += dp_already

        if verify_only:
            print(
                f"[*] Verification passed: {len(METHOD_PATCHES) - (already - bid_already)} Keychain + "
                f"Bundle ID spoof ready to patch."
            )
            return 0

        print(f"[*] Patched SHA-256:    {sha256_bytes(raw_bin)}")
        assert output_ipa is not None
        output_ipa.parent.mkdir(parents=True, exist_ok=True)
        print(f"[*] Writing patched IPA: {output_ipa}")

        info_plist_bytes: bytes | None = None
        if TARGET_INFO_PLIST_IN_IPA in zin.namelist():
            info_plist = plistlib.loads(zin.read(TARGET_INFO_PLIST_IN_IPA))
            for k, v in SIDELOAD_INFO_PLIST_PATCHES.items():
                info_plist[k] = v
            info_plist_bytes = plistlib.dumps(info_plist, fmt=plistlib.FMT_BINARY)

        removed_meta_files = 0
        with zipfile.ZipFile(output_ipa, "w") as zout:
            for info in zin.infolist():
                norm_name = info.filename.replace("\\", "/")
                base_name = norm_name.rsplit("/", 1)[-1]
                if not keep_signature and (
                    "/_CodeSignature/" in norm_name
                    or norm_name.endswith("/_CodeSignature")
                    or "/SC_Info/" in norm_name
                    or norm_name.endswith("/SC_Info")
                    or norm_name.startswith("META-INF/")
                    or norm_name == "META-INF"
                    or base_name == "embedded.mobileprovision"
                    or norm_name == "iTunesMetadata.plist"
                ):
                    removed_meta_files += 1
                    continue

                new_info = zipfile.ZipInfo(info.filename, date_time=info.date_time)
                new_info.compress_type = info.compress_type
                new_info.create_system = info.create_system
                new_info.external_attr = info.external_attr
                new_info.flag_bits = info.flag_bits

                if info.filename == TARGET_BINARY_IN_IPA:
                    zout.writestr(new_info, bytes(raw_bin), compress_type=info.compress_type)
                elif info.filename == TARGET_INFO_PLIST_IN_IPA and info_plist_bytes is not None:
                    zout.writestr(new_info, info_plist_bytes, compress_type=info.compress_type)
                else:
                    zout.writestr(
                        new_info, zin.read(info.filename), compress_type=info.compress_type
                    )

    # Verify archive integrity and patched bytes
    with zipfile.ZipFile(output_ipa, "r") as zchk:
        bad = zchk.testzip()
        if bad is not None:
            print(f"[ERROR] Corrupted zip entry in output IPA: {bad}", file=sys.stderr)
            return 1
        chk_bin = zchk.read(TARGET_BINARY_IN_IPA)
        for p, off in resolved:
            if chk_bin[off : off + len(p.patch_bytes)] != p.patch_bytes:
                print(f"[ERROR] Post-write verification failed for {p.symbol}", file=sys.stderr)
                return 1
        exec_info = zchk.getinfo(TARGET_BINARY_IN_IPA)
        exec_mode = oct(exec_info.external_attr >> 16)

    print(
        f"[+] Done! Applied {applied} patch(es) ({already} already applied), "
        f"stripped {removed_meta_files} signature/DRM/provisioning file(s)."
    )
    print(f"[+] Output verified: {output_ipa} ({os.path.getsize(output_ipa):,} bytes, mode={exec_mode})")
    print("[*] Next step: re-sign with ESign / SideStore / AltStore / Sideloadly and install.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Patch Antigravity iOS IPA to fix sideload Google sign-in error (code=14)."
    )
    parser.add_argument("input_ipa", type=Path, help="Path to decrypted source .ipa file")
    parser.add_argument(
        "output_ipa",
        type=Path,
        nargs="?",
        default=None,
        help="Path to output patched .ipa file (default: <input>_fixed.ipa)",
    )
    parser.add_argument(
        "--verify-only",
        action="store_true",
        help="Locate and inspect the 7 target ObjC methods without writing an output IPA",
    )
    parser.add_argument(
        "--keep-signature",
        action="store_true",
        help="Keep original _CodeSignature files instead of stripping them",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    output_ipa = args.output_ipa
    if output_ipa is None and not args.verify_only:
        output_ipa = args.input_ipa.with_name(f"{args.input_ipa.stem}_fixed.ipa")

    try:
        return patch_ipa(
            input_ipa=args.input_ipa,
            output_ipa=output_ipa,
            verify_only=args.verify_only,
            keep_signature=args.keep_signature,
        )
    except Exception as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
