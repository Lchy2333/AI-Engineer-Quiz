# Keepstack 笔试交付说明

## 仓库与分支

- [GitHub 仓库](https://github.com/Lchy2333/AI-Engineer-Quiz)
- 交付分支为 `main`。检出后执行 `git rev-parse HEAD` 可查看完整 SHA。 [分支与提交历史](https://github.com/Lchy2333/AI-Engineer-Quiz/commits/main/)

## 运行与验证

在仓库根目录执行以下命令。项目需要 Python 3.10+。验收数据在独立的 `data/review` 中生成。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e '.[dev]'
$env:KEEPSTACK_DATA_DIR = 'data/review'
$env:KEEPSTACK_AI_ENABLED = 'false'
$env:KEEPSTACK_OCR_ENABLED = 'false'
$env:KEEPSTACK_HOST = '127.0.0.1'
$env:KEEPSTACK_PORT = '8000'
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m keepstack seed
.\.venv\Scripts\python.exe -m keepstack
```

macOS 或 Linux 使用 `.venv/bin/python`，并用 `export` 设置同名环境变量。打开 [本地素材库](http://127.0.0.1:8000/)，首次启动的默认演示账号为 `admin` / `admin`。

### 验收数据生成

沿用 `python -m keepstack seed`。在空的 `data/review` 中，这条命令先生成原有的 **24 张演示图片**，再补充 **97 张 JPEG 图片**。补充样本包含 4 张带中文标题、标签、描述和文件名的图片，以及验证集合与排除标签所需的对照素材。已有素材库只在可见素材不足 121 条时补充，已有记录会保留。

以下验收步骤基于空的 `data/review` 目录。

1. 清空筛选，选每页 **120 条**。第一页有 120 张图片，第二页有 1 张。切换 `Newest` / `Oldest` 后回到第一页。补充样本使用相同的创建时间，便于检查跨页顺序。
2. 搜索 `harbor`，选择 `Harbor Review` 和 `image`，同时包含 `approved`、`campaign`，排除 `internal`、`private`。预期匹配 **92 张图片**。
3. 保留上述筛选，选每页 **48 条**，在第二页点击 **Export CSV**。预期导出全部 **92 条**，顺序与两页拼接一致。`review-港口,正式图.jpg` 覆盖中文、逗号、引号和多行描述。搜索 `no-review-result` 后导出，预期只有表头。
4. 在详情页修改任一匹配素材的标题或描述并加入 `reviewupdated`，保存后用该词查询，页面和 CSV 都会反映修改。移除 `approved` 后，该素材从原组合筛选和导出中消失。

## 实测结果

- **手工测试**：验证了组合筛选、排序和翻页、CSV 下载及失败提示，以及编辑后查询和导出更新。
- **自动化测试**：52 通过，2 项依赖可选 OCR 或视觉模型的测试跳过。

## AI 协作方式

AI 用于需求拆解、方案拟定，并辅助实现筛选、分页和 CSV 导出的核心流程。开发者负责审核方案和关键改动，结合手工测试与自动化测试完成验收，并根据实测结果调整筛选规则和页面交互。

## 主要取舍与限制

- 列表和 CSV 共用筛选及排序规则。创建时间相同时，用素材 ID 确定先后顺序。
- CSV 使用带 BOM 的 UTF-8 编码，方便表格软件识别中文。`tags` 列用 JSON 数组保存多个标签，例如 `["approved","campaign"]`，标签名称中的逗号也能原样保留。
- 分页与导出的一致性以数据未变动为前提。CSV 在一次请求中生成，结果越大，占用的内存越多。
- 题目列出的四项功能均已完成。
