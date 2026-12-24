#!/usr/bin/env python3
"""
macOS-only builder for Antigravity iOS alternate app icons (AppIconZenith & AppIconGraphite)
with full iOS 18+ Light / Dark / Tinted appearance support.

Pipeline:
1. Extract original Assets.car and fallback AppIcon PNGs from the target IPA.
2. Render high-resolution (1024x1024) Light, Dark, and Tinted variants for
   AppIconZenith and AppIconGraphite.
3. Compile them into a standalone AltIcons.car using native Xcode `actool`.
4. Merge the newly compiled FACETKEYS and RENDITIONS into the original Assets.car
   using Apple's native Bom.framework so all 300+ original assets and the original
   Liquid Glass AppIcon stack remain 100% untouched.
5. Verify the merged Assets.car with `xcrun assetutil --info`.
6. Repackage the sanitized IPA with updated Assets.car, fallback PNGs, and Info.plist.
"""

import argparse
import ctypes
import json
import os
import plistlib
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageOps

PRIVACY_STRIP_EXACT = {
    "iTunesMetadata.plist",
    "Payload/Antigravity.app/embedded.mobileprovision",
}
PRIVACY_STRIP_PREFIXES = (
    "Payload/Antigravity.app/_CodeSignature/",
    "Payload/Antigravity.app/SC_Info/",
    "META-INF/",
)


def extract_primary_icon_from_car_or_ipa(app_dir: Path, work_dir: Path) -> Image.Image:
    """
    Try to extract the highest-resolution primary AppIcon image (ideally 1024x1024)
    from Assets.car using CoreUI via Swift on macOS; fallback to largest AppIcon*.png.
    """
    swift_code = r'''
import Foundation
import AppKit
import CoreGraphics

let args = CommandLine.arguments
guard args.count >= 3 else { exit(2) }
let carPath = args[1]
let outPath = args[2]

guard let handle = dlopen("/System/Library/PrivateFrameworks/CoreUI.framework/CoreUI", RTLD_NOW) else {
    exit(3)
}
_ = handle

let catalogClass: AnyClass? = NSClassFromString("CUICatalog")
guard let cls = catalogClass as? NSObject.Type else { exit(4) }

let url = URL(fileURLWithPath: carPath)
let sel = NSSelectorFromString("initWithURL:error:")
let allocObj = cls.perform(NSSelectorFromString("alloc")).takeUnretainedValue() as! NSObject
var err: NSError? = nil

typealias InitFunc = @convention(c) (AnyObject, Selector, NSURL, AutoreleasingUnsafeMutablePointer<NSError?>?) -> AnyObject?
let imp = allocObj.method(for: sel)
let fn = unsafeBitCast(imp, to: InitFunc.self)
guard let catalog = fn(allocObj, sel, url as NSURL, &err) as? NSObject else {
    exit(5)
}

// Try iconImageWithName:scaleFactor:deviceIdiom:layoutDirection:sizeClassHorizontal:sizeClassVertical:
// or imageWithName:scaleFactor:
let names = ["AppIcon_Assets/antigravity_mark", "AppIcon"]
for name in names {
    let imgSel = NSSelectorFromString("imageWithName:scaleFactor:")
    if catalog.responds(to: imgSel) {
        typealias ImgFunc = @convention(c) (AnyObject, Selector, NSString, CGFloat) -> AnyObject?
        let iImp = catalog.method(for: imgSel)
        let iFn = unsafeBitCast(iImp, to: ImgFunc.self)
        for scale in [CGFloat(3.0), CGFloat(2.0), CGFloat(1.0)] {
            if let cuiImg = iFn(catalog, imgSel, name as NSString, scale) as? NSObject {
                let cgSel = NSSelectorFromString("image")
                if cuiImg.responds(to: cgSel) {
                    typealias CGFunc = @convention(c) (AnyObject, Selector) -> Unmanaged<CGImage>?
                    let cImp = cuiImg.method(for: cgSel)
                    let cFn = unsafeBitCast(cImp, to: CGFunc.self)
                    if let cgImg = cFn(cuiImg, cgSel)?.takeUnretainedValue() {
                        let rep = NSBitmapImageRep(cgImage: cgImg)
                        if let data = rep.representation(using: .png, properties: [:]) {
                            try? data.write(to: URL(fileURLWithPath: outPath))
                            print("EXTRACTED:\(name):\(cgImg.width)x\(cgImg.height)")
                            exit(0)
                        }
                    }
                }
            }
        }
    }
}
exit(6)
'''
    car_path = app_dir / "Assets.car"
    extracted_png = work_dir / "extracted_mark.png"
    swift_file = work_dir / "extract_cui.swift"
    swift_file.write_text(swift_code, encoding="utf-8")

    try:
        res = subprocess.run(
            ["swift", str(swift_file), str(car_path), str(extracted_png)],
            capture_output=True,
            text=True,
            timeout=60,
        )
        if res.returncode == 0 and extracted_png.exists():
            print(f"[CoreUI] {res.stdout.strip()}")
            img = Image.open(extracted_png).convert("RGBA")
            if max(img.size) >= 120:
                return img
    except Exception as exc:
        print(f"[CoreUI] fallback to bundle PNG ({exc})")

    candidates = sorted(
        app_dir.glob("AppIcon*.png"),
        key=lambda p: p.stat().st_size,
        reverse=True,
    )
    if not candidates:
        raise FileNotFoundError("No AppIcon*.png found in Payload/Antigravity.app")
    print(f"[Fallback] using {candidates[0].name}")
    return Image.open(candidates[0]).convert("RGBA")


