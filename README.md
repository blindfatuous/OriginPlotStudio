# Origin 绘图工作台

在 Windows x64 电脑上运行安装包，完成后可从开始菜单直接打开独立工作台窗口。便携版也可以双击打开。界面使用 Microsoft Edge WebView2 Runtime，绘图和工程编辑需要本机的 Origin。应用界面和实验数据处理都在本机运行。

## 使用

1. 将数据文件拖进窗口，或按 **Ctrl+O** 选择文件。导入后可检查数据列、排序、筛选和分页。**导出**将选中的数据写入 CSV，并附来源文件和工作表列。文本和 Excel 保留导入的测量行，新威 NDA 提供逐圈放电汇总。未勾选时导出当前筛选结果。
2. 选择内置模板，或通过 **浏览 Origin 工程** 选择本机 Origin 支持的 OPJ 或 OPJU。自选图页需要包含单层二维折线、散点或点线图。
3. 点击 **绘图**。内置 CV 按样品和扫描速率各取最后完整的一圈。两个 GCD 模式分别取末圈充放电和仅放电。数据详情中的表格显示原始数据，交互曲线显示按当前模板准备的数据。
4. 在结果页预览 Origin 导出的 PNG，点击 **打开 Origin 编辑** 进入可编辑工程。界面导入的绘图结果保存在程序数据目录，可点击 **输出目录** 查看。Windows 拒绝打开资源管理器时，工作台会显示文件及可复制的目录路径。若从资源管理器把文件拖到 EXE 图标上，默认在首个输入文件旁保存。清空列表只移除本次导入记录和预览。

**Ctrl+K** 打开全局搜索，可搜索操作、模板及已导入数据。顶部按钮切换浅色与深色主题，侧栏底部按钮收起侧栏。

### 用新威 NDA 画倍率循环图

1. 导入新威 BTS 的 `.nda` 文件。工作台支持 v29 的「充电、单段恒流放电」循环程序，自动选择 **倍率循环图**。模板卡片显示原始测量记录数、配对放电数和文件中的活性物质质量。
2. 点击文件名预览逐圈散点和明细，点击 **按模板绘图** 生成可编辑的 Origin 工程和 600 dpi PNG。横轴按实际充放电顺序编号，每次配对放电贡献一个点。仪器在工步切换时重复使用的循环号保存在明细中。
3. 放电容量取该工步末次容量计数。默认纵轴是放电比容量（mAh/g），计算时用容量（mAh）除以文件中的质量（g）。例如 0.010 mAh、2 mg 对应 5 mAh/g。电流取该工步实测负电流绝对值的中位数，mA 除以 mg 得到 A/g。文件缺少质量时，纵轴使用 mAh，阶段电流使用 mA。有质量时也可在「设置数据列」选择放电容量（mAh）。
4. 工步切换或同一工步的电流相对本阶段首圈变化超过 1% 时划分新阶段。图上标出各阶段的实测中位数，显示三位有效数字。只有实测回到早先电流时才出现回程。多样品共用标注要求各样品的阶段范围和电流吻合。阶段过密时，请在工作表中查看逐圈电流。
5. 使用数据列表的 **导出** 保存逐圈 CSV。Origin 工程的曲线工作表也保留放电容量、实测电流、放电时长、仪器循环号、工步号和首末测量记录号。有质量时保留质量及归一化结果，X 列注释记录来源文件与 SHA-256 摘要。

文件在末次放电中途结束且缺少对应的工步结束记录时，工作台会提示并略过这次放电。对于其他 NDA 版本、NDAX、多段放电或非恒流放电程序，可从 BTSDA 导出逐圈汇总为 CSV 或 Excel，至少包含循环序号与带单位的纵轴列。表格支持比容量（mAh/g）、容量（mAh）和原有的比电容（F/g），每个样品每圈一行。同图各样品须使用相同纵轴物理量。

