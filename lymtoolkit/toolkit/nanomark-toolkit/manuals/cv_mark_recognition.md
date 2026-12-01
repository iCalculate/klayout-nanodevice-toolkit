# NanoMark CV Mark 识别与三点阵列手册

适用入口：**Tools → NanoMark → NanoMark GUI → CV-MarkArray**。本手册描述本仓库生成器的几何及 ID 协议；供图像识别、显微镜定位、坐标转换和其他程序开发使用。单位均为 **µm**，除非明确标为像素。

## 1. 一个 mark 内有什么

![CV mark 结构与坐标](cv_mark_structure.svg)

以中心对准图形的中心 P=(x,y) 为基准，GDS 的 +X 向右、+Y 向上。设 Q=`quad_gap`、S=`cv_size`：

| 位置 | 内容 | 几何/含义 |
| --- | --- | --- |
| 中心 | cross / bonecross / chessboard | 几何中心 P；不是 ArUco 方码中心 |
| 右上 | **列 ArUco** | ID=i；边界 [x+Q,x+Q+S] × [y+Q,y+Q+S] |
| 左下 | **行 ArUco** | ID=j；边界 [x−Q−S,x−Q] × [y−Q−S,y−Q] |
| 左上 | 列文字 | i+`index_base`；右下角锚定 (x−Q,y+Q) |
| 右下 | 行文字 | j+`index_base`；左上角锚定 (x+Q,y−Q) |

i、j 从 **0** 开始。默认 `index_base=1`，因此文字“1”对应 ArUco ID=0。`index_base` 只改变文字，不改变编码。默认 S=24、Q=15，所以两个方码中心分别为 P+(27,27) 和 P−(27,27)。Q 是中心到方码最近角点在 X/Y 上的偏移，不是主十字外缘到方码的净距。

每列重复使用同一个列 ID，每行重复使用同一个行 ID。单个 ID 不唯一；完整索引是 **(column_id,row_id)**。即使 i=j，两块方码也都必须保留，不能用 `dict[id]` 覆盖检测结果。文字以多边形生成，不能依赖 GDS TEXT 对象读取编号。

## 2. 编码、尺寸和图像极性

| GUI Family | cv_family | OpenCV 字典 | payload 模块数 | 容量 |
| --- | --- | --- | --- | --- |
| DICT_4X4 | aruco4x4 | DICT_4X4_50 / 100 / 250 / 1000 | 4×4 | 对应后缀 |
| DICT_5X5 | aruco5x5 | DICT_5X5_50 / 100 / 250 / 1000 | 5×5 | 对应后缀 |
| DICT_6X6 | aruco6x6 | DICT_6X6_50 / 100 / 250 / 1000 | 6×6 | 对应后缀 |
| DICT_ARUCO_ORIGINAL | aruco_original | DICT_ARUCO_ORIGINAL | 5×5 | 1024 |

`cv_depth=auto` 在选定 family 内，以 max(列数,行数) 选择最小可容纳字典（50→100→250→1000）；Original 忽略 depth。判断容量用行列数最大值，不是总 mark 数。例如 16×16 阵列使用 4X4_50 即可。识别端应保留生成时的 family/depth/config，不能仅根据图像尺寸猜字典。

设 payload 边长为 N，黑边宽度为 b=`cv_module_border`，则总模块数为 N+2b，单模块边长为 S/(N+2b)。默认 4×4、b=1、S=24，单模块为 4 µm。S **包含黑边**。识别时设 `DetectorParameters.markerBorderBits=b`。

`CVMarkUtils.marker_matrix()` 返回的 True 模块生成实心 GDS 图形，在标准识别图中应为黑色；False 模块留空，在图中应为白色。数组第 0 行是版图顶部，第 0 列在左侧；不是沿 GDS +Y 从下往上读。镜下或 KLayout 截图若表现为“亮图形、暗背景”，先反相。颜色填充、网纹、其他图层叠加和低分辨率截图不适合作为二值编码真值。

生成器不会创建额外的白色静区多边形。应通过尺寸和间距让方码周围保持足够的干净背景；避免主十字、文字及相邻阵列侵入背景，保证图像中的模块可分辨。方码合并为多边形后，不能以 GDS 多边形数量推断 bit 数。

`aruco_id_mode=strict` 超出字典容量时报错。`modulo` 输出 i % capacity、j % capacity；此时 ID 对可能重复，单靠方码不能唯一还原绝对行列，需要额外位置约束。自动深度超过该 family 最大容量仍会报错；modulo 需要显式选择能使用的 depth。

