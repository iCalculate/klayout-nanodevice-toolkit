# MOS 逻辑版图优化

18 个 NMOS／CMOS Function 共用网表、布局搜索和两层布线器。外围接口保持上 VCC、下 GND、左输入、右输出；内部子单元可以旋转或镜像。

## 布局与布线

1. 从晶体管级网表提取子单元连接，识别互相反馈的对子及汇聚输入分支。分组由连接关系决定，不按电路名称指定坐标。
2. 使用实际器件尺寸和引出端建立布局轮廓，比较四种旋转与镜像；NMOS 同时比较平面负载和负载在上的结构。沟道尺寸和负载中心线长度保持参数值。
3. 以面积和含电源网络的半周长估计线长筛选位置、朝向、列数及间距。允许包围盒交错，但实际器件掩膜必须通过间距及意外重叠检查。
4. 在接触层 15/0 与栅层 11/0 上寻路，明确输出 12/0 开口。CMOS 的 P 接触位于 16/0，通过实际开口接入公共网络。外侧 pad 的内边缘可直接接入，减少为连接中心点而产生的绕线。
5. 从实际布线的绕行和换层提取网络权重，反馈到布局局部搜索；再对优胜布局尝试更多布线顺序。逐步压缩行列及个别器件的多余间隔，迭代至无改进，每次平移后重新布线及验证；压缩候选要求核心和总面积均不增加。
6. 将器件局部引出和全局走线合并为真实坐标上的导线图，拉直折线、对齐分支交点，并联合调整过孔与两侧支路。网格接入点不作为必须保留的端子；实际器件电极、栅体和外围 pad 保持固定。每次调整检查线间距、材料避让、跨层交叉以及过孔两侧连接，最终再做整体导体提取验证。
7. 最后比较规则行列、统一朝向和稀疏列居中的布局。以真实晶体管位置检查行列对齐与间距分布，避免逐器件压缩造成参差不齐。单独一列的反相器等子单元按整体器件占用范围居中，合理利用原来的角落空白；允许在有界面积增长下优先改善布局规整性。改变朝向时重新确定行距，不能沿用另一朝向的间隔。

评分考虑外框及核心面积、导体面积折算线长、不同网络跨层交叉、交叉面积、实际开口数量，以及真实导线图的转角和短折线数量。折算线长去除了外围 pad 和原生电极／栅体，保留局部引出与接触桥，避免只统计全局布线而漏掉局部绕线。评分是面积和互连的折中，不保证每项指标都同时下降。

规整化阶段另外考虑行列对齐误差、列间距差异与稀疏列上下留白平衡。pad 内的接入位置可以滑动，因此反相器输入的过孔能与真实栅极高度对齐，不必保留接入网格产生的 1 µm 台阶。半网格等真实坐标的放置会明确生成接入段，并通过后续几何校验和拉直处理。

`Core Columns = 0` 搜索布局宽高比；正值限制列数。`Internal Device Rotation = Auto` 搜索四方向和镜像；固定值仅使用指定旋转。`Minimum Stage Gap = 0` 采用实际掩膜允许的紧凑间隔，正值增加布线余量。

默认参数的搜索结果可保存到 `components/logic_layout_presets.json`，包括朝向、镜像、行列和搜索配置；每次仍按当前参数重建几何并检查。其它参数触发通用搜索。预设是算法输出，不是另一套手工电路实现。

## 验证与复现

```powershell
.venv/Scripts/python.exe -m pytest tests/test_mos_logic.py tests/test_mos_logic_ui.py -q
.venv/Scripts/python.exe tests/mos_logic_parameter_smoke.py
.venv/Scripts/python.exe tests/mos_logic_klayout_smoke.py nmos
.venv/Scripts/python.exe tests/mos_logic_klayout_smoke.py cmos
.venv/Scripts/python.exe tests/mos_logic_export_overview.py
```

检查包含最终多边形导体提取、开口合并、所有端点的开短路、晶体管栅极及源漏网络、开口覆盖、线间距、意外栅极、负载旁路，以及 PCell 编辑和 OAS 重开。真值与存储状态测试采用理想开关模型，不替代材料参数对应的模拟时序分析；几何检查覆盖生成器声明的规则，不是完整工艺签核。

生成物位于 `output/mos_logic/`，包括各单元 GDS、可编辑 OAS、预览、合并目录和 ZIP。`layout_comparison.json` 记录逐单元前后指标，`completion_audit.json` 核对当前源代码、导出文件及已安装运行时。

## 参考方案

- [OpenROAD Detailed Placement](https://openroad.readthedocs.io/en/latest/main/openroad/dpl/README.html)：朝向、镜像和线长优化。
- [ALIGN constraints](https://align-analoglayout.github.io/ALIGN-public/notes/const.html)：连接相关的分组、顺序、对齐及紧凑约束。
- [SkyWater NAND2 单元资料](https://skywater-pdk.readthedocs.io/en/main/contents/libraries/sky130_fd_sc_hd/cells/nand2/README.html)：传统标准单元的布局参考。

这里只参考布局方法，器件掩膜和间距使用本项目的 LabPDK 参数。
