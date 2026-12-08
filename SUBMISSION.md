# Keepstack 笔试交付说明

## 仓库与分支

- [GitHub 仓库](https://github.com/Lchy2333/AI-Engineer-Quiz)
- 交付分支为 `dev`。检出后执行 `git rev-parse HEAD` 可查看完整 SHA。 [分支与提交历史](https://github.com/Lchy2333/AI-Engineer-Quiz/commits/dev/)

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
.\.venv\Scripts\python.exe -m keepstack seed-review
.\.venv\Scripts\python.exe -m keepstack
```

macOS 或 Linux 使用 `.venv/bin/python`，并用 `export` 设置同名环境变量。打开 [本地素材库](http://127.0.0.1:8000/)，首次启动的默认演示账号为 `admin` / `admin`。

1. 搜索 `harbor`，选 `Harbor Review` 集合和 `image` 类型，同时包含 `approved`、`campaign`，排除 `internal`、`private`。预期匹配 **121 张图片**。对照样本包含仅带其中一个排除标签、缺少必选标签、其他集合、非关键词、已归档的素材，以及一条文档记录。
2. 选每页 **120 条**。第一页有 120 条，第二页有 1 条。匹配素材使用相同的创建时间，可验证翻页无重复或遗漏。切换 `Newest` / `Oldest` 后回到第一页，并反转同一时间下的排序。
3. 在第二页点击 **Export CSV**，预期得到全部 **121 条**，顺序与两页拼接一致。`review-港口,正式图.jpg` 覆盖中文、逗号、引号和多行描述。搜索 `no-review-result` 后导出，预期只有表头。
4. 在详情页修改任一匹配素材的标题或描述并加入 `reviewupdated`，保存后用该词查询，页面与 CSV 都应反映修改。移除 `approved` 后，该素材从原组合筛选和导出中消失。同一环境重复执行 `seed-review` 可恢复验收样本的标题、描述和标签。

## 实测结果

- 自动化测试 **52 通过、2 跳过**。跳过的是依赖可选本地模型和 Tesseract 的上游测试。测试覆盖组合筛选、多页结果、相同时间排序、分页参数、CSV 格式与鉴权，以及编辑后的查询和导出。
- 在 Windows 的全新 Python 3.13 虚拟环境中安装开发依赖，连续两次生成验收数据。实测组合筛选为 121 条，分页为 120 + 1，导出顺序与列表一致，修改描述和标签后可立即查询到更新结果。
- 浏览器验证了分页、切换筛选和排序后回到首页、加载失败重试、CSV 下载和下载失败提示。

## 主要取舍与限制

- 前端与后端各自复用同一套列表和导出筛选参数。SQLite 关键词搜索沿用 FTS5，创建时间相同时用素材 ID 排序，保持数据不变时的翻页及导出顺序一致。
- 页面使用 `LIMIT/OFFSET`。CSV 在同步请求中生成，并以 UTF-8 BOM 编码方便常见表格软件识别中文。`tags` 列存 JSON 数组，例如 `["approved","campaign"]`。导出只包含元数据，一次性在内存中生成，适用于本题范围。
- 四项验收功能均已实现。分页与导出按数据不变时验证，跨请求快照及可选模型运行环境不在本次范围内。
