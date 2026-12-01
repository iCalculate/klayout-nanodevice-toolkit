# KLayout Nanodevice Toolkit 中文说明

根目录的 [README](../README.md) 现在是项目的英文主入口，这份文档保留中文导航，帮助你快速找到当前仍然维护的使用方式。

## 项目是什么

这是一个面向 KLayout 与 Python 工作流的纳米器件版图工具包，当前主要覆盖：

- 参数化器件生成：MOSFET、FET、Hall bar、TLM、electrode、meander、resolution pattern
- KLayout 图形界面、宏与 PDK：位于 `lymtoolkit/`
- NMOS／CMOS 逻辑版图：两套各九个独立 Function，共 18 个，包括反相器、AND/NAND、OR/NOR、XOR/XNOR 三组互补输出门、SR/D 锁存器及 D/JK/T 触发器。统一上 VCC、下 GND、左输入、右输出，沿用 LabPDK 工艺层和可编辑 PCell；CMOS 实际使用 N/P 器件，详见[使用说明](../lymtoolkit/toolkit/nanodevice-toolkit/manuals/mos_logic.html)。
- Python 组件与工具函数：位于 `components/` 和 `utils/`
- 灰度图与图像驱动结构：位于 `components/greyscale/`

仓库根目录里旧的 `main.py`、`layout_generator.py`、`gui_interface.py` 已移除，避免和 `lymtoolkit` 中维护中的 GUI/工具链重复。

逻辑模块的内部布局联合搜索四种朝向、镜像、列数与子单元间距，并根据实际布线反馈调整位置，详见[布局优化与验证](MOS_LOGIC_LAYOUT.md)。

## 常用入口

### 安装 KLayout 工具包

```bash
.\lymtoolkit\install_lymtoolkit.bat
```

安装后在 KLayout 中打开：

```text
Tools -> NanoDevice -> NanoDevice GUI
Tools -> NanoDevice -> NanoRouting GUI
Tools -> NanoMark -> NanoMark GUI
```

CV-MarkArray 支持读取视口中的三个 ruler cross、box 或 multi-ruler 顶点，指定 O/A/B 和参考间隔数生成基向量阵列。三点都是必须包含的 mark 中心，按可设中心及 X/Y 尺寸的 active area 自动铺满，编号默认从生成阵列左上方的 (1,1) 开始，起始角可选。配置会保存完整 ID—坐标表。完整的编码、识别和坐标恢复协议参见 [CV mark 识别与三点阵列手册](../lymtoolkit/toolkit/nanomark-toolkit/manuals/cv_mark_recognition.md)，GUI 内可点击 **CV Recognition Manual** 打开离线图文版。

NanoMark 中的 **Nano Metal Shape / Line Arrays** 可生成正交/六方圆形阵列、正交正方形阵列、六方正六边形阵列及水平/垂直线阵列，并按特征尺寸阈值自动分配到 M1-M5。标签使用独立保留带和自动缩放，避免覆盖计量结构。

默认使用四象限模式，每个象限可独立选择圆形、正方形、正六边形、水平/垂直线、菱形或十字规则阵列。共享 Mark 和标签均默认位于 3/0，标签层仍可独立修改；默认 M1-M4 尺寸上限为 2、3、5、10 um，各局域阵列按完整周期数水平和垂直居中。

## 环境安装

```bash
conda env create -f environment.yml
conda activate klayout-nanodevice-toolkit
pip install -r requirements.txt
```

当前仓库中的 `environment.yml` 已经使用 `python=3.11`。

## 输出位置

- GDS 文件：`output/`
- 灰度图输出：`output/grayscaleImg/`

## 建议优先阅读

- [English main README](../README.md)
- [环境配置说明](ENV_SETUP.md)
- [快速开始](QUICK_START.md)
- [KLayout 工具包说明](../lymtoolkit/README.md)
