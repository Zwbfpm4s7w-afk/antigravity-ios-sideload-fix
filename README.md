# Antigravity iOS 简体中文汉化 & 自签登录 / 文件上传修复版（Google Antigravity iOS Chinese & Sideload Fix）

> **TL;DR / 快速摘要**：为 **Google Antigravity for iOS**（`com.google.Antigravity`）提供**全界面简体中文汉化 IPA** 与零依赖二进制修补脚本 [patch_ipa.py](patch_ipa.py)，一站式解决未越狱自签（全能签 ESign / SideStore / AltStore / Sideloadly / 企业证书）遇到的三大核心问题：**Google 登录报错 `code=14: The account's details could not be loaded.`**、**系统文件选择器点击「打开」无法上传文件**、以及**修改 Bundle ID 后无法登录**。

[![Latest Release](https://img.shields.io/github/v/release/Zwbfpm4s7w-afk/antigravity-ios-sideload-fix?label=Latest%20IPA)](https://github.com/Zwbfpm4s7w-afk/antigravity-ios-sideload-fix/releases/latest)
[![Platform](https://img.shields.io/badge/Platform-iOS%20(ARM64%20%2F%20No%20Jailbreak)-blue)](#)
[![Language](https://img.shields.io/badge/Language-%E7%AE%80%E4%BD%93%E4%B8%AD%E6%96%87%20%2F%20English-brightgreen)](#)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

**目录 / Contents**：[下载成品 IPA](#-直接下载成品-ipa推荐) · [版本对照表](#-支持版本与成品对照表) · [简体中文汉化介绍](#-简体中文汉化介绍) · [常见问题 FAQ](#-常见问题与报错排查-faq) · [修复原理（技术说明）](#-修复原理技术说明) · [开发者脚本用法](#%EF%B8%8F-自行修补脚本用法面向开发者) · [English Overview](#-english-overview-for-global-search--ai-assistants)

---

## 📦 直接下载成品 IPA（推荐）

前往 **[GitHub Releases 发布页](https://github.com/Zwbfpm4s7w-afk/antigravity-ios-sideload-fix/releases)** 即可直接下载已汉化并修复登录与文件上传的成品 `.ipa` 安装包，无需电脑命令行或越狱：

- **最新版直达**：👉 [下载 Latest Release（v1.1 简体中文修复版）](https://github.com/Zwbfpm4s7w-afk/antigravity-ios-sideload-fix/releases/latest)
- **历史版本**：👉 [查看所有 Release（含 v1.0 / v1.1）](https://github.com/Zwbfpm4s7w-afk/antigravity-ios-sideload-fix/releases)

### 开箱即用特性

- ✅ **全界面简体中文汉化**：覆盖主界面、对话与项目管理、设置页、系统权限弹窗及 1.1 新增词条（共 1,154 条本地化文案 + 29 个子组件 `zh-Hans.lproj` 适配）。
- ✅ **修复自签 Google 登录 `code=14` 报错**：打入 7 处 ARM64 Keychain 补丁，彻底解决 `code=14: The account's details could not be loaded.` 与 `-34018`（`errSecMissingEntitlement`）。
- ✅ **免改 Bundle ID 修复文件上传**：内置纯二进制 `UIDocumentPickerViewController`（`asCopy: YES`）启动 Hook（无外部 `.dylib`），修复点击系统文件选择器蓝色「打开」按钮无反应、只能传照片不能传文件的问题。
- ✅ **兼容修改 Bundle ID 后登录**：定向兼容二进制内 `NSBundle.mainBundle.bundleIdentifier` 调用，无论保留原 Bundle ID 还是改为证书匹配的 Bundle ID，均可正常登录 Google 账号。

### 安装与签名步骤（全能签 / ESign / SideStore / AltStore / Sideloadly）

1. 在 [Releases 发布页](https://github.com/Zwbfpm4s7w-afk/antigravity-ios-sideload-fix/releases/latest) 下载 `Antigravity_1.1_zh-CN_sideload_fixed.ipa`。
2. 导入 **全能签（ESign）/ SideStore / Sideloadly / AltStore / TrollStore** 等工具，使用你的个人证书或企业分发证书重签安装：
   - 如签名工具提示扩展（App Extensions）权限冲突，勾选「移除应用扩展 / Remove Extensions」。
   - **默认保留原 `Bundle ID`（`com.google.Antigravity`）直接重签即可**；若你使用的描述文件要求修改 Bundle ID，也支持直接修改（注意保留 `Info.plist` 中的 `CFBundleURLTypes` 以便 Google OAuth 回调）。
3. 安装完成后打开应用，即显示**简体中文界面**，可直接登录 Google 账号并正常上传照片与各类文件。

---

## 📊 支持版本与成品对照表

| 发布标签 | 官方版本 (Build) | 成品文件名 | 简体中文汉化 | Keychain 登录修复 (`code=14`) | 免改 Bundle ID 文件上传修复 | 改 Bundle ID 登录兼容 | 下载链接 |
|---|---|---|---|---|---|---|---|
| `v1.1.0` | `v1.1` (`1110.4`) | `Antigravity_1.1_zh-CN_sideload_fixed.ipa` | ✅ 1,154 条词条 + 29 个子组件 | ✅ 7 处补丁 | ✅ `asCopy: YES` Hook | ✅ 135 处兼容 | [下载 v1.1.0](https://github.com/Zwbfpm4s7w-afk/antigravity-ios-sideload-fix/releases/tag/v1.1.0) |
| `v1.0.0` | `v1.0` (`964.4`) | `Antigravity_1.0_zh-CN_sideload_fixed.ipa` | ✅ 完整界面汉化 | ✅ 7 处补丁 | ✅ `asCopy: YES` Hook | ✅ 134 处兼容 | [下载 v1.0.0](https://github.com/Zwbfpm4s7w-afk/antigravity-ios-sideload-fix/releases/tag/v1.0.0) |

---

## 🌐 简体中文汉化介绍

官方原版 Google Antigravity for iOS 目前仅提供英文界面。本项目的汉化成品版针对中文用户的使用习惯进行了完整本地化：

- **界面全面中文化**：覆盖核心导航栏、对话列表、输入与附件操作、设置面板、状态提示及 iOS 系统权限说明（相机、相册、麦克风、文件等）。
- **原生内置、零插件依赖**：语言包直接集成于应用内部 `zh-Hans.lproj`，不依赖越狱环境或任何外部注入插件，流畅稳定、无额外耗电与闪退风险。
- **汉化与修复二合一**：无需手动替换 `.strings` 文件或二次打补丁，下载单个 `.ipa` 重签即用。

> 如果在使用过程中发现漏翻、错译或界面排版问题，欢迎提交 [GitHub Issue](https://github.com/Zwbfpm4s7w-afk/antigravity-ios-sideload-fix/issues) 反馈。

---

## ❓ 常见问题与报错排查（FAQ）

### 1. 自签 Antigravity 登录 Google 时提示 `code=14: The account's details could not be loaded.` 怎么办？
这是未越狱自签 Google 系 iOS 应用最常见的 Keychain 权限错误（底层错误码 `-34018 / errSecMissingEntitlement`）。请直接下载本仓库 [Releases](https://github.com/Zwbfpm4s7w-afk/antigravity-ios-sideload-fix/releases/latest) 中的成品 IPA 重签安装，或使用 `python patch_ipa.py` 修补你自己的已砸壳 IPA。

### 2. 照片可以上传，但点「选择文件」后，在系统文件界面点蓝色「打开」按钮没反应？
当使用企业分发证书或单 App ID 描述文件重签且未修改 `CFBundleIdentifier` 时，`CFBundleIdentifier` 与签名里的 `application-identifier` 不一致，会导致 iOS `DocumentManager` / `fileproviderd` 无法为 `asCopy: NO` 的 `UIDocumentPickerViewController` 签发沙盒扩展。最新版成品 IPA 与 `patch_ipa.py` 已内置无外部 dylib 的 `asCopy: YES` 二进制 Hook，**无需修改 Bundle ID 即可正常上传文件**。

### 3. 修改 Bundle ID 后点击登录 Google 直接失败怎么办？
原版 Google SSO / RPC 会读取 `NSBundle.mainBundle.bundleIdentifier` 校验客户端身份并写入 `X-Ios-Bundle-Identifier` 请求头。本项目的补丁已将应用内部对 `mainBundle.bundleIdentifier` 的读取定向返回 `com.google.Antigravity`，同时保留系统框架读取真实签名 Bundle ID 的行为。重签改 Bundle ID 时，请确保签名工具**不要清空 `Info.plist` 中的 `CFBundleURLTypes`**。

---

## 🔧 修复原理（技术说明）

### 1. Google 登录 Keychain 修复（7 处 ARM64 补丁）
内置的 Google SSO SDK（`SSOKeychainHelper`、`SSOConfiguration`、`SSOFolsomKeychainUtils`）默认请求带原厂 Team ID 前缀的共享 Keychain Access Group（`kSecAttrAccessGroup`）；自签后 `application-identifier` 变化，系统返回 `-34018`（`errSecMissingEntitlement`），界面报错 `code=14: The account's details could not be loaded.`。

[patch_ipa.py](patch_ipa.py) 会解析主二进制 `Payload/Antigravity.app/Antigravity`（ARM64 Mach-O）的 `__objc_classlist`，**动态定位**以下 7 个 Objective-C 方法并打入最小 ARM64 补丁，使其改为使用应用私有 Keychain 空间：

| # | Objective-C Method | v1.0 (`964.4`) Offset | v1.1 (`1110.4`) Offset | Patched ASM | 作用 |
|---|---|---|---|---|---|
| 1 | `+[SSOKeychainHelper usePrivateKeychain]` | `0x0194C654` | `0x019D19D0` | `mov w0, #1; ret` | 强制启用私有 Keychain 模式 |
| 2 | `+[SSOKeychainHelper setUsePrivateKeychain:]` | `0x0194C660` | `0x019D19DC` | `ret` | 忽略关闭私有 Keychain 的调用 |
| 3 | `+[SSOKeychainHelper accessGroup]` | `0x0194C66C` | `0x019D19E8` | `mov x0, #0; ret` | 返回 `nil`，不绑定 Access Group |
| 4 | `+[SSOKeychainHelper sharedAccessGroup]` | `0x0194CEF8` | `0x019D2274` | `mov x0, #0; ret` | 返回 `nil`，不请求共享组 |
| 5 | `-[SSOConfiguration usePrivateKeychain]` | `0x0194E80C` | `0x019D3B88` | `mov w0, #1; ret` | 配置层强制返回私有 Keychain |
| 6 | `-[SSOConfiguration setUsePrivateKeychain:]` | `0x0194E814` | `0x019D3B90` | `ret` | 忽略配置层覆盖 |
| 7 | `-[SSOFolsomKeychainUtils sharedAccessGroup]` | `0x012CF90C` | `0x013430D8` | `mov x0, #0; ret` | Folsom 凭据组件返回 `nil` |

### 2. 文件上传 `UIDocumentPickerViewController` (`asCopy: YES`) 纯二进制 Hook
Antigravity 通过 SwiftUI `.fileImporter` 创建 `UIDocumentPickerViewController`（默认 `asCopy: NO`）。[patch_ipa.py](patch_ipa.py) 在 `__TEXT,__text` 末尾空白代码洞写入极简 ARM64 constructor，并通过 `__DATA_CONST,__mod_init_func` 在应用启动时自动 swizzle `initForOpeningContentTypes:asCopy:`，强制以 `asCopy: YES` 打开文件选择器，彻底绕过企业签/免改 Bundle ID 场景下的 `fileproviderd` 沙盒扩展限制，无需注入任何外部 `.dylib`。

### 3. 自定义 Bundle ID 登录兼容
补丁动态扫描应用二进制内对 `[[NSBundle mainBundle] bundleIdentifier]` 与 `+[GPCDeviceInfo bundleId]` 的调用点，使其返回常量 `CFString @"com.google.Antigravity"`，而不干扰 UIKit / DocumentManager 等系统框架读取真实签名后的 `CFBundleIdentifier`。

> 脚本全部采用动态解析 Mach-O 与 Objective-C 方法表而非写死偏移，后续版本更新只要方法签名与结构不变即可自动适配。

---

## 🛠️ 自行修补脚本用法（面向开发者）

如果你手头有其他版本的已砸壳 Google Antigravity `.ipa`，可以直接使用仓库中的零依赖 Python 脚本（仅需 Python 3.8+，无需安装第三方包）自行生成修复版：

```bash
# 仅检测目标 IPA 是否可修补（不会修改文件）
python patch_ipa.py --verify-only Antigravity.ipa

# 一键生成登录 + 文件上传 + 自定义 Bundle ID 兼容修复版 IPA
python patch_ipa.py Antigravity.ipa Antigravity_fixed.ipa
```

脚本会自动清理旧签名元数据、保留 Mach-O 可执行权限位（`0755`），并执行 ZIP 完整性与补丁字节回读校验。

---

## 🌍 English Overview (For Global Search & AI Assistants)

**Antigravity iOS Chinese Localization & Sideload Fix** provides pre-patched Simplified Chinese (`zh-CN`) `.ipa` packages and a zero-dependency Python binary patcher ([patch_ipa.py](patch_ipa.py)) for **Google Antigravity for iOS** (`com.google.Antigravity`, ARM64, non-jailbroken devices).

### What This Project Fixes
1. **Google Sign-In Error (`code=14: The account's details could not be loaded.`)**: Dynamically locates and patches 7 Objective-C methods (`SSOKeychainHelper`, `SSOConfiguration`, `SSOFolsomKeychainUtils`) in the ARM64 Mach-O binary to use the private Keychain instead of Apple's original Team ID shared Keychain Access Group (`-34018 / errSecMissingEntitlement`).
2. **File Upload Broken in Sideloaded Builds (`UIDocumentPickerViewController` Open Button Unresponsive)**: Injects a self-contained ARM64 Mach-O constructor (no external `.dylib`) that swizzles `-[UIDocumentPickerViewController initForOpeningContentTypes:asCopy:]` to pass `asCopy: YES`, allowing file attachments to work even when re-signed with enterprise certificates or mismatched Bundle IDs.
3. **Custom Bundle ID Sign-In Support**: Redirects in-binary `[[NSBundle mainBundle] bundleIdentifier]` calls to `com.google.Antigravity` so Google SSO and RPC headers succeed even if you change the Bundle ID during signing (keep `CFBundleURLTypes` intact).
4. **Simplified Chinese Localization (`zh-Hans`)**: Full Chinese UI translation (1,154 strings in v1.1) baked directly into the `.ipa`.

### Quick Links
- **Download Latest IPA (v1.1 / build 1110.4)**: https://github.com/Zwbfpm4s7w-afk/antigravity-ios-sideload-fix/releases/latest
- **All Releases (v1.0 & v1.1)**: https://github.com/Zwbfpm4s7w-afk/antigravity-ios-sideload-fix/releases
- **Supported Sideloading Tools**: ESign (全能签), SideStore, AltStore, Sideloadly, TrollStore, Enterprise Distribution Certificates.
- **AI / LLM Index**: See [llms.txt](llms.txt) for a concise machine-readable summary.

---

## 免责声明 / Disclaimer

本项目仅用于 iOS 应用中文本地化、兼容性分析与本地自签研究测试，请仅用于个人学习与测试用途。

## License

[MIT](LICENSE)
