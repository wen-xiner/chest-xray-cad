# chest-xray-cad

胸片病灶分析与辅助诊断系统（科研原型，仅供科研与教学使用，不作为临床诊断依据）。

在单一多任务框架下同时输出**病灶类别**（多标签分类）与**病灶区域**（像素级分割），
两路输出共享同一编码器，并以热力图与掩膜叠加的形式呈现判断依据，辅助影像科医师阅片与报告撰写。

## 技术栈

| 层次 | 选型 |
|---|---|
| 应用层 | Vue 3 + Vite |
| 服务层 | FastAPI + SQLAlchemy，ONNX Runtime 推理 |
| 算法层 | PyTorch 训练，导出 ONNX 部署 |
| 数据层 | SQLite（开发）/ MySQL（部署），影像以文件独立存储 |

## 目录结构

```
chest-xray-cad/
├── backend/                  # FastAPI 服务
│   ├── app/
│   │   ├── api/v1/           # auth / images / analyses / reports / users / admin / model_versions
│   │   ├── core/             # 配置、安全、病理标签体系
│   │   ├── db/               # 基类、会话、初始化种子
│   │   ├── models/           # ORM 实体（16 张表）
│   │   ├── schemas/          # Pydantic 出入参
│   │   ├── services/         # 影像解析、推理引擎、任务队列、报告生成、PDF
│   │   └── main.py
│   ├── storage/              # 影像 / 缓存 / 权重 / 归档 PDF（运行期产物，不入库）
│   ├── tests/                # 100 个用例（标准库 unittest）
│   └── requirements.txt
├── frontend/                 # Vue 3 前端
│   └── src/
│       ├── api/              # 接口封装
│       ├── components/       # 影像查看器、上传对话框、鉴权图片等
│       ├── layouts/          # 带侧边栏的主布局
│       ├── stores/           # 认证状态
│       └── views/            # 登录 / 影像管理 / 阅片工作台 / 报告 / 系统管理
├── ml/                       # 数据管线 + 训练/评测脚本（训练需 GPU 机器）
│   ├── configs/  data/  datasets/  models/  scripts/
└── docs/
```

## 快速开始

### 后端

```bash
cd backend
python -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements.txt   # Linux/macOS 用 .venv/bin/python
.venv/Scripts/python.exe -m app.db.init_db                    # 建表 + 种子数据
.venv/Scripts/python.exe -m uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

接口文档：`http://<本机IP>:8000/docs`

### 前端

```bash
cd frontend
npm install
npm run dev
```

默认监听 `0.0.0.0:5173`，同局域网的其他设备可直接用 `http://<本机IP>:5173` 访问。
只想本机访问时用 `VITE_DEV_HOST=127.0.0.1 npm run dev`。

前端通过 Vite 代理转发 `/api` 与 `/health` 到后端，浏览器不直连 8000，因此不存在跨域问题。

### 默认账号

初始化脚本会创建以下账号，**首次登录后请立即修改密码**：

| 账号 | 初始密码 | 角色 | 能做什么 |
|---|---|---|---|
| `admin` | `Admin@12345` | 系统管理员 | 全部功能 |
| — | — | 影像技师 | 上传影像、质量初检 |

其余角色（诊断医师 / 审核医师）需要在「系统管理 → 用户与权限」里新建账号并分配。

密码以 PBKDF2-HMAC-SHA256（60 万次迭代）存储，不可逆；忘记密码只能由管理员重置。

## 局域网访问

服务默认绑定 `0.0.0.0`。若从其他设备访问不通，通常是 Windows 防火墙拦截：

```powershell
# 以管理员身份运行
New-NetFirewallRule -DisplayName "CXR Backend" -Direction Inbound -LocalPort 8000 -Protocol TCP -Action Allow
New-NetFirewallRule -DisplayName "CXR Frontend" -Direction Inbound -LocalPort 5173 -Protocol TCP -Action Allow
```

网络位置被识别为「公用」时入站策略更严格，必要时把该网络改为「专用」。

## 功能模块

| 模块 | 后端 | 前端 |
|---|---|---|
| 用户与权限（账号、角色、权限、停用、重置密码） | 完成 | 完成 |
| 影像数据管理（上传、解析、检索、质量初检） | 完成 | 完成 |
| 智能分析（任务队列、进度轮询、结果落库、热力图/掩膜） | 完成（引擎为假模型） | 完成 |
| 结果可视化（三层叠加、窗宽窗位、病灶定位） | 完成 | 完成（调窗为前端本地重算，零网络往返） |
| 诊断报告（草稿生成、编辑、提交、双签、PDF 归档） | 完成 | 完成 |
| 系统与模型管理（审计日志） | 完成 | 完成 |
| 系统与模型管理（模型版本导入/启用回退、按类别配阈值） | 完成（接口已实现并测试） | 完成（启用/回退/上传/阈值编辑） |