NDA v29 的记录布局和量程换算可查阅 [OpenReadout 格式说明](https://openreadout.github.io/openreadout/formats/neware.html) 和 [NewareNDA 项目](https://github.com/d-cogswell/NewareNDA)。

### 确认样品、单位和数据区

- 对于分放在不同样品文件夹里的 EIS.txt，在桌面窗口选择或拖入文件即可保留目录名。图例和颜色随样品走。若窗口无法取得来源文件夹，列表提示「请填样品名」，点击该行的设置按钮填写。长表内的文本样品号分别分组，例如 001 与 1。
- 列设置中选择原文件的单位。比电容最终以 F/g、阻抗以 Ω 绘图，mF/g 和 µΩ 会按前缀换算。mAh/g 属于比容量，不能直接套用比电容轴。打开生成工程，查看曲线关联的工作表，列注释中记录了原列名、输入单位和单位换算倍率。
- 仪器同时导出时间、电位和电流又未标明实验方法时，在「绘图模板」选择 CV 或 GCD。可在同一菜单恢复「自动识别」。清空后导入下一批会重新识别，导入后仍由用户手动触发绘图。
- 表头之后若有损坏记录，工作台提示原始行号。可修正导出文件后重新导入。确认只需要后半段时，填写从 1 起算的「原始起始行」并点击「从此行导入」。此前的行不参加这次绘图，原文件保持完整。

## 模板存放位置

发布版将 `studio_engine\release_templates` 下的合成数据模板打包进 EXE。两个 GCD 选项共用 `GCD2.opj`。开发者本机的 `studio_engine\templates` 是独立的原始模板目录，本地源码运行优先使用它。

| 内置选项 | 模板与图页 |
| --- | --- |
| CV 末圈曲线 | `CV1.opj` · Graph2 |
| 两种 GCD | `GCD2.opj` · Graph1 |
| 比电容对比 | `不同电流密度GCD比容量对比.opj` · Graph2 |
| 倍率循环图 | `倍率性能模板.opj` · Graph1 |
| EIS 阻抗与局部放大 | `800度EIS.opj` · Graph3 |
| XRD 归一化堆叠 | `XRD堆叠模板.opj` · Graph1 |

内置绑定由 `studio_engine\config.json` 决定。参考 EIS 五色保存在 `studio_engine\curve_styles.py`。已保存的个人模板可通过「浏览 Origin 工程」打开。

## 软件更新

打开「设置」查看版本，选择正式版或测试版并检查更新。更新下载完成后，请先保存 Origin 中的编辑和当前工作，确认安装后工作台会关闭并重新打开。支持自动更新的安装版需要在发布时配置仓库和公钥。发布及回退见 [版本发布操作说明](docs/release.md)。

程序数据默认放在 `%LOCALAPPDATA%\OriginPlotStudio`。安装目录独立。既有的绘图结果和输入文件留在原路径。

## 源码与构建

- `desktop.py` 提供仅监听本机的 Python 接口。独立窗体由 `native\WindowHost.cs` 承载，加载本机 React 界面。
- `ui\src` 是 React、TypeScript、Tailwind 和 shadcn/ui 前端。ECharts 用于交互曲线。
- `studio_api.py` 管理导入数据、模板、映射、导出和输出状态。Origin 绘图在后台线程运行。
- `studio_engine` 包含数据读取、CV/GCD 截取、Origin 自动化、图像导出和工程校验。

在项目目录使用 Python 3.12 x64 和 Node 24、pnpm。以下命令用于源码运行与打包。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
pnpm --dir ui install --frozen-lockfile
pnpm --dir ui build
.\native\build.ps1
.\.venv\Scripts\python.exe -m unittest discover -s tests -q
.\.venv\Scripts\python.exe desktop.py
```

WebView2 Runtime 由 Windows 环境提供。原生窗体构建脚本使用微软官方 SDK，编译后打包进同一个 EXE。[WebView2 Runtime 说明](https://learn.microsoft.com/en-us/microsoft-edge/webview2/concepts/distribution)