## 3. 从行列 ID 还原版图坐标

### 原有 Pitch / centred 模式

```text
nx = max(floor(active_width / max(mark_pitch_x, dbu)), 1)
ny = max(floor(active_height / max(mark_pitch_y, dbu)), 1)
O = (−(nx−1)·mark_pitch_x/2, −(ny−1)·mark_pitch_y/2)
C = (mark_pitch_x, 0)
R = (0, mark_pitch_y)
P(i,j) = O + i·C + j·R
```

当前生成布局 dbu=0.001 µm。数量计算采用 Python 浮点 `//`；边界敏感的小数参数应以生成配置和实际版图为准。这里没有额外“+1”：active_width=1500、pitch_x=500 时有 **3 列**，中心 X 为 −500、0、500。

### Three-point basis 模式

```text
O = 选定原点
C = (A−O) / OA_intervals
R = (B−O) / OB_intervals
P(i,j) = O + i·C + j·R
格点可以向 O 的两侧延伸，原始格点索引可为负数
```

GUI 的默认 **Basis Coverage = Fill Active Area**。O、A、B 都是必须生成的 mark 中心，三点决定格点的位置、间距和方向。再通过 **Active Center X / Y、Active Width (X)、Active Height (Y)** 定义与 GDS X/Y 轴平行的矩形，生成该矩形内的全部格点。格点向三个参考点两侧延伸；不把 O 当作阵列编号起点，也不根据区域边缘重新居中或移动参考点。

区域包含边界上的 mark 中心，完整的 mark 图形可能伸出边界；这里的边界约束以中心为准。若区域排除了 O/A/B 中任意一点，预览、导出和插入都会提示调整区域。OA/OB Reference Intervals 指定 A/B 与 O 之间的整数步数，默认均为 1。Columns / Rows 在此模式下显示自动生成的数量；斜交裁剪后，各行长度可以不同。

**Numbering Corner** 默认 **Top Left**。实际生成的格点按列基向量对应的格点行分组，各行按其最高点从上往下排序，行内按 X 从左往右编号；竖直列的同 X 点按 Y 从上往下排序。每行的列编号从 0 重新开始。因此第一行最左侧 mark 的两个 ArUco ID 均为 0，默认文字均为 1；不会沿用参考 O 的旧坐标索引。选择 Top Right / Bottom Left / Bottom Right 可从对应角开始；每行从选定的一侧重新编号。

对旋转或斜交格点，编号中的“行”保持沿列基向量分组的含义；它不是把每个不同的 Y 值单独作为一行。因为裁剪可能改变不同行的起始格点，不能再把显示编号直接代入同一个 O+iC+jR 公式。**Export Config 会保存 `cv_grid.marks`，逐项记录编码 ID 与设计中心坐标，识别程序应优先使用这个坐标表。**

支持平移、旋转、斜交和反向基向量；三点重合、零向量和共线会报错。**Fixed Counts (Legacy)** 保留原有按 Columns / Rows 从 O 出发生成的方式，不按 active area 填充，也不使用新的起始角编号。旧配置导入时自动使用此兼容方式；重新 Apply O/A/B 会切换到 Fill Active Area。底层 Python API 的 `basis_extent` 缺省为 counts，以兼容旧调用；新流程请显式指定 active。

**基向量只决定中心位置；主图形、方码和文字保持版图 X/Y 朝向、尺寸及四象限布局。** 因此不能把“沿着列向量方向”直接当成“列方码所在方向”。Include Boundary Guides 控制 sample/active 外框；填充模式的两个外框都以指定的 Active Center 为中心，active 外框与用于填充的区域一致；固定数量模式的外框以阵列中点为中心。外框不随基向量旋转。插入已有 GDS 时可关闭。

**Include Info Text** 独立控制外框附近的样品/字典说明文字。只向已有 GDS 添加 mark 时，可以同时关闭 Boundary Guides 和 Info Text；mark 旁的行列编号仍保留。

## 4. 在 GDS 视口中选择 O、A、B

NanoMark 是非模态窗口，保持窗口打开即可在 KLayout 视口操作。切换到 **CV-MarkArray** 后使用左侧 **GDS References / Three-Point Basis**：

