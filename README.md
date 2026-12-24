# dada-aosp builder

基于高通官方 CLO（`LA.QSSI.17.0` + 手机端 `LA.VENDOR.15.4.0`）构建小米 15（`dada`）Android 17 系统的编排、升级与验证仓库。

## 快速开始

1. 复制本地配置模板（按需修改缓存与密钥路径，**严禁将 `config/local.env` 或签名私钥提交到 Git**）：
   ```bash
   cp config/local.env.example config/local.env
   ```
2. 运行统一验证门禁（语法检查、单元测试、静态仓库规范与 XML 校验）：
   ```bash
   ./scripts/verify.sh
   ```
3. 同步 CLO 源码与并列内核工作区：
   ```bash
   ./scripts/sync.sh
   ```
4. 提取原厂闭源、编译独立内核并构建 `user/release-keys` 签名 OTA 刷机包（支持直接从国行/欧版 HyperOS 原厂包流式解包并生成完整 Soong `Android.bp` / `dada-vendor.mk`，也可在 `config/local.env` 配置本地提取树加速打包）：
   ```bash
   ./scripts/build.sh --extract --kernel --jobs 8
   ```

## 跟进高通 CLO 新标签

修改 `config/clo.env` 中的 `CLO_QSSI_TAG` / `CLO_VENDOR_TAG` 后运行：

```bash
python3 scripts/bump_clo_manifest.py \
  --qssi-tag "$CLO_QSSI_TAG" \
  --vendor-tag "$CLO_VENDOR_TAG" \
  --out-dir /path/to/manifest
```

推送 `manifest` 后执行 `./scripts/sync.sh`（自动回退旧补丁、拉取新标签并重打补丁校验）。

## 上游来源与致谢

本项目的设备适配、硬件抽象层与系统基线来自以下开源项目：

- [xiaomi-dada](https://github.com/xiaomi-dada) 社区维护的小米 15 与 SM8750 LineageOS 仓库（[`device_xiaomi_dada`](https://github.com/xiaomi-dada/device_xiaomi_dada)、[`device_xiaomi_sm8750-common`](https://github.com/xiaomi-dada/device_xiaomi_sm8750-common)、[`android_hardware_xiaomi`](https://github.com/xiaomi-dada/android_hardware_xiaomi) 以及 [`android_kernel_xiaomi_sm8750`](https://github.com/xiaomi-dada/android_kernel_xiaomi_sm8750) 系列内核仓库），为本项目的设备树、硬件接口与内核移植提供了直接基础。
- [LineageOS 项目](https://github.com/LineageOS)（包含 [`LineageOS/android_hardware_xiaomi`](https://github.com/LineageOS/android_hardware_xiaomi)），提供了小米平台通用硬件抽象层与兼容组件。
- [高通 CodeLinaro（CLO）](https://git.codelinaro.org/clo/la) 与 [Android 开源项目（AOSP）](https://source.android.com)，提供了 Android 17 QSSI、SM8750 Vendor 与内核上游基线。

## 许可证

本仓库采用 Apache License 2.0 许可，完整许可证文本见 [LICENSE](LICENSE)。`patches/` 目录下的补丁沿用对应上游仓库的许可证（Apache-2.0、BSD-3-Clause 或 BSD-3-Clause-Clear），上游归属与修改说明见 [NOTICE](NOTICE)。
