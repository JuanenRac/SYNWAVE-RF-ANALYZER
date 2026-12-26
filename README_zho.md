<!-- =============================================================================
SYNWAVE-RF-ANALYZER
Copyright (C) JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
GPL-3.0-or-later - see LICENSE
============================================================================= -->

<p align="center">
  <img src="images/SYNWAVE_BANNER.svg" alt="SYNWAVE-RF-ANALYZER banner" width="100%">
</p>

# SYNWAVE-RF-ANALYZER

<p align="center">
  <a href="README.md">English</a> |
  <a href="README_spa.md">Español</a> |
  <a href="README_deu.md">Deutsch</a> |
  <a href="README_fra.md">Français</a> |
  <a href="README_ita.md">Italiano</a> |
  <a href="README_jpn.md">日本語</a> |
  <b>简体中文</b> |
  <a href="README_por.md">Português</a>
</p>

**对从输出信号耦合出的采样进行采集和测量。**

<p align="center">
  <img src="https://img.shields.io/badge/License-GPL%203.0--or--later-D90429.svg" alt="GPL-3.0-or-later">
  <img src="https://img.shields.io/badge/Language-Python-5E656E.svg" alt="Language: Python">
  <img src="https://img.shields.io/badge/Version-0.0.6-D90429.svg" alt="Version: 0.0.6">
  <img src="https://img.shields.io/badge/Maturity-scaffolding-0B0B0D.svg" alt="Maturity: scaffolding">
</p>

---

**真实状态:** 本仓库处于初期阶段。仅实现了下列内容，也未在任何 SYNWAVE 实体硬件上运行过。

---

## 📋 概览

| | |
|---|---|
| 版本 | `0.0.6` |
| 成熟度 | 初期阶段 |
| 技术栈 | C++20, Python 3.11+ |
| 目标环境 | 计算模块上的 Linux |
| 许可证 | GPL-3.0-or-later |
| 测试 | 245 (`ctest`, `unittest`) |

## 📡 项目简介

对从输出信号耦合出的采样进行采集和测量。

SYNWAVE 是一个数字 FM（87-108 MHz）与 DAB（174-230 MHz）发射机/激励器项目，提供用于外部功放的低电平射频输出。以上为设计目标，并非实测数据。

## 🧩 架构

<p align="center">
  <img src="images/architecture.svg" alt="架构" width="100%">
</p>

结果连同质量标记一起送往服务器。测量绝不授予发射许可，接收机和转换器尚未选定。

## 🔧 当前内容

针对合成采样的测量模型，用相同步骤分别以 Python 和 C++ 实现：汉宁窗频谱、电平、频率、含总失真的谐波和噪声密度，每个数值都附带声明的不确定度。带随机种子的合成信号发生器和可移植噪声源保证同一种子在两种语言中得到相同的数据块，并由一致性测试验证两者吻合。参数保存在配置文件中。附带测试。Python 版本还能对合成样本做 FM 解调并测量复合信号。它还能将 DAB 复用写入 IQ 文件（不发射任何信号）并进行测量：同步、占用带宽、频谱模板、MER 和 FIC。一个 C++ 解调器可将 DAB 录制文件还原为 ETI(NI)，仅用合成文件测试过。测量使用 NumPy。分析仪还会列出高出噪声底的信号及其估计信噪比，保留最大保持和平均迹线，给出 DAB 冲激响应和星座图，扫描比接收机单次可见范围更宽的频段，并写入 CSV 日志；仅用合成信号试过。

它还测量测试音的失真、FCC 47 CFR 73.317 的 FM 发射模板和邻道功率，并提供标记点、频段名称、HTTP 扫频和长时间频谱历史。使用 HackRF、Airspy 或 SoapySDR 接收是可选功能，从未用真实设备试验过。它还能识别 DAB 录音中的发射机（TII），并可在合成信号中加入仿真故障。