1. 在视口用 Ruler 工具建立并选中参考标记：三个单点 cross；一个 box ruler；或者有至少三个不同顶点的 multi-ruler。也可选中 GDS 的 box 图形。
2. 点 **Load Selected**。如果不方便选中 ruler，可明确使用 **Load All Rulers**；它只读取当前视图里的 ruler。
3. 在三个下拉框中分别选择 **O 原点、A 列参考、B 行参考**。列表显示标尺编号、顶点编号和坐标；不要依赖点击或选中顺序。单个 box 默认按左下、右下、左上、右上列出，前三个正好可作为 O、A、B。multi-ruler 的中间顶点也会列出，重复坐标合并。
4. 相邻 mark 之间的参考点，将 **OA Reference Intervals / OB Reference Intervals** 设为 1。如果参考点跨越多个间距，填写对应整数。例如 1000 µm 的 box 覆盖三个中心，间隔数设为 2，步长即为 500 µm。修改间隔数后重新 Apply。
5. 点 **Apply O / A / B**。Array Mode 自动切换为 Three-point basis，Basis Coverage 切换为 Fill Active Area。设置 **Active Center X / Y、Active Width (X)、Active Height (Y)**，让区域包含三个参考点。根据需要设置 **Numbering Corner**（默认 Top Left）及 Display Index Base（默认 1），查看预览，再点 **Insert** 插入当前 cell。界面显示实际 mark 总数、行数及最大列数。
6. 点 **Export Config** 保存配置；之后可 Import Config 复现阵列，不需要重新放置 ruler。导出保存原点、步长向量、参考间隔数、active area、编号方向和完整 `cv_grid` 坐标表，不依赖 ruler 的后续状态。

标尺坐标按视口层级上下文转换为 active cell 的坐标；读取后若切换了视图、cell 或上下文，Apply 会要求重新读取。已应用的数值是快照，之后移动 ruler 不会自动改变阵列。已有 GDS box 按其真实角点和实例变换读取。请在最终要插入的 cell 中完成读取、应用和 Insert；切换插入目标后应重新读取参考点。

## 5. 图像检测、双码配对和中心定位

OpenCV 返回四角点及 ID；应保留每个方码的独立检测记录。方码本身无法区分“行码/列码”，角色来自它与中心图形及另一方码的空间关系。中心 cross 可用于进一步精定位。

对每个检测到的方码，以 OpenCV 按编码方向返回的 TL、TR、BR、BL 角点，拟合从标准方码坐标 `(0,0),(S,0),(S,S),(0,S)` 到图像像素坐标的单应矩阵 H。这里标准方码坐标的 Y 向下：

```text
若它是列码：预测主 mark 中心 = H(−Q, S+Q)
若它是行码：预测主 mark 中心 = H(S+Q, −Q)
```

当一块方码的“列码中心预测”与另一块方码的“行码中心预测”重合，可组合为一个 mark，得到 (i,j)。该方法可处理图像中的旋转和局部平面透视，不需要按图像右上/左下硬分象限。填充模式通过 `cv_grid.marks` 的 (column_id,row_id) 查找 `center_um`；旧模式仍可用 P(i,j) 计算。结果是生成 cell 中的设计坐标；如果 GDS 后续被整体变换，需要再应用对应变换。图像像素坐标和 GDS 坐标不能直接混用。

**独立示例：仓库 `examples/detect_cv_marks.py`**，只依赖 NumPy 和提供 aruco 的 OpenCV，不需要安装 KLayout。支持读取新旧 GUI 导出的配置、解析 auto 字典、双码配对、原有间距模式和三点基向量坐标恢复。

```bash
python -m pip install numpy opencv-python
python examples/detect_cv_marks.py image.png --config cv_array.json
python examples/detect_cv_marks.py bright_modules.png --config cv_array.json --invert
```

输出为 JSON，`marks` 是数组，保留重复 ID 的各个实例：

```json
{
  "dictionary": "DICT_4X4_50",
  "detected_squares": 8,
  "marks": [
    {
      "column_id": 0,
      "row_id": 0,
      "center_px": [390.0, 1740.0],
      "pair_error_px": 0.0,
      "display_column": 1,
      "display_row": 1,
      "layout_center_um": [0.0, 0.0]
    }
  ]
}
```

示例仅接受唯一空间配对；遮挡只剩单码、配对有歧义时不输出该 mark。它使用两个方码推算中心，不对十字做亚像素拟合，也不代替镜头畸变校准。大畸变、反光、镜像或非平面图像需要先校正；镜像与旋转不同。modulo 导致绝对索引不唯一时，示例会拒绝恢复布局坐标。

## 6. 配置字段与程序入口

