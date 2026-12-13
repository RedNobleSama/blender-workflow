# Forma · 造物工坊 v0.4.0

把中文或英文描述、单张图片或带顶点色的网格变为可编辑的 Blender 工程。可以全程本机运行，也可以把 Stable Diffusion 生图、TripoSR 重建交给 Colab。Blender 整理、渲染和导出在本机完成。

[当前进度、优先级与拓竹需求池](ROADMAP.md) · [整理与对比版本](#整理与对比版本) · [修整模型与准备打印](#修整模型与准备打印) · [安装和开发](#重新安装与开发)

| 可用条件 | 推荐入口 | 如何拿到模型 |
| --- | --- | --- |
| 本机有 Blender，想使用 Colab GPU | [独立 3D 笔记本](colab/Generate_3D.ipynb) | 在笔记本中生图或上传图片，重建后下载 ZIP，回到 [工作台](http://127.0.0.1:8765/) 点「导入网格」 |
| 已有 Forma ZIP 或彩色 PLY | 工作台右上角「导入网格」 | 直接在 Blender 生成工程和 GLB，无需模型推理 |
| 已有可用 H3 算力端 | [H3 联动笔记本](colab/H3_Forma.ipynb) | 在工作台独立选择生图和重建位置，结果自动回传 |
| 全程在本机运行 | 「本地 CPU」或「参考图片」 | 保持「重建位置」为本机 CPU |
| 已生成模型，准备打印 | 「生成记录」选择已有模型，点「修整与打印」 | 检查部件、朝向和毫米尺寸。另存新版，用 Bambu Studio 导入 3MF 或 STL |

## 打开造物工坊

如果服务已经启动，直接打开 [Forma · 造物工坊](http://127.0.0.1:8765/)。重新启动可在终端执行以下命令。

```bash
cd ~/Projects/blender-workflow
./studio
```

服务只监听本机。终端运行时用 Ctrl+C 停止。若使用本次交付时的临时用户服务，可用 `systemctl --user stop blender-workflow.service` 停止。服务没有设置为开机自启。若要换端口，运行 `./studio serve --port 8766`。

1. 在「本地 CPU」或「Colab GPU」中写一个物体的外形、颜色和材质。也可以切换到「参考图片」，放入一张 PNG、JPG 或 WebP。
2. 第一次建议先点「仅生成参考图」或「仅用 Colab 生图」。检查主体有没有被切掉、多出部件或与背景粘连。满意后点「用此图建模」，也可以直接点「生成模型」跑完整流程。
3. 选择「三维重建」和 128³ 试稿。满意后，可以在「流程详情」中直接复用抠图，以 192³ 重建。通过鼠标拖动旋转，滚轮缩放，底部按钮可以自动旋转、看线框、重置视角。
4. 点击「Blender」进入编辑，或从「导出」下载工程、GLB 和中间结果。生成记录保留在项目的 `runs/` 目录。首页加载最近 60 条，「生成记录」可搜索全部任务，按同一来源、已有模型、修整版本、基础色贴图或打印文件筛选。打开修整版时左侧会尝试还原上一条生成记录的输入。再次提交会新建目录。

## 可视化工作流

画布下的工作流对应当前显示的任务。开始生成后，节点会自动切换到实际执行的路径。点击已完成节点可以预览对应文件。点「流程详情」可以切换步骤、下载中间结果或从指定步骤继续。箭头按钮可以折叠节点，保留总进度条。

| 节点 | 能查看的内容 | 可以继续做的事 |
| --- | --- | --- |
| 生成或导入参考图 | 参考 PNG、生图设备、种子、步数 | 复用参考图，重新提取主体并检查 |
| 提取主体 | 原图和透明抠图，可并排对比 | 编辑蒙版、调整主体占比、选分辨率和重建位置，或改为快速轮廓 |
| 三维重建或导入网格 | 原始 PLY，可旋转、缩放、查看线框 | 跳过生图和重建，仅重新运行 Blender |
| Blender 导出 | GLB、工程、渲染图、实际尺寸和网格检查 | 下载文件、打开 Blender、重新导出 |

**进度如何计算**　总条按本次执行的步骤等权计算，复用节点不计入。数字表示已完成的工作比例，不能直接推算剩余时间。小狐狸示例中，生图和抠图已完成、重建尚未开始时显示 2 / 4 和 50%。用户仅重做 Blender 时，进度从 0 / 1 开始。所有输出成功后才显示 100%。

- 本机 SD 根据模型就绪、去噪步数和解码检查更新。TripoSR 依次报告加载、形状推断层数、网格采样批次和网格提取。Blender 报告网格处理、保存、Cycles 采样及完成状态。当前节点底部的小条显示该阶段进度。
- 没有计数的步骤显示活动提示，数值停在上一个已知位置。H3 只提供状态时会显示排队、执行、回传或连接异常。
- 「生成记录」会更新运行中的进度、排队位置和待检查状态。刷新同一个任务页面可以重新接上进度。任务目录相互独立，点「流程详情 → 原任务」可以返回上一个版本。
- 「取消任务」可移除排队项或请求停止本机任务。已完成的步骤仍可用，运行中的本机推理和 Blender 子进程会停止。抠图和进行中的网络调用需要等到安全的中断点。「停止等待」只停止本机等待，已经提交的云端任务可能继续执行，请到算力端核实后再决定是否重新提交。

### 抠图后暂停检查

1. 在「建模方式」旁打开「抠图后暂停检查」。默认关闭，关闭时仍按原流程一次生成。开启后，生成参考图或上传图片并自动抠图，然后释放队列。暂停时不启动重建，也不会上传抠图。
2. 在画布上对照原图和透明结果。点「编辑蒙版」可擦除背景或补回细节。支持调整画笔大小、撤销与重做、原图对比、切换深浅背景。主体占比可在 55% 到 95% 之间调整，保存时会自动裁切并居中。画笔不能恢复上传时已完全透明的像素。
3. 点「保存并检查」生成独立版本。确认后点「继续建模」，选择三维重建或快速轮廓。重建默认使用本机，只有明确选择 Colab 并提交才会上传抠图。旧任务没有原图坐标的蒙版，先点「流程详情 → 提取主体 → 重新抠图并检查」即可编辑。
4. 失败或取消时，点「从此继续」检查现有产物。重建失败可复用抠图并降低分辨率。已有完整网格时选「仅重做 Blender」，快速轮廓则复用抠图。如果尚未生成任何文件，可调整创建参数后重新提交。

新导出模型的「流程详情 → Blender 导出」会列出连通部件、边界边、非流形边、方向异常边、退化面、UV 和顶点色。多个独立部件可能是有意保留的配件。这里显示基础拓扑检查。若要指定实物尺寸、定位疑似薄处或相交面，可点「修整与打印」进行精细检查。

## 使用三维视窗

拖动模型旋转视角，滚动鼠标滚轮或用双指缩放。左上角显示当前模型的顶点和三角面数，右下角显示相对于初始视角的缩放比例。右上角的相机按钮可以将当前三维视图保存为透明背景 PNG。想要单独的模型截图时，先关闭「地台」。切换到参考图、抠图或渲染图后，下载按钮会保存对应的图片。

| 快捷键 | 操作 |
| --- | --- |
| `R` | 开始或停止自动旋转 |
| `W` | 在实体材质和青色线框之间切换 |
| `G` | 显示或隐藏发光地台、网格和投影 |
| `0` | 恢复初始视角与缩放 |
| `F` | 进入或退出全屏 |
| `?` | 打开操作指南 |

这些切换只影响网页预览和视图截图。导出的 Blender 工程、GLB 和 Cycles 渲染图使用原有场景、几何与材质。

## 整理与对比版本

打开「生成记录」。点任意记录可加载该版本，星标用于收藏，右侧笔记图标打开版本详情。名称、备注和收藏独立保存在任务目录的 `.version.json`。命名不改变任务编号、原始提示词、工程或打印文件。两个浏览器页面同时修改同一条记录时，后保存的页面会收到冲突提示，先复制未保存的文字，再关闭并重新打开「生成记录」。

- **找版本**　可按编号、标题、提示词和试印备注搜索，或只看收藏、已有贴图、打印文件。列表显示筛选结果的数量和文件总大小。版本详情列出同一来源的记录数和占用空间，点「查看同源」收窄列表。大小按各任务目录内的普通文件统计，包含输入副本，不追踪符号链接。
- **复用设置**　「套用生成参数」会还原提示词和种子，或沿用本地参考图。重建位置重置为本机，需自行确认是否使用云端。「套用修整参数」从上游重新打开部件、朝向、实物尺寸、减面、贴图与打印选项。这两项只填写表单，不会启动生成或上传。
- **同时看两版**　同一来源有两个及以上已完成的模型时，点击「同源对比」。在 A 和 B 的下拉列表选两版，可交换左右、拖动旋转、滚轮缩放、查看线框。点「并排」能在双视图和滑动分界线之间切换。可查看两边的实测尺寸、三角面、体积、悬垂及薄处命中数，并直接打开任意一版。
- **看懂比例**　两版均已标定毫米尺寸时，默认使用同一比例并对齐底面。关闭「同比例」会按各自最长边等大显示。任一版本缺少实物尺寸时，只能比较形状。各版保留保存时的姿态。没有 WebGL 2 时，界面提供静态图和数据表。
- **交付模型**　通过「导出 → 设计包」或「版本详情 → 下载设计包」一次下载当前版本的 Blender 工程、模型、渲染图及已有的贴图、打印模型和修整报告。包内没有单独的原始参考图、提示词记录、版本备注和任务日志。模型与贴图本身仍可能包含参考图的内容。设计包用于交付成果，需要重新导入网格时请用「网格与参考图」。

## 修整模型与准备打印

已有本地模型可直接复用。在「生成记录」选择任意已导出 GLB 的任务，点结果栏的「修整与打印」。该流程只在本机运行，不会重新生图或重建，也无需提供打印机密码和云端账户。

1. **检查部件**。默认保留全部部件。点部件名称高亮，在画布上点击部件也可定位。点右侧图标单独放大查看。取消勾选才会排除部件，单独查看不会改变导出选择。展开网格检查可看边界边、非流形边、法线方向、异常顶点、退化面和体积方向。
2. **指定实物尺寸**。选择直立、背放、侧放或倒置，再按最长边或 X、Y、Z 等比设定 1 至 2000 mm。初次打开默认最长边 80 mm，可修改。尺寸包括选中部件间的空隙。新版底部对齐 Z = 0，水平居中。原始工程只做两单位归一化，修整版按实际米制坐标写入 Blender 和 GLB，Blender 界面使用毫米。
3. **检查底部和支撑**。零件悬空标记表示该独立部件的最低点比组合底面高出 0.01 mm 以上。点「悬垂」从下方看橙色区域，筛查相对于竖直面向下倾斜超过 45°、三角面中心高于底面 0.2 mm 的表面。它是面积比例提示，无法判断实际支撑、桥接和可打印性。改方向后会重新计算。
4. **选择面数**。默认保留原始面数。50% 和 25% 仅作用于选中部件中面数最多的一件，不足 100 面时跳过。附件保留。预览使用输入网格，实际减面结果和尺寸以生成后的报告为准。展开「校验可用空间」可填实际可用宽深高，超限会提示。未指定机型时不推断热床或排除区。
5. **生成新版本**。可选「导出打印文件」。选中部件未通过基础闭合和方向检查时，仅可生成建模版本。任务会复核导出结果的部件总数、闭合状态、材质信息、底面和目标尺寸，未通过时停止发布相应输出。原任务始终保留。点「对比」拖动分界线，可用同一相机对比两版及线框。「流程详情」可以回到上游或修改上一次修整的参数。
6. **交给拓竹切片软件**。点击「Bambu Studio」，下载 3MF 或 STL，或再点「用 Bambu Studio 打开 3MF」。两种文件仅含毫米几何，STL 本身没有单位元数据。3MF 不含机型、颜色、耗材、AMS 映射或切片配置。需要贴图和顶点色时使用 GLB 或 Blender 工程。

### 制作可编辑的基础色贴图

对带顶点色的模型，在「修整与打印 → 基础色」选择「烘焙 1K 贴图」或「烘焙 2K 贴图」。默认保留顶点色，无需额外计算。烘焙在最终减面和尺寸调整之后执行，只提取表面颜色，不烘入场景光影。已有原图贴图的快速轮廓会保留原 UV 和贴图。

- 打开 `model.blend` 可以直接在 Blender 中修改基础色。工程已打包图片，并保留原顶点色属性和节点。在外部改动独立 PNG 后，需在 Blender 中替换相应的图像并重新打包。
- `textured.glb` 内嵌相同的 `basecolor.png`，适合在其他软件预览。网页点击底部「贴图」切换顶点色与贴图，视角、缩放和线框开关会保留。点击上方「基础色」查看平铺图像。
- `model.glb` 保留连通网格和顶点色，作为下一次修整、检查和输出打印文件的依据。UV 接缝可能使贴图版的顶点数更多。导出时逐三角面核对坐标和面数，验证内嵌与独立 PNG 一致。3MF 和 STL 仍为纯几何。
- `mesh-report.json` 的 `result.bake` 记录 UV 岛数、贴图分辨率和颜色抽样误差。对每个三角面的中心在**线性 RGB** 下计算三个通道的平均绝对误差，`large_color_errors` 统计误差超过 0.1 的面数。抽样无法覆盖整条接缝。近距离观察细节，如有明显接缝可试 2K 或切回顶点色。

### 定位疑似薄处、相交面与拓扑异常

选择尺寸后展开「精细检查」，按你的设计要求填写薄处筛查阈值，点击「检查当前模型」。1 mm 是可修改的示例值，没有绑定机型、耗材或喷嘴。结果按原模型的三角面索引高亮，使用左右箭头切换相邻区域。「全貌」保留当前标记并回到整体视角，「定位」返回局部视角。改动尺寸、方向或保留部件后，旧结果失效，需要重新检查。

- 诊断通过独立的本机 Blender 后台进程执行。输入为已验证的 GLB，对原任务只读，一次最多检查 35 万个选中三角面。更大的模型可以先另存一个减面版本。
- 自交检测基于 Blender 的三角形包围盒层次结构，忽略共享顶点的面。重合面、共面、共享索引和完全嵌套的结构可能漏检。相交也可能是设计者有意组合的两个部件。
- 薄处检测仅对闭合部件执行。从每个三角面中心沿法线向内采样，匹配同一部件上方向相对且不共享顶点的首个命中面。报告的是命中阈值的面数和其中的最小采样距离，不是整个模型的精确最小壁厚。尖角、邻近孔洞和细节可能需要人工判断。
- 精细检查成功后默认勾选「生成后对新网格再检查一次」，可取消。若开启，工作流会在 Blender 导出后增加「复核成品」节点，用最终实际网格重新计算，并把结果写入 `mesh-report.json`。点击该节点的「定位成品问题」可在最终模型上重新定位。
- 仅有可疑薄处或相交提示时可保留几何文件。基础拓扑未通过时不生成打印文件。屏幕上的风险标记不会改变导出材质或颜色。

**切片前请复核**　闭合检查不能排除自交、薄壁和隐藏面问题。选择自己的机型、喷嘴与耗材并复核尺寸、贴底方向、可用空间、支撑、桥接和分层结果。平台不会自动发起打印，不会向打印机发送数据。本机测试中的示例型号和层高只用于验证文件交接。

如果没有安装 Bambu Studio，仍然能正常导出文件。在 Linux x86-64 上可按需安装已校验的[官方 Ubuntu 24.04 发行包](https://github.com/bambulab/BambuStudio/releases/tag/v02.09.02.65)，只解压到本项目的 `.runtime/bambu-studio/`。已有桌面程序时可将环境变量 `FORMA_BAMBU_STUDIO` 设为可执行文件的绝对路径，在同一环境中启动服务。

```bash
bash scripts/setup_bambu.sh
./studio doctor
```

## 用 Colab 生图和重建

[进入工作台的 Colab GPU 标签](http://127.0.0.1:8765/?provider=colab)。模型可选 SDXL 1024 × 1024 和 SD 1.5 512 × 512。

### 使用独立 3D 笔记本

1. 从 [工作台的笔记本窗口](http://127.0.0.1:8765/?provider=colab&notebook=3d) 或项目目录下载 [Generate_3D.ipynb](colab/Generate_3D.ipynb)，在 [Google Colab](https://colab.research.google.com/) 上传笔记本，切换到 GPU 运行时。无需 H3、Drive 或公网地址。
2. 第 1 格检查 GPU 并准备依赖。第 2 格默认选择「上传图片」，可用 PNG、JPG 或 WebP。若想让 SD 生图，可在第 2 格选择「手填参数」写英文，或在本机工作台输入中文，点「使用独立笔记本 → 导出参数 JSON」，再在第 2 格选择「上传 JSON」。也可选择「上次配方换种子」重新生图。
3. 第 3 格检查抠图。若丢失细节或残留背景，可返回第 2 格换图。使用透明图片时会优先沿用透明通道。第 4 格先用 128³ 重建，满意后可改为 192³ 重跑，显存紧张时降到 96³。
4. 第 5 格选择 ZIP 并下载。回到本机点「导入网格」，拖入整个 ZIP，点「导入并建模」。完成后可旋转预览、查看线框、在 Blender 中打开或导出 GLB。只需要几何和颜色时也能下载并导入 PLY。

独立笔记本在 Colab 运行时内处理你提供的提示词和图像。请及时下载结果，运行时释放后文件可能丢失。首次下载的 TripoSR 代码、配置、权重和 IS-Net 使用 SHA-256 校验。SD 与重建按顺序运行，重建前会释放生图模型。

**导入限制**　单文件最多 32 MiB。Forma ZIP 根目录包含 `raw.ply`、`source.png`、`cutout.png` 和 `manifest.json`，清单格式为 `{"format":"forma-3d-v1","resolution":192}`。压缩包仅支持普通文件，解压总量上限为 48 MiB。单独导入时须使用 Trimesh 格式的小端二进制三角面 PLY，坐标为 float32，顶点色为 8 位 RGB 或 RGBA，索引为 int32。最多 60 万个顶点、120 万个三角面。工作台会检查文件名、图片、坐标、面和索引。单个 PLY 不含参考图，无法直接复用图片或还原分辨率。带齐三份文件的任务可从「导出 → 网格与参考图」再次下载 ZIP。

### 只在笔记本中生图，下载 PNG 后导入

适合使用免费 Colab 或没有可用 H3 连接时使用。无需配置地址或令牌。免费 GPU 配额、机型和会话时长可能变化，参见 [Google Colab 常见问题](https://research.google.com/colaboratory/faq.html)。

1. 在工作台写提示词，选生图模型。可展开「生图参数」指定随机种子、采样步数、引导强度和反向词。
2. 点「使用独立笔记本」，下载 [Generate_Reference.ipynb](colab/Generate_Reference.ipynb) 和「导出参数 JSON」。导出在本地完成，只包含英文正反向提示词、模型、种子、步数和 CFG。也可跳过 JSON，在笔记本中直接手填英文。
3. 在 [Google Colab](https://colab.research.google.com/) 上传笔记本，选择 GPU 运行时。先运行第 1 格，再在第 2 格选择「上传 JSON」，执行并选择 `forma-recipe.json`。首次运行会下载模型。可以重复运行第 2 格换种子。
4. 运行第 3 格下载 PNG。回到工作台切换至「参考图片」，拖入 PNG，点「生成模型」。

### 通过 H3 生图或重建，自动回传到本地

适用于允许远程交互的运行时。免费托管运行时禁止绕开笔记本界面、主要通过其他网页交互。请按 [Colab 使用限制](https://research.google.com/colaboratory/faq.html#disallowed-activities) 选择接入方式。如果使用付费 Colab，留意计算单元余额。

1. 复用相邻目录 `../h3-colab-studio` 的 H3 客户端和配置。当前联调版本为 0.8.0。若放在其他位置，启动 Forma 前将 `H3_STUDIO_ROOT` 设为包含 `h3_studio/` 的目录。源码包包含专用算力笔记本，H3 本地客户端需另备。
2. 使用 [H3_Forma.ipynb](colab/H3_Forma.ipynb)，按 ①、②、②b、③ 的顺序运行。默认安装 SDXL、TripoSR，关闭视频模型和 Drive 缓存。需要 SD 1.5 时勾选 `INSTALL_SD15`。原版 `H3_Colab_Worker.ipynb` 仍可用于生图，云端重建需要运行含 ②b 的版本。启动算力端后，在 [H3 工作台](http://127.0.0.1:8190/) 保存当前地址和访问令牌。若本机 H3 控制台未运行，可在 H3 项目下执行 `./h3 serve`。
3. 在 Forma 点「检测连接」。连接检查只读取设备和已有模型等状态，不创建任务。选已安装的模型，点「仅用 Colab 生图」或「Colab 生图并建模」。默认 25 步，CFG 7，最多 100 步，CFG 范围为 1 到 20。
4. 自动回传时，H3 使用已保存的连接提交英文提示词和参数，任务也会出现在 H3 记录中。H3 下载图片后，Forma 在自己的任务目录生成一份去掉工作流元数据的 `source.png`，再按所选方式建模。只有「重建位置」选为「Colab GPU」时，Forma 才会将本机抠图发到当前 H3 算力端。切换输入、选择新图片或载入历史记录后默认恢复本地重建。
5. 「重建位置」独立于生图选择。可直接上传参考图片或复用已有图，再选「Colab GPU」进行重建。提交前需确认 TripoSR 节点及访问令牌可用。上传的是随机命名、去掉元数据和完全透明像素背景色的 RGBA 抠图。网格使用同一 ComfyUI 队列，重建进度和 `mesh_job_id` 记录在 Forma，下载后会校验任务、文件、SHA-256 和网格内容。H3 生图记录和重建任务分开管理。
6. H3 版会建立受令牌保护的公网隧道。仅连接你信任的算力端。图片和网格会留在该运行时的 ComfyUI 输入及输出目录。使用完毕后请及时保存成品并停止运行时。

若连接中断，请先检查 H3 中的原任务。系统等待约 20 分钟，超时不会自动重发或切换到本地生图。可在 `job.json` 中查看已确认的 `h3_job_id`，用 H3 下载图片后通过「参考图片」继续建模。更换连接后，排队中尚未提交的任务会停止，避免发送到其他算力端。

H3 默认 SD 1.5 与独立笔记本中的 DreamShaper 8 使用不同权重，采样设置也有差异。若要用同一张图比较建模效果，请直接复用已保存的 PNG。

## 如何选模式

| 模式 | 用途 | 生成方式和局限 |
| --- | --- | --- |
| 导入网格 `mesh` | 已经有 Forma ZIP 或受支持的 PLY | 跳过生图、抠图和重建。由 Blender 整理、渲染并导出。 |
| 三维重建 `tripo` | 需要从多角度查看的单个物件、玩具、道具 | TripoSR 推断体积，再由 Blender 整理网格、顶点色和材质。单张图片没有背面信息，细杆、手指、孔洞和反光处可能变形或缺失。 |
| 快速轮廓 `quick` | 图标、挂件、正面展示、快速试稿 | Blender 沿透明度轮廓构建有厚度的双面网格，正反面共用参考图贴图，背面会镜像。 |
| 仅参考图 `image` | 选图、换种子、迭代提示词 | 本地使用 DreamShaper 8 和 LCM-LoRA。Colab 可选 SDXL 或 SD 1.5。 |

三维重建使用三角面和顶点色。模型没有骨骼、自动重拓扑或真实尺寸标定。最长边归一为 2 个 Blender 单位，底部位于 Z=0。渲染场景中的灯光、相机和地面在普通视图隐藏，可在大纲视图的 Studio 集合内找到。GLB 只含物体和颜色。

在本机 AMD Ryzen 9 7940H 上，白熊示例使用 6 步、192³，共约 49 秒，其中生图 25.8 秒、抠图 0.8 秒、重建 18.6 秒、Blender 导出 3.8 秒。快速轮廓示例从已有小狐狸图片到成品约 4.4 秒。用时会随分辨率和系统负载变化。网页按顺序处理任务，最多可同时接收 5 个含等待中的任务。

## 命令行

```bash
./studio doctor

# 仅检测 H3 连接。确认可用后再执行下一条命令提交云端任务
./studio colab-check
./studio run --provider colab --engine sdxl --steps 25 --cfg 7 \
  --prompt '一个橙色小狐狸玩具，白色肚子' --seed 103 --resolution 128
# 可替换为 --engine sd15，或添加 --mode image 仅获取图片

# 把已导出的网格导入本机 Blender
./studio run --mesh ./forma-3d.zip
./studio run --mesh ./raw.ply

# 在 H3 算力端重建，明确选择后上传抠图
./studio run --image ./reference.png --reconstruction colab --resolution 192
./studio run --provider colab --engine sdxl --reconstruction colab \
  --prompt '一只橙色的小狐狸玩具，白色肚子' --resolution 128

# 生成白熊示例
./studio run --prompt '一只戴着绿色围巾的白色小熊，坐着，黏土玩具，黑色小眼睛' \
  --seed 83 --steps 6 --resolution 192

# 只出图。使用终端打印的目录中的 source.png 继续建模
./studio run --prompt '一个可爱的橘色小狐狸，白色的肚子，黏土玩具' \
  --seed 103 --steps 5 --mode image

# 替换路径为自己的参考图
./studio run --image ./reference.png --mode tripo --resolution 128
./studio run --image ./reference.png --mode quick
# 暂停检查。先用现有图片生成抠图，再将下列 ID 替换为终端返回的任务编号
./studio run --image ./reference.png --review
./studio run --from-job '抠图任务编号' --start reconstruct --resolution 192

# 复用已有 PLY 重新导出。快速轮廓任务会复用抠图
./studio run --from-job '建模任务编号' --start blender

# 从已有参考图重新抠图，保留原任务
./studio run --from-job '参考图任务编号' --start cutout --review
./studio run --help
```

中文描述通过本地 OPUS-MT 翻译成英文。器物名、专有名词可能翻译不准，建议使用短句，或直接使用英文。默认追加居中、单主体、白色背景等描述，可通过生图参数或 `--no-style` 关闭。用 `--negative` 设置反向提示词。新建任务留空种子会随机，打开历史记录会恢复其种子。修改种子可以得到不同构图。

### 检查和修整已有版本

将 `JOB_ID` 改为地址栏 # 后的任务编号。命令行的部件编号从 1 开始，省略 `--keep` 时保留所有部件。独立执行命令时，省略 `--print-files` 只导出建模版本。

```bash
JOB_ID=20260101-120000-abcdef
./studio inspect "$JOB_ID"
./studio inspect "$JOB_ID" --mm 80 --wall 1
./studio finish "$JOB_ID" --mm 80 --axis max --pose upright --ratio 100 --wall 1 --print-files
# 带顶点色的模型，增加可编辑的 1K 基础色贴图
./studio finish "$JOB_ID" --mm 80 --texture 1024 --wall 1 --print-files
# 多部件示例，仅保留 1 和 3。按实际情况替换可用空间参数
./studio finish "$JOB_ID" --keep 1 3 --mm 90 --axis z --ratio 50 --bed 180 180 180 --print-files
```

## 文件与排错

每次生成使用 `runs/日期-时间-随机后缀/`，失败时也保留已完成步骤。

| 文件 | 内容 |
| --- | --- |
| `source.png` | SD 成图或经过尺寸和方向标准化的上传图片 |
| `cutout.png` | 抠图并居中后的透明 PNG。已有透明通道时优先沿用 |
| `mask.png` | 新版抠图保存的原始尺寸灰度蒙版，编辑时与 `source.png` 对齐 |
| `raw.ply` | TripoSR 重建或从文件导入的彩色网格 |
| `model.blend` | 可编辑场景，快速轮廓和基础色烘焙的贴图已打包 |
| `model.glb` | 独立二进制 glTF 文件 |
| `textured.glb`、`basecolor.png` | 可选的贴图版 GLB 和独立基础色图。已有贴图的快速轮廓修整后单独提供原 PNG |
| `original.glb`、`recipe.json` | 修整前的输入副本、指纹和完整修整参数 |
| `mesh-report.json` | 修整前后面数与部件数、毫米尺寸、闭合检查、离底部件数、悬垂比例、可用空间以及可选的精细检查和贴图报告 |
| `model.3mf`、`model.stl` | 勾选打印文件且复核通过后生成的几何模型，不包含切片出的打印指令 |
| `preview.png` | Blender Cycles 渲染的 768 × 768 预览 |
| `.version.json` | 可选的版本名称、备注、收藏状态与修订号。首次修改时创建 |
| `job.json`、`stats.json`、`run.log` | 原提示词、实际英文提示词、耗时、面数和运行日志 |

- 若前景不理想，可把处理好的透明 PNG 直接上传。图片短边至少 32 像素，总像素不超过 2400 万，网页上传限制约 18 MB。
- 若没有 WebGL 2，工作台会显示静态渲染图。桌面打不开时可运行 `.runtime/blender/blender --disable-autoexec /完整路径/model.blend`。
- 若系统被重启，等待中的任务不会自动续跑。可从记录中选择上一次已完成的步骤继续。页面只在本机使用，避免将端口转发给他人。

## 重新安装与开发

新机器需要 Linux x86-64、uv、curl、tar、xz、sed、sha256sum 和 Blender 所需的桌面运行库。首次安装会访问 Python 包源、Blender、GitHub 和 Hugging Face。当前项目约 8 GB，额外预留安装缓存及任务空间。

```bash
mkdir -p ~/Projects
cd ~/Projects
git clone https://github.com/RedNobleSama/blender-workflow.git
cd blender-workflow
bash scripts/setup.sh
./studio doctor
.venv/bin/python -m pytest -q
.venv/bin/ruff check .
```

- `scripts/setup.sh` 下载并校验 Blender 4.5.17 LTS、抠图和翻译模型，调用另外两个安装脚本。主环境使用 Python 3.12，SD 与 TripoSR 分别放在独立的虚拟环境中。
- `pipeline/workflow.py` 调度任务，`pipeline/prepare.py` 处理中文和抠图，`pipeline/generate.py` 与 `pipeline/reconstruct.py` 执行模型推理，`pipeline/blender_scene.py` 在 Blender 内完成建模、导出和渲染。
- `colab/forma_3d.py` 是两种笔记本共用的推理代码。改动后运行 `.venv/bin/python colab/build_3d_notebook.py` 和 `.venv/bin/python colab/build_h3_notebook.py`。后者基于相邻 H3 项目的已校验模板构建。生成后的笔记本可单独上传运行。
- `pipeline/mesh_input.py` 负责校验和导入。运行 `FORMA_TEST_TRIPOSR=1 .venv/bin/python -m pytest -q` 可额外执行真实离线重建测试。
- `pipeline/colab.py` 调用 H3 的连接检测、任务队列、图片及网格传输。通过 `tests/fake_colab.py` 在回环地址验证 H3 接口，不使用用户现有任务或访问令牌。
- `pipeline/progress.py` 计算真实阶段进度，`pipeline/worker.py` 读取子进程事件并响应取消。`pipeline/checkpoints.py` 校验所需文件并复制到独立版本。服务端提供 `GET /api/jobs/<id>`、`POST /api/jobs/<id>/cancel`、`POST /api/jobs/<id>/continue`。所有写操作仍需要页面的 `X-Studio` 令牌。
- `pipeline/geometry.py` 读取本项目导出的单物体 GLB，`pipeline/finish.py` 校验部件与尺寸，`pipeline/blender_finish.py` 在 Blender 中完成修整，`pipeline/printing.py` 写入二进制 STL 和 3MF。网页先请求 `GET /api/jobs/<id>/inspect`，再向 `POST /api/jobs/<id>/finish` 发送 JSON。接口的 `keep` 使用从 0 开始的部件 ID，`digest` 必须与检查结果一致。成功后返回新的队列任务。仅 `POST /api/jobs/<id>/open-bambu` 触发桌面程序。
- 在已装对应可选运行环境时，`FORMA_TEST_BAMBU=1 FORMA_TEST_TRIPOSR=1 .venv/bin/python -m pytest -q` 增加 Bambu Studio 文件解析和本机三维推理检查。常规测试可在干净副本通过 `uv sync --frozen --python 3.12` 后执行，不要求下载模型权重。
- `POST /api/jobs/<id>/finish` 的 `texture` 仅支持 0（默认）、1024、2048。`pipeline/blender_texture.py` 展开 UV、烘焙并打包。`pipeline/texture.py` 验证颜色、位置与内嵌资源。
- `POST /api/jobs/<id>/audit` 接收与修整相同的部件指纹及选择，另加 `wall` 表示疑似薄处阈值（mm）。`pipeline/blender_audit.py` 通过网格空间索引查询，`static/audit.js` 和 `frontend/defects.js` 在原几何上定位。
- `static/finish.js` 处理修整参数与预览。`static/flow.js` 负责步骤图和详情，`static/mask.js` 负责浏览器端的蒙版编辑。单独更改 `static/` 下的手写模块无须重新打包预览器。
- `pipeline/library.py` 独立写入版本备注并打包已发布文件。前端使用 `GET /api/jobs?scope=history` 获取摘要，`POST /api/jobs/<id>/annotation` 原子保存 `name`、`note`、`favorite` 和 `revision`。修订号不匹配时返回 409。通过 `GET /files/<id>/design.zip` 下载设计包。对应界面位于 `static/library.js` 和 `static/compare.js`。
- `pipeline/server.py` 提供本机网页和任务接口。前端已包含编译后的预览器。仅修改预览器或图标时需要进入 `frontend/` 运行 `npm ci && npm run build`。
- `.runtime/`、`.venv/`、`models/`、`runs/` 不加入 Git。源码包不含模型、Python 环境、Blender 安装包和历史任务。

### 可选浏览器回归

使用 Node.js 20 及以上版本和本机 Chrome 或 Chromium。浏览器用临时任务、两个实际尺寸不同的四面体和一个随机回环端口验证版本操作。测试不读取工作台的历史记录，也不依赖权重或 Blender。浏览器路径不在 PATH 时可显式设置 `FORMA_CHROME`。

```bash
(cd frontend && npm ci && npm run build)
FORMA_TEST_UI=1 .venv/bin/python -m pytest -q tests/test_browser.py
```

### 模型与工具来源

[DreamShaper 8](https://huggingface.co/Lykon/dreamshaper-8) · [LCM-LoRA SD 1.5](https://huggingface.co/latent-consistency/lcm-lora-sdv1-5) · [OPUS-MT 中译英](https://huggingface.co/Xenova/opus-mt-zh-en) · [IS-Net 抠图](https://github.com/danielgatis/rembg) · [TripoSR 模型](https://huggingface.co/stabilityai/TripoSR) · [TripoSR 代码](https://github.com/VAST-AI-Research/TripoSR) · [Blender](https://download.blender.org/release/Blender4.5/)

模型、第三方代码及工具各自适用原项目条款。安装脚本固定下载版本和校验值。Three.js 与 Lucide 的许可文本放在 `static/` 下。