def extract_mark_mask(base_img: Image.Image, target_size: int = 1024) -> Image.Image:
    """
    Extract a crisp high-resolution alpha mask of the Antigravity A-mark.
    Handles both transparent-background marks (from CoreUI) and white-background AppIcon PNGs.
    """
    w, h = base_img.size
    rgba = base_img.convert("RGBA")
    alpha = rgba.getchannel("A")
    a_min, a_max = alpha.getextrema()

    if a_min < 200:
        # Already has transparency (e.g., extracted antigravity_mark)
        mask = alpha
    else:
        # White/light background AppIcon PNG: compute non-white mask via luminance + saturation
        gray = rgba.convert("L")
        inv = ImageOps.invert(gray)
        # Boost contrast so the white canvas becomes 0 and the colored A-mark becomes 255
        mask = inv.point(lambda p: 0 if p < 18 else min(255, int((p - 18) * 255 / 110)))

    # Crop to bounding box of mark and center cleanly on a 1024x1024 canvas
    bbox = mask.getbbox()
    if bbox:
        cropped = mask.crop(bbox)
        cw, ch = cropped.size
        scale = int(target_size * 0.64) / max(cw, ch)
        nw, nh = max(1, int(cw * scale)), max(1, int(ch * scale))
        resized = cropped.resize((nw, nh), Image.Resampling.LANCZOS)
        # Mild unsharp mask to keep edges crisp when upscaling from 152px
        resized = resized.filter(ImageFilter.UnsharpMask(radius=2.0, percent=140, threshold=2))
        canvas = Image.new("L", (target_size, target_size), 0)
        canvas.paste(resized, ((target_size - nw) // 2, (target_size - nh) // 2))
        return canvas

    return mask.resize((target_size, target_size), Image.Resampling.LANCZOS)


def make_linear_gradient(size: int, top_rgb: tuple[int, int, int], bottom_rgb: tuple[int, int, int]) -> Image.Image:
    img = Image.new("RGBA", (size, size))
    px = img.load()
    for y in range(size):
        t = y / max(1, size - 1)
        r = int(top_rgb[0] + (bottom_rgb[0] - top_rgb[0]) * t)
        g = int(top_rgb[1] + (bottom_rgb[1] - top_rgb[1]) * t)
        b = int(top_rgb[2] + (bottom_rgb[2] - top_rgb[2]) * t)
        for x in range(size):
            px[x, y] = (r, g, b, 255)
    return img


def make_diagonal_gradient(size: int, c1: tuple[int, int, int], c2: tuple[int, int, int], c3: tuple[int, int, int]) -> Image.Image:
    img = Image.new("RGBA", (size, size))
    px = img.load()
    denom = float(2 * (size - 1))
    for y in range(size):
        for x in range(size):
            t = (x + y) / denom
            if t < 0.5:
                u = t * 2.0
                r = int(c1[0] + (c2[0] - c1[0]) * u)
                g = int(c1[1] + (c2[1] - c1[1]) * u)
                b = int(c1[2] + (c2[2] - c1[2]) * u)
            else:
                u = (t - 0.5) * 2.0
                r = int(c2[0] + (c3[0] - c2[0]) * u)
                g = int(c2[1] + (c3[1] - c2[1]) * u)
                b = int(c2[2] + (c3[2] - c2[2]) * u)
            px[x, y] = (r, g, b, 255)
    return img


def compose_icon(bg: Image.Image, fg: Image.Image, mask: Image.Image, add_glow: tuple[int, int, int] | None = None) -> Image.Image:
    out = bg.copy().convert("RGBA")
    if add_glow is not None:
        glow_layer = Image.new("RGBA", out.size, add_glow + (255,))
        glow_mask = mask.filter(ImageFilter.GaussianBlur(radius=28))
        glow_mask = glow_mask.point(lambda p: int(p * 0.45))
        out.paste(glow_layer, (0, 0), glow_mask)
    out.paste(fg, (0, 0), mask)
    return out.convert("RGB")


def render_color_mark(base_img: Image.Image, target_size: int = 1024) -> Image.Image:
    """
    Center the original full-color Antigravity A-mark (preserving its RGBA colors)
    on a transparent target_size x target_size canvas.
    """
    rgba = base_img.convert("RGBA")
    alpha = rgba.getchannel("A")
    a_min, _ = alpha.getextrema()
    if a_min >= 200:
        # Opaque white-background fallback: derive alpha from non-white pixels
        gray = rgba.convert("L")
        inv = ImageOps.invert(gray)
        alpha = inv.point(lambda p: 0 if p < 18 else min(255, int((p - 18) * 255 / 110)))
        rgba.putalpha(alpha)

    bbox = alpha.getbbox()
    if bbox:
        cropped = rgba.crop(bbox)
        cw, ch = cropped.size
        scale = int(target_size * 0.64) / max(cw, ch)
        nw, nh = max(1, int(cw * scale)), max(1, int(ch * scale))
        resized = cropped.resize((nw, nh), Image.Resampling.LANCZOS)
        canvas = Image.new("RGBA", (target_size, target_size), (0, 0, 0, 0))
        canvas.paste(resized, ((target_size - nw) // 2, (target_size - nh) // 2), resized)
        return canvas

    return rgba.resize((target_size, target_size), Image.Resampling.LANCZOS)


def compose_rgba_mark(bg: Image.Image, mark_rgba: Image.Image, add_glow: tuple[int, int, int] | None = None) -> Image.Image:
    out = bg.copy().convert("RGBA")
    if add_glow is not None:
        glow_layer = Image.new("RGBA", out.size, add_glow + (255,))
        glow_mask = mark_rgba.getchannel("A").filter(ImageFilter.GaussianBlur(radius=28))
        glow_mask = glow_mask.point(lambda p: int(p * 0.35))
        out.paste(glow_layer, (0, 0), glow_mask)
    out.paste(mark_rgba, (0, 0), mark_rgba)
    return out.convert("RGB")


def generate_xcassets(base_img: Image.Image, mask: Image.Image, xcassets_dir: Path) -> None:
    size = mask.size[0]
    color_mark = render_color_mark(base_img, target_size=size)
    xcassets_dir.mkdir(parents=True, exist_ok=True)
    (xcassets_dir / "Contents.json").write_text(
        json.dumps({"info": {"author": "xcode", "version": 1}}, indent=2),
        encoding="utf-8",
    )

    specs = {
        "AppIconFull": {
            "any": compose_rgba_mark(
                make_linear_gradient(size, (255, 255, 255), (248, 250, 253)),
                color_mark,
            ),
            "dark": compose_rgba_mark(
                make_linear_gradient(size, (18, 20, 24), (30, 34, 42)),
                color_mark,
                add_glow=(120, 165, 255),
            ),
            "tinted": compose_icon(
                make_linear_gradient(size, (16, 16, 18), (0, 0, 0)),
                make_linear_gradient(size, (255, 255, 255), (210, 216, 228)),
                mask,
            ),
        },
        "AppIconZenith": {
            "any": compose_icon(
                make_linear_gradient(size, (248, 251, 255), (232, 241, 252)),
                make_diagonal_gradient(size, (0, 198, 255), (37, 99, 235), (124, 58, 237)),
                mask,
            ),
            "dark": compose_icon(
                make_linear_gradient(size, (10, 17, 32), (20, 34, 61)),
                make_diagonal_gradient(size, (56, 239, 255), (59, 130, 246), (168, 85, 247)),
                mask,
                add_glow=(56, 189, 248),
            ),
            "tinted": compose_icon(
                make_linear_gradient(size, (16, 16, 18), (0, 0, 0)),
                make_linear_gradient(size, (255, 255, 255), (205, 212, 224)),
                mask,
            ),
        },
        "AppIconGraphite": {
            "any": compose_icon(
                make_linear_gradient(size, (238, 241, 246), (208, 214, 224)),
                make_diagonal_gradient(size, (34, 38, 46), (62, 68, 82), (24, 27, 34)),
                mask,
            ),
            "dark": compose_icon(
                make_linear_gradient(size, (22, 24, 29), (38, 42, 50)),
                make_diagonal_gradient(size, (245, 247, 250), (190, 198, 212), (148, 158, 176)),
                mask,
                add_glow=(180, 190, 210),
            ),
            "tinted": compose_icon(
                make_linear_gradient(size, (18, 18, 20), (0, 0, 0)),
                make_linear_gradient(size, (242, 244, 248), (186, 192, 204)),
                mask,
            ),
        },
    }

    for icon_name, variants in specs.items():
        iconset = xcassets_dir / f"{icon_name}.appiconset"
        iconset.mkdir(parents=True, exist_ok=True)
        variants["any"].save(iconset / f"{icon_name}-Any.png", format="PNG")
        variants["dark"].save(iconset / f"{icon_name}-Dark.png", format="PNG")
        variants["tinted"].save(iconset / f"{icon_name}-Tinted.png", format="PNG")

        contents = {
            "images": [
                {
                    "filename": f"{icon_name}-Any.png",
                    "idiom": "universal",
                    "platform": "ios",
                    "size": "1024x1024",
                },
                {
                    "appearances": [{"appearance": "luminosity", "value": "dark"}],
                    "filename": f"{icon_name}-Dark.png",
                    "idiom": "universal",
                    "platform": "ios",
                    "size": "1024x1024",
                },
                {
                    "appearances": [{"appearance": "luminosity", "value": "tinted"}],
                    "filename": f"{icon_name}-Tinted.png",
                    "idiom": "universal",
                    "platform": "ios",
                    "size": "1024x1024",
                },
            ],
            "info": {"author": "xcode", "version": 1},
        }
        (iconset / "Contents.json").write_text(json.dumps(contents, indent=2), encoding="utf-8")


def compile_alt_car(xcassets_dir: Path, out_dir: Path) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    partial_plist = out_dir / "AltInfo.plist"
    cmd = [
        "xcrun",
        "actool",
        str(xcassets_dir),
        "--compile",
        str(out_dir),
        "--platform",
        "iphoneos",
        "--minimum-deployment-target",
        "18.0",
        "--app-icon",
        "AppIconZenith",
        "--include-all-app-icons",
        "--output-partial-info-plist",
        str(partial_plist),
        "--target-device",
        "iphone",
        "--target-device",
        "ipad",
        "--compress-pngs",
    ]
    print("[actool]", " ".join(cmd))
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        print(res.stdout)
        print(res.stderr, file=sys.stderr)
        raise RuntimeError(f"actool failed with code {res.returncode}")
    return out_dir / "Assets.car", partial_plist


# --- BOMStore reader + Apple Bom.framework writer ---

def parse_bom_tables(car_bytes: bytes) -> dict:
    magic, version, num_blocks, index_off, index_len, vars_off, vars_len = struct.unpack_from(">8sIIIIII", car_bytes, 0)
    if magic != b"BOMStore":
        raise ValueError(f"Not a BOMStore file: {magic!r}")
    num_entries = struct.unpack_from(">I", car_bytes, index_off)[0]
    blocks = {}
    for i in range(num_entries):
        addr, length = struct.unpack_from(">II", car_bytes, index_off + 4 + i * 8)
        blocks[i] = (addr, length)

    num_vars = struct.unpack_from(">I", car_bytes, vars_off)[0]
    pos = vars_off + 4
    named = {}
    for _ in range(num_vars):
        bidx, nlen = struct.unpack_from(">IB", car_bytes, pos)
        name = car_bytes[pos + 5 : pos + 5 + nlen].decode("ascii", "ignore")
        pos += 5 + nlen
        named[name] = bidx

    def read_block(bidx: int) -> bytes:
        a, l = blocks[bidx]
        return car_bytes[a : a + l]

    def read_tree(name: str) -> list[tuple[bytes, bytes]]:
        if name not in named:
            return []
        a, _ = blocks[named[name]]
        tmagic, tver, root, blocksize, entrycount, inline_key = struct.unpack_from(">4sIIIIB", car_bytes, a)
        if tmagic != b"tree":
            raise ValueError(f"Unexpected tree magic for {name}: {tmagic!r}")
        if inline_key:
            return []
        cur = root
        items = []
        while cur:
            na, _ = blocks[cur]
            is_leaf, count, fwd, bwd = struct.unpack_from(">HHII", car_bytes, na)
            if not is_leaf:
                if count == 0:
                    break
                v_idx, _ = struct.unpack_from(">II", car_bytes, na + 12)
                cur = v_idx
            else:
                for i in range(count):
                    v_idx, k_idx = struct.unpack_from(">II", car_bytes, na + 12 + i * 8)
                    items.append((read_block(k_idx), read_block(v_idx)))
                cur = fwd
        return items

    kf_bytes = read_block(named["KEYFORMAT"])
    tag, _, cnt = struct.unpack_from("<4sII", kf_bytes, 0)
    assert tag == b"tmfk", f"Bad KEYFORMAT tag: {tag!r}"
    keyformat = list(struct.unpack_from(f"<{cnt}I", kf_bytes, 12))

    appearances = {}
    for k, v in read_tree("APPEARANCEKEYS"):
        appearances[k.decode("utf-8", "ignore").rstrip("\x00")] = struct.unpack("<H", v)[0]

    return {
        "keyformat": keyformat,
        "appearances": appearances,
        "facetkeys": read_tree("FACETKEYS"),
        "renditions": read_tree("RENDITIONS"),
        "bitmapkeys": read_tree("BITMAPKEYS"),
    }


def decode_facet_value(val: bytes) -> tuple[int, int, list[tuple[int, int]]]:
    x, y, count = struct.unpack_from("<HHH", val, 0)
    attrs = []
    off = 6
    for _ in range(count):
        k, v = struct.unpack_from("<HH", val, off)
        attrs.append((k, v))
        off += 4
    return x, y, attrs


def encode_facet_value(x: int, y: int, attrs: list[tuple[int, int]]) -> bytes:
    out = bytearray(struct.pack("<HHH", x, y, len(attrs)))
    for k, v in attrs:
        out += struct.pack("<HH", k, v)
    return bytes(out)


def merge_car_with_bom_framework(orig_car: Path, alt_car: Path, out_car: Path) -> None:
    """
    Incrementally merge FACETKEYS, RENDITIONS, and BITMAPKEYS from alt_car into a copy
    of orig_car using Apple's native /System/Library/PrivateFrameworks/Bom.framework.
    """
    orig_data = parse_bom_tables(orig_car.read_bytes())
    alt_data = parse_bom_tables(alt_car.read_bytes())

    orig_kf = orig_data["keyformat"]
    alt_kf = alt_data["keyformat"]
    orig_app = orig_data["appearances"]
    alt_app = alt_data["appearances"]
    alt_app_by_id = {v: k for k, v in alt_app.items()}

    print(f"[Merge] orig KEYFORMAT={orig_kf}")
    print(f"[Merge] alt  KEYFORMAT={alt_kf}")
    print(f"[Merge] orig APPEARANCES={orig_app}")
    print(f"[Merge] alt  APPEARANCES={alt_app}")

    # Collect all existing Identifiers (attribute 17) in original FACETKEYS
    used_idents: set[int] = set()
    existing_facet_names = set()
    for fk, fv in orig_data["facetkeys"]:
        existing_facet_names.add(fk.decode("utf-8", "ignore"))
        _, _, attrs = decode_facet_value(fv)
        for ak, av in attrs:
            if ak == 17:
                used_idents.add(av)

    def alloc_ident(start: int = 60000) -> int:
        cand = start
        while cand in used_idents or cand == 0:
            cand = (cand + 1) if cand < 65534 else 1000
        used_idents.add(cand)
        return cand

    print(f"[Merge] existing Identifiers={len(used_idents)}, max={max(used_idents) if used_idents else 0}")

    # Detect endianness of RENDITIONS keys for a given car (little-endian '<' vs big-endian '>')
    def detect_endian(renditions: list[tuple[bytes, bytes]], kf: list[int], known_ids: set[int]) -> str:
        if 17 not in kf:
            return "<"
        idx17 = kf.index(17)
        hits_le = 0
        hits_be = 0
        for rk, _ in renditions:
            if len(rk) != len(kf) * 2:
                continue
            v_le = struct.unpack_from("<H", rk, idx17 * 2)[0]
            v_be = struct.unpack_from(">H", rk, idx17 * 2)[0]
            if v_le in known_ids:
                hits_le += 1
            if v_be in known_ids:
                hits_be += 1
        return "<" if hits_le >= hits_be else ">"

    orig_endian = detect_endian(orig_data["renditions"], orig_kf, used_idents)

    # Map alt Identifier -> new Identifier
    id_map: dict[int, int] = {}
    new_facets: list[tuple[bytes, bytes]] = []
    for fk, fv in alt_data["facetkeys"]:
        name = fk.decode("utf-8", "ignore")
        if name in existing_facet_names:
            print(f"[Merge] skipping colliding facet {name!r}")
            continue
        x, y, attrs = decode_facet_value(fv)
        new_attrs = []
        for ak, av in attrs:
            if ak == 17:
                if av not in id_map:
                    id_map[av] = alloc_ident()
                new_attrs.append((ak, id_map[av]))
            else:
                new_attrs.append((ak, av))
        new_facets.append((fk, encode_facet_value(x, y, new_attrs)))
        print(f"[Merge] facet {name!r}: {attrs} -> {new_attrs}")

    alt_endian = detect_endian(alt_data["renditions"], alt_kf, set(id_map.keys()))
    print(f"[Merge] detected RENDITIONS endianness: orig={orig_endian!r}, alt={alt_endian!r}")

    # Remap rendition keys from alt_kf -> orig_kf
    # Token 17 = Identifier, Token 7 = Appearance
    new_renditions: list[tuple[bytes, bytes]] = []
    for rk, rv in alt_data["renditions"]:
        if len(rk) != len(alt_kf) * 2:
            continue
        vals = list(struct.unpack(f"{alt_endian}{len(alt_kf)}H", rk))
        kv = dict(zip(alt_kf, vals))
        old_id = kv.get(17, 0)
        if old_id not in id_map:
            continue
        kv[17] = id_map[old_id]
        if 7 in kv:
            app_name = alt_app_by_id.get(kv[7])
            if app_name and app_name in orig_app:
                kv[7] = orig_app[app_name]
        remapped_key = struct.pack(f"{orig_endian}{len(orig_kf)}H", *[kv.get(tok, 0) for tok in orig_kf])
        new_renditions.append((remapped_key, rv))

    if not new_renditions:
        sample = [rk.hex() for rk, _ in alt_data["renditions"][:5]]
        raise RuntimeError(f"No renditions matched id_map={id_map}! alt_endian={alt_endian}, sample={sample}")

    print(f"[Merge] inserting {len(new_facets)} facets, {len(new_renditions)} renditions")

    shutil.copy2(orig_car, out_car)

    bom = ctypes.CDLL("/System/Library/PrivateFrameworks/Bom.framework/Bom")
    bom.BOMStorageOpen.argtypes = [ctypes.c_char_p, ctypes.c_bool]
    bom.BOMStorageOpen.restype = ctypes.c_void_p
    bom.BOMStorageCommit.argtypes = [ctypes.c_void_p]
    bom.BOMStorageCommit.restype = ctypes.c_int
    bom.BOMStorageFree.argtypes = [ctypes.c_void_p]
    bom.BOMStorageFree.restype = None

    bom.BOMTreeOpenWithName.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_bool]
    bom.BOMTreeOpenWithName.restype = ctypes.c_void_p
    bom.BOMTreeSetValue.argtypes = [
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_size_t,
        ctypes.c_void_p,
        ctypes.c_size_t,
    ]
    bom.BOMTreeSetValue.restype = ctypes.c_int
    bom.BOMTreeCommit.argtypes = [ctypes.c_void_p]
    bom.BOMTreeCommit.restype = ctypes.c_int
    bom.BOMTreeFree.argtypes = [ctypes.c_void_p]
    bom.BOMTreeFree.restype = None

    storage = bom.BOMStorageOpen(str(out_car).encode("utf-8"), True)
    if not storage:
        raise RuntimeError("BOMStorageOpen failed")

    try:
        for tree_name, entries in [
            (b"FACETKEYS", new_facets),
            (b"RENDITIONS", new_renditions),
        ]:
            if not entries:
                continue
            tree = bom.BOMTreeOpenWithName(storage, tree_name, True)
            if not tree:
                raise RuntimeError(f"BOMTreeOpenWithName failed for {tree_name!r}")
            try:
                for k, v in entries:
                    kbuf = ctypes.create_string_buffer(k, len(k))
                    vbuf = ctypes.create_string_buffer(v, len(v))
                    rc = bom.BOMTreeSetValue(tree, kbuf, len(k), vbuf, len(v))
                    if rc != 0:
                        raise RuntimeError(f"BOMTreeSetValue failed on {tree_name!r}: rc={rc}")
                rc = bom.BOMTreeCommit(tree)
                if rc != 0:
                    raise RuntimeError(f"BOMTreeCommit failed on {tree_name!r}: rc={rc}")
            finally:
                bom.BOMTreeFree(tree)

        rc = bom.BOMStorageCommit(storage)
        if rc != 0:
            raise RuntimeError(f"BOMStorageCommit failed: rc={rc}")
    finally:
        bom.BOMStorageFree(storage)

    # Also patch CARHEADER renditionCount (offset 20, uint32 LE) is optional for CoreUI,
    # verify with assetutil right now.
    res = subprocess.run(
        ["xcrun", "--sdk", "iphoneos", "assetutil", "--info", str(out_car)],
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        print(res.stderr, file=sys.stderr)
        raise RuntimeError(f"assetutil verification failed: rc={res.returncode}")

    info = json.loads(res.stdout)
    for icon_name in ("AppIconFull", "AppIconZenith", "AppIconGraphite"):
        items = [x for x in info if isinstance(x, dict) and x.get("Name") == icon_name]
        apps = sorted({x.get("Appearance") or "UIAppearanceAny" for x in items})
        print(f"[assetutil] {icon_name} ({len(items)} items) appearances = {apps}")
        if not apps:
            raise RuntimeError(f"Merged Assets.car missing {icon_name}!")
    primary_count = sum(1 for x in info if isinstance(x, dict) and str(x.get("Name", "")).startswith("AppIcon"))
    print(f"[assetutil] OK! total items={len(info)}, AppIcon* items={primary_count}")


def encode_b(from_va: int, to_va: int) -> int:
    delta = to_va - from_va
    if delta % 4 != 0 or not (-(1 << 27) <= delta < (1 << 27)):
        raise ValueError(f"Branch out of range: 0x{from_va:x} -> 0x{to_va:x}")
    return 0x14000000 | ((delta >> 2) & 0x03FFFFFF)


def encode_movz(rd: int, imm16: int, shift: int = 0) -> int:
    hw = shift // 16
    return 0xD2800000 | (hw << 21) | ((imm16 & 0xFFFF) << 5) | (rd & 31)


def encode_movk(rd: int, imm16: int, shift: int = 0) -> int:
    hw = shift // 16
    return 0xF2800000 | (hw << 21) | ((imm16 & 0xFFFF) << 5) | (rd & 31)


def patch_primary_icon_switch_binary(binary_path: Path) -> None:
    """
    Patch the fullColor (w22 == 0) branch of setMarkFinish in the Antigravity Mach-O
    so selecting the primary icon calls setAlternateIconName("AppIconFull") instead
    of setAlternateIconName(nil), which silently fails on sideloaded builds.
    """
    data = bytearray(binary_path.read_bytes())

    # Locate __TEXT segment bounds and vmaddr
    ncmds = struct.unpack_from("<I", data, 16)[0]
    off = 32
    text_vmaddr = None
    text_filesize = None
    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from("<II", data, off)
        if cmd == 0x19:  # LC_SEGMENT_64
            segname = data[off + 8 : off + 24].rstrip(b"\x00").decode("ascii", "ignore")
            if segname == "__TEXT":
                text_vmaddr, _, _, text_filesize = struct.unpack_from("<QQQQ", data, off + 24)
                break
        off += cmdsize
    if text_vmaddr is None or text_filesize is None:
        raise RuntimeError("Could not find __TEXT segment in Mach-O")

    # Find CBZ w22, target followed closely by MOVZ x8, #0x655a ("Ze") & MOVK x8, #0x696e, LSL #16 ("ni")
    patch_off = None
    scan_limit = min(len(data), 0x400000)
    for o in range(0, scan_limit - 16, 4):
        insn = struct.unpack_from("<I", data, o)[0]
        if (insn & 0xFF00001F) == 0x34000016:  # CBZ w22, <imm19>
            i2 = struct.unpack_from("<I", data, o + 8)[0]
            i3 = struct.unpack_from("<I", data, o + 12)[0]
            if i2 == 0xD28CAB48 and i3 == 0xF2AD2DC8:
                imm19 = (insn >> 5) & 0x7FFFF
                if imm19 & 0x40000:
                    imm19 -= 0x80000
                target_off = o + imm19 * 4
                # Verify expected tail: MOV x0, x22; MOV x1, x21; MOV x20, x19
                t1, t2, t3 = struct.unpack_from("<III", data, target_off + 4)
                if (t1, t2, t3) == (0xAA1603E0, 0xAA1503E1, 0xAA1303F4):
                    patch_off = target_off
                    break

    if patch_off is None:
        raise RuntimeError("Could not locate fullColor icon switch branch in Mach-O")

    existing = struct.unpack_from("<I", data, patch_off)[0]
    if (existing & 0xFC000000) == 0x14000000:
        print(f"[BinaryPatch] 0x{text_vmaddr + patch_off:x} already patched with B; skipping")
        return
    if existing != 0xAA1603F5:  # MOV x21, x22
        raise RuntimeError(f"Unexpected instruction at 0x{patch_off:x}: 0x{existing:08x}")

    # Find a 32-byte zeroed code cave near the end of __TEXT
    cave_off = None
    for cand in range((text_filesize - 0x100) & ~0xF, text_filesize - 0x2000, -0x40):
        if cand > 0 and all(b == 0 for b in data[cand : cand + 0x40]):
            cave_off = cand
            break
    if cave_off is None:
        raise RuntimeError("No free 64-byte zero cave found at end of __TEXT")

    patch_va = text_vmaddr + patch_off
    resume_va = patch_va + 4
    cave_va = text_vmaddr + cave_off

    # Swift SmallString "AppIconFull" (11 ASCII bytes):
    #   x22 = int.from_bytes(b"AppIconF", "little") = 0x466e6f6349707041
    #   x21 = int.from_bytes(b"ull\x00\x00\x00\x00\xeb", "little") = 0xeb000000006c6c75
    lo = int.from_bytes(b"AppIconF", "little")
    hi = int.from_bytes(b"ull\x00\x00\x00\x00\xeb", "little")

    stub = [
        encode_movz(22, (lo >> 0) & 0xFFFF, 0),
        encode_movk(22, (lo >> 16) & 0xFFFF, 16),
        encode_movk(22, (lo >> 32) & 0xFFFF, 32),
        encode_movk(22, (lo >> 48) & 0xFFFF, 48),
        encode_movz(21, (hi >> 0) & 0xFFFF, 0),
        encode_movk(21, (hi >> 16) & 0xFFFF, 16),
        encode_movk(21, (hi >> 48) & 0xFFFF, 48),
        encode_b(cave_va + 7 * 4, resume_va),
    ]

    for idx, insn in enumerate(stub):
        struct.pack_into("<I", data, cave_off + idx * 4, insn)
    struct.pack_into("<I", data, patch_off, encode_b(patch_va, cave_va))

    binary_path.write_bytes(data)
    print(f"[BinaryPatch] patched fullColor @ 0x{patch_va:x} -> cave 0x{cave_va:x} (\"AppIconFull\") -> 0x{resume_va:x}")


def patch_ipa_with_alt_icons(input_ipa: Path, output_ipa: Path) -> None:
    with tempfile.TemporaryDirectory(prefix="ag_icons_") as tmp:
        work = Path(tmp)
        unzip_dir = work / "ipa"
        with zipfile.ZipFile(input_ipa, "r") as zin:
            zin.extractall(unzip_dir)

        app_dir = unzip_dir / "Payload" / "Antigravity.app"
        orig_car = app_dir / "Assets.car"
        if not orig_car.exists():
            raise FileNotFoundError(f"Missing {orig_car}")

        # 1. Extract high-res mark & generate 3-appearance xcassets
        base_img = extract_primary_icon_from_car_or_ipa(app_dir, work)
        mark_mask = extract_mark_mask(base_img, target_size=1024)
        xcassets_dir = work / "AltIcons.xcassets"
        generate_xcassets(base_img, mark_mask, xcassets_dir)

        # 2. Compile AltIcons.car via native actool
        compiled_dir = work / "compiled"
        alt_car, alt_plist_path = compile_alt_car(xcassets_dir, compiled_dir)

        # 3. Incrementally merge AltIcons.car into original Assets.car
        merged_car = work / "MergedAssets.car"
        merge_car_with_bom_framework(orig_car, alt_car, merged_car)
        shutil.copy2(merged_car, orig_car)

        # 4. Copy compiled fallback PNGs for alternate icons into app bundle
        for prefix in ("AppIconFull", "AppIconZenith", "AppIconGraphite"):
            for png in compiled_dir.glob(f"{prefix}*.png"):
                shutil.copy2(png, app_dir / png.name)

        # 5. Patch binary so switching back to fullColor uses "AppIconFull" instead of nil
        patch_primary_icon_switch_binary(app_dir / "Antigravity")

        # 5. Update Info.plist with CFBundleAlternateIcons while preserving primary AppIcon
        info_plist_path = app_dir / "Info.plist"
        with info_plist_path.open("rb") as f:
            info = plistlib.load(f)
        with alt_plist_path.open("rb") as f:
            alt_info = plistlib.load(f)

        for key in ("CFBundleIcons", "CFBundleIcons~ipad"):
            existing = info.get(key, {})
            if not isinstance(existing, dict):
                existing = {}
            alt_section = alt_info.get(key, {})
            alt_icons = dict(existing.get("CFBundleAlternateIcons", {}))

            # Include both AppIconZenith (primary in alt_info) and AppIconGraphite (alternate in alt_info)
            if "CFBundlePrimaryIcon" in alt_section:
                picon = dict(alt_section["CFBundlePrimaryIcon"])
                picon["CFBundleIconName"] = "AppIconZenith"
                alt_icons["AppIconZenith"] = picon
            if "CFBundleAlternateIcons" in alt_section:
                for k, v in alt_section["CFBundleAlternateIcons"].items():
                    alt_icons[k] = v

            # Ensure CFBundlePrimaryIcon stays pointing at original AppIcon
            if "CFBundlePrimaryIcon" not in existing:
                existing["CFBundlePrimaryIcon"] = {
                    "CFBundleIconName": "AppIcon",
                    "CFBundleIconFiles": ["AppIcon60x60"],
                }
            else:
                existing["CFBundlePrimaryIcon"]["CFBundleIconName"] = "AppIcon"
            existing["CFBundleAlternateIcons"] = alt_icons
            info[key] = existing

        with info_plist_path.open("wb") as f:
            plistlib.dump(info, f, fmt=plistlib.FMT_BINARY)

        # 6. Repackage sanitized IPA preserving executable mode
        output_ipa.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(output_ipa, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zout:
            for root, dirs, files in os.walk(unzip_dir):
                dirs.sort()
                files.sort()
                for fname in files:
                    full_path = Path(root) / fname
                    rel = full_path.relative_to(unzip_dir).as_posix()
                    if rel in PRIVACY_STRIP_EXACT or any(rel.startswith(p) for p in PRIVACY_STRIP_PREFIXES):
                        continue
                    zi = zipfile.ZipInfo(rel)
                    zi.compress_type = zipfile.ZIP_DEFLATED
                    if rel == "Payload/Antigravity.app/Antigravity":
                        zi.external_attr = 0o100755 << 16
                    else:
                        zi.external_attr = 0o100644 << 16
                    zout.writestr(zi, full_path.read_bytes())

    print(f"[Done] wrote {output_ipa} ({output_ipa.stat().st_size:,} bytes)")


def main() -> None:
    parser = argparse.ArgumentParser(description="Build macOS-compiled alternate dark/tinted icons into Antigravity IPA")
    parser.add_argument("--input-ipa", required=True, type=Path)
    parser.add_argument("--output-ipa", required=True, type=Path)
    args = parser.parse_args()
    patch_ipa_with_alt_icons(args.input_ipa, args.output_ipa)


if __name__ == "__main__":
    main()