Export Config 的根对象为 `format="nanomark-toolkit-config"`、`tool_key="cv_mark_array"`、`values={...}`。建议把完整 JSON 与 GDS 一起归档。以下是三点模式主要字段：

| values 字段 | 含义 |
| --- | --- |
| array_mode | pitch / basis；旧配置缺省为 pitch |
| basis_extent | active / counts；新 GUI 默认 active，旧配置及旧 API 调用按 counts 兼容 |
| active_center_x / active_center_y | 用于填充的矩形中心 |
| active_width / active_height | 用于填充的矩形 X/Y 尺寸 |
| numbering_corner | top_left（默认）/ top_right / bottom_left / bottom_right |
| reference_col_intervals / reference_row_intervals | O 到 A / B 的整数步数，默认 1 |
| origin_x / origin_y | O 的 cell 坐标 |
| col_vec_x / col_vec_y | 每列步进 C |
| row_vec_x / row_vec_y | 每行步进 R |
| col_count / row_count | counts 模式指定数量；active 模式为界面计算出的最大列数、行数 |
| cv_family / cv_depth | 具体字典或自动选择规则 |
| cv_size / cv_module_border | 含黑边的方码边长、黑边模块数 |
| quad_gap | 中心到最近方码角点的 X/Y 偏移 |
| aruco_id_mode / index_base | ID 越界策略、文字编号起始值 |
| layer_mark | 中心图形、两个方码、文字的共用图层，默认 [3,0] |
| include_guides | 是否生成默认 1/0 和 2/0 外框 |
| include_info | 是否生成外部样品/字典说明文字 |

Python 直接生成：

```python
from components.markarray import build_cv_mark_array_layout

layout, cell = build_cv_mark_array_layout(
    array_mode="basis",
    basis_extent="active",
    origin=(100, 200),
    col_vector=(500, 50),
    row_vector=(-40, 600),
    active_center=(600, 500),
    active_width=2400, active_height=1800,
    numbering_corner="top_left",
    cv_family="aruco4x4", cv_depth="50",
    include_guides=False, include_info=False,
)
layout.write("cv_basis.gds")
```

填充模式的 GUI JSON 顶层还包含：

```json
{
  "cv_grid": {
    "version": 1,
    "dictionary": "DICT_4X4_50",
    "columns": 3,
    "rows": 2,
    "numbering_corner": "top_left",
    "marks": [
      {"column_id": 0, "row_id": 0, "center_um": [-400.0, 700.0]}
    ]
  }
}
```

这里展示的是字段结构；实际导出会列出所有 mark。保留完整配置及此表；modulo 产生重复 ID 对时仍需额外位置约束。

相关实现：`components/markarray.py` 的 `build_cv_mark_array`；`utils/cv_mark_utils.py` 的 `marker_matrix` / `encoding_spec`；`utils/mark_array_basis.py` 的 `basis_from_points`。底层生成 API 使用 origin / col_vector / row_vector 二元组；GUI JSON 拆分为 X/Y 字段。

## 7. 最小验证清单

- 默认字典 ID=0 的模块矩阵应与 `cv2.aruco.generateImageMarker` 一致，True 模块映射黑色。
- 一个 2×2 阵列应得到四组 (0,0)、(1,0)、(0,1)、(1,1)，而不是按单一 ID 去重。
- 默认文字 1、1 对应编码 0、0；定位使用中心 P，而非任一方码中心。
- 对同一幅图旋转 90°，ID 对应关系保持一致，像素中心随图像旋转。
- 三点 O=(100,200)、A=(600,250)、B=(60,800)，intervals 均为 1 时，P(2,1)=(1060,900)。
- Fill Active Area 应向 O 两侧扩展，生成区域内所有格点并包含 O/A/B；Top Left 下第一项的编码为 (0,0)，文字默认 (1,1)。区域移动后重新从实际生成的左上方开始编号，查表恢复位置。
- 分别检查亮/暗极性、黑边模块数、完整字典、静区和图像分辨率。

## 8. 外部 API 参考

- [OpenCV ArUco 检测与字典定义](https://docs.opencv.org/4.x/d5/dae/tutorial_aruco_detection.html)
- [KLayout Annotation：points、OutlineBox 与单/多段标尺](https://www.klayout.de/doc/code/class_Annotation.html)
- [KLayout CellView：context_dtrans 层级变换](https://www.klayout.de/doc/code/class_CellView.html)

本手册中的四象限、重复 ID 和坐标规则以本仓库的 CV-MarkArray 实现为准。