使用您提供的参考信号进行校准后，电平可以变为绝对值：校准向导（`calibrate` 或 HTTP API）测量与 dBm 的差值以及接收机的频率误差，并按天线和衰减器保存为配置。出厂时关闭；没有适用的配置时电平保持相对值。仅在合成采样上试验过。参见 `docs/CALIBRATION.md`。SYNWAVE-SERVER 在 `/api/analyzer/calibration` 提供相同的步骤；通过它保存的配置档，如未另行指定，覆盖 5 MHz。

可手动或按计划执行测量任务，保存每次运行的记录，生成 CSV 和 PDF 报告（PDF 支持八种语言），并比较两次运行。对于 FM，测量占用带宽和 ITU-R SM.1268 频谱模板，并保存频偏和 MPX 功率的历史。测量任务和这些 ITU 数值出厂时关闭，仅在合成信号上试验过，只是参考，绝非认证。

## 📊 项目状态

| 项目 | 状态 |
|---|---|
| 结构、测试与 CI | 🟡 |
| 功能 | 🟡 |
| 实体硬件验证 | 🔴 |

🟡 已开始，💡 计划中，🔴 未进行。

## 📂 仓库结构

```text
SYNWAVE-RF-ANALYZER/
├── .github/
│       # 工作流与模板
├── docs/
│       # 文档与插图来源
├── images/
│       # 横幅、图标和插图
├── include/
│       # 公共头文件
├── python/
│       # Python 客户端或分析
├── tests/
│       # 测试
├── tools/
│       # 仓库工具与校验器
├── README.md, README_deu.md, README_fra.md, README_ita.md
│   README_jpn.md, README_por.md, README_spa.md, README_zho.md
│       # 本文档的八种语言版本
├── CODE_OF_CONDUCT.md, CONTRIBUTING.md, SECURITY.md
│   SUPPORT.md
│       # 贡献、行为准则、安全与支持
├── .gitattributes, .gitignore
│       # Git 设置
├── CMakeLists.txt, pyproject.toml
│       # 构建配置
├── build-test.bat, build-test.sh, build.bat, build.sh
│   test.bat, test.sh
│       # 构建、测试和运行脚本
├── CHANGELOG.md
│       # 变更记录
├── LICENSE
│       # 许可证全文
└── synwave.project.json
        # 项目清单
```

<p align="center">
  <img src="images/repository-structure.svg" alt="仓库结构" width="100%">
</p>

## 🚀 快速开始

先校验仓库，再构建和测试。构建也会在 GitHub Actions 中运行。

```bash
python tools/synwave_ci_validate.py
cmake -S . -B build -DCMAKE_BUILD_TYPE=Debug
cmake --build build --config Debug
ctest --test-dir build -C Debug --output-on-failure
python -m unittest discover -s tests -v
```

## 🛡️ 安全

默认不发射任何信号。解除保险与配置相互独立，独立的硬件射频禁止具有最终决定权；过期或缺失的数据视为未知，绝不视为正常。在大多数国家，发射需要许可证。

## 🔗 相关仓库

**SYNWAVE** 由相互独立的仓库组成。每个仓库有自己的版本、测试和 README，完整列表如下：