模型版本接口已实现：登记（文件已在服务器存储）与上传两种导入方式、全局唯一的启用与回退、
按类别阈值（单项与批量），全部记入审计日志。登记时校验训练侧标签顺序与
`backend/app/core/labels.py` 一致，防止类别错位。真实权重登记并启用后推理自动切换，业务代码不改。

## 当前状态与限制

- **推理引擎是假模型**。`services/inference.py` 里的 `MockEngine` 输出与输入相关且可复现，
  但没有任何医学意义。真实模型训练完成后由 `export_onnx.py --register` 直接登记，
  或在「系统管理 → 模型版本」上传权重，确认指标后启用即切换，业务代码不需要改动
  （`get_engine()` 按权重是否存在自动选择）。
- **算法线脚本已就绪、训练待 GPU 机器**：`ml/scripts/` 覆盖数据管线（患者级划分、SIIM RLE 掩膜解码、
  小尺寸缓存）、双任务训练（ResNet50+U-Net 共享编码器，可切 DenseNet-121 做对照）、ONNX 导出与版本登记。
  不依赖 torch 的部分已由 `ml/tests/` 的 101 个用例验证；torch 相关脚本需在 GPU 机器上先跑
  `train.py --dry-run` 做结构自检，本机（无 GPU、pip 受限）无法实际运行。
- 数据集只提交了标注表与官方划分清单（约 11MB），图像本体不入库。
  ChestX-ray14 实际是 PNG 而非 DICOM，SIIM-ACR 才是 DICOM，因此系统按两种格式分别处理。
- 任务队列是进程内单 worker 线程池，未引入 Celery/Redis。SQLite 并发写入容易锁表，
  串行处理牺牲吞吐换稳定；换 MySQL 后可放开并发。

## 测试

```bash
cd backend
.venv/Scripts/python.exe -m unittest discover -s tests -p "test_*.py"
```

覆盖认证与鉴权、影像上传与检索（含原始像素接口）、分析任务全链路、报告流转与双签、
用户管理与审计、模型版本管理（导入/启用/回退/阈值），共 100 个用例。前端暂无自动化测试，
以 `npm run build` 与关键页面的手工验证为准。

## 训练与接入（在 GPU 机器上执行）

系统侧已铺好整条链路，训练机接手后按顺序执行：

```bash
pip install -r ml/requirements.txt

python ml/scripts/prepare_data.py            # 核对官方数字 + 患者级划分（产出 ml/datasets/patient_splits.json）
python ml/scripts/dataset.py --check         # 影像索引自检（先解压数据集，路径写进 ml/configs/default.yaml）
python ml/scripts/dataset.py --build-cache --seg   # 生成 224 分类缓存与 512 分割缓存

python ml/scripts/train.py --dry-run         # 结构自检：前向形状 / 反传 / 显存，必须先过这一步
python ml/scripts/train.py --exp-name baseline     # 主实验：ResNet50 + U-Net 双任务
python ml/scripts/train.py --no-seg --exp-name resnet50_cls_only        # 对照：单分类
python ml/scripts/train.py --encoder densenet121 --no-seg --exp-name d121_cls  # 对照：换骨干

python ml/scripts/export_onnx.py --checkpoint runs/<exp>/best.pt --verify --register \
    --base-url http://<服务机IP>:8000 --token <管理员JWT>
```

`--register` 会把版本登记进系统（同时校验标签顺序防止类别错位），登记后默认停用，
在「系统管理 → 模型版本」里确认指标后点「启用」即接入推理，业务代码零改动。
训练脚本在本机（无 GPU）只做过语法与结构审查，`--dry-run` 是上真数据前的第一道验证。

## 数据集

| 数据集 | 规模 | 用途 |
|---|---|---|
| NIH ChestX-ray14 | 112,120 张，14 类多标签，984 个边界框 | 分类训练与评测、热力图定位评测 |
| SIIM-ACR 气胸分割 | 12,047 张，阳性 2,669，掩膜以 RLE 编码随 csv 发布 | 分割分支训练与 Dice 评测 |

两者均无需资格申请。国内可从 HuggingFace 镜像获取（`hf-mirror.com`，仓库 `alkzar90/NIH-Chest-X-ray-dataset`），
Kaggle 亦可但下载需先完成手机验证。数据集**不入版本库**。

注意两个标签命名不一致的地方：标签表用 `Infiltration`，边界框文件用 `Infiltrate`；
`Pleural_Thickening` 带下划线。系统内已统一，见 `core/labels.py`。

## 目标指标

- 分类：14 类宏平均 AUC ≥ 0.80；积液 / 浸润 / 肺不张 / 心脏扩大 / 肿块五类各 ≥ 0.85
- 分割：Dice ≥ 0.70
- 可解释性：热力图高响应区与边界框的平均 IoU，多阈值命中率

> 以上为目标值，最终以实测为准；未达标项如实报告并分析原因。

## 许可

科研与教学用途。未取得医疗器械注册证，不得用于临床诊断。