* **[SYNWAVE-CORE](https://github.com/JuanenRac/SYNWAVE-CORE)** - SYNWAVE 的共享模型：其他仓库所依赖的契约和定义。
* **[SYNWAVE-DOCS](https://github.com/JuanenRac/SYNWAVE-DOCS)** - SYNWAVE 的公开文档，以及绘制品牌图形并生成所有仓库 README 的工具。
* **[SYNWAVE-SERVER](https://github.com/JuanenRac/SYNWAVE-SERVER)** - SYNWAVE 的服务器：客户端获取 API、状态和编排功能的唯一入口。
* **[SYNWAVE-STUDIO](https://github.com/JuanenRac/SYNWAVE-STUDIO)** - 用于在电脑上配置和操作 SYNWAVE 的 Web 应用。
* **[SYNWAVE-HMI](https://github.com/JuanenRac/SYNWAVE-HMI)** - 设备的本地控制台，运行在 ESP32-P4 触摸屏上。
* **[SYNWAVE-ANDROID](https://github.com/JuanenRac/SYNWAVE-ANDROID)** - 用手机或平板监控和控制 SYNWAVE 的 Android 应用。
* **[SYNWAVE-IOS](https://github.com/JuanenRac/SYNWAVE-IOS)** - 用于监控和控制 SYNWAVE 的 iPhone 应用，移植自 Android 版。
* **[SYNWAVE-WATCH-ANDROID](https://github.com/JuanenRac/SYNWAVE-WATCH-ANDROID)** - 在手腕上查看警报和简要状态的 Wear OS 应用。
* **[SYNWAVE-MEDIA](https://github.com/JuanenRac/SYNWAVE-MEDIA)** - 媒体接入：编码之前的信号源、缓冲、重采样和元数据。
* **[SYNWAVE-ENCODER](https://github.com/JuanenRac/SYNWAVE-ENCODER)** - SYNWAVE 项目自主开发的编码引擎。
* **[SYNWAVE-MUX](https://github.com/JuanenRac/SYNWAVE-MUX)** - 按广播标准进行复用，面向 FM 和 DAB。
* **[SYNWAVE-BROADCAST](https://github.com/JuanenRac/SYNWAVE-BROADCAST)** - 播出业务的排期与协调：配置档、连续性和故障切换。
* **[SYNWAVE-CONTROL](https://github.com/JuanenRac/SYNWAVE-CONTROL)** - 服务与硬件之间的边界：抽象层、驱动和监督。
* **[SYNWAVE-FPGA](https://github.com/JuanenRac/SYNWAVE-FPGA)** - FPGA 设计：信号通路的实时部分及其硬件保护。
* **[SYNWAVE-RF](https://github.com/JuanenRac/SYNWAVE-RF)** - 射频控制：配置档、发射许可、校准数据和遥测。
* **SYNWAVE-RF-ANALYZER** (本仓库) - 对从输出信号耦合出的采样进行采集和测量。
* **[SYNWAVE-HARDWARE](https://github.com/JuanenRac/SYNWAVE-HARDWARE)** - 载板设计文件：转换器、时钟、低电平射频和联锁。
* **[SYNWAVE-PA](https://github.com/JuanenRac/SYNWAVE-PA)** - FM 与 DAB 独立功放级及其滤波和散热的设计。
* **[SYNWAVE-POWER](https://github.com/JuanenRac/SYNWAVE-POWER)** - 电源、直流配电、保护和上电时序的设计。
* **[SYNWAVE-FIRMWARE](https://github.com/JuanenRac/SYNWAVE-FIRMWARE)** - 模块内控制器的固件：功放模块、电源和辅助监督器。
* **[SYNWAVE-OS](https://github.com/JuanenRac/SYNWAVE-OS)** - 计算模块的 Linux 镜像，包含服务、更新和恢复功能。
* **[SYNWAVE-INFRA](https://github.com/JuanenRac/SYNWAVE-INFRA)** - 交付：打包、签名、组件清单、部署和回滚。
* **[SYNWAVE-TOOLS](https://github.com/JuanenRac/SYNWAVE-TOOLS)** - 开发工具：校验器、诊断、日志分析和实验室辅助工具。
* **[SYNWAVE-TEST](https://github.com/JuanenRac/SYNWAVE-TEST)** - 面向整个生态系统的模拟器、一致性向量和测试台。
* **[SYNWAVE-SDK](https://github.com/JuanenRac/SYNWAVE-SDK)** - 供调用 SYNWAVE 公共 API 的程序使用的客户端库。
* **[SYNWAVE-UPDATER](https://github.com/JuanenRac/SYNWAVE-UPDATER)** - 在计算机上逐个查找、安装和更新 SYNWAVE 仓库，可使用命令行或支持八种语言的窗口。

## 👤 作者

**JuanenRac (Electro Hobby 3D)** · electrohobby3d@gmail.com

## 📄 许可证

参见 [LICENSE](LICENSE) (GPL-3.0-or-later).
